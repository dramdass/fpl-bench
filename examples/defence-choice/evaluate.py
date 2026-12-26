"""Retrospective club-level clean-sheet choice proxy, not official FPL points.

Method fixed before loading the selected held-out season results. Candidate
choices use only already-completed strictly earlier calendar-day scores;
the target fixture (home/away identity) is supplied retrospectively.
"""
from collections import defaultdict
from datetime import date
from hashlib import sha256
import argparse,json,random,statistics,re,os,secrets,shutil,stat
from pathlib import Path

MAX_BYTES=2*1024*1024

CUTOFF=date(2025,3,1) # chronological final-season evaluation split
MIN_PREVIOUS=5
WINDOW=5
PSEUDOCOUNT=3
PRIOR_RATE=1/3
BOOTSTRAP_SEED=20250301
BOOTSTRAP_N=10000
SOURCE_REVISION="d2e7f3a19cc33c927bc094a6206e6251475cfa20"
SOURCE_PATH="2024-25/en.1.json"
SOURCE_SHA256="c3d18f552d83382cd4b6b21127adbbfe38e7f8618ddc979fb5404f2df07d0a75"

def require(ok,message):
    if not ok:raise ValueError(message)

def read_bounded(path,limit=MAX_BYTES):
    try:
        fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
        try:
            require(stat.S_ISREG(os.fstat(fd).st_mode),"expected regular input file")
        except BaseException:
            os.close(fd)
            raise
        with os.fdopen(fd,"rb") as f:
            raw=f.read(limit+1)
    except OSError as e:
        raise ValueError("unreadable or non-regular input file") from e
    require(len(raw)<=limit,"input exceeds size limit")
    return raw

def check_new_outputs(*paths,trace_dir=None):
    seen=set()
    trace_root=Path(trace_dir).resolve() if trace_dir is not None else None
    for raw_path in paths:
        if raw_path is None:continue
        p=Path(raw_path)
        if p.exists() or p.is_symlink():
            raise FileExistsError(f"output already exists: {p}")
        resolved=p.resolve()
        require(resolved not in seen,"duplicate output path")
        if trace_root is not None and raw_path!=trace_dir:
            require(not resolved.is_relative_to(trace_root),"output path inside trace directory")
        seen.add(resolved)

def parse(doc):
    require(isinstance(doc,dict) and isinstance(doc.get("matches"),list),"expected match list")
    matches=[];seen=set();pair=set()
    require(len(doc["matches"])<=500,"unexpected season size")
    for record in doc["matches"]:
        g=record.get("round","")
        match=re.fullmatch(r"Matchday (\d+)",g)
        require(match is not None,"invalid matchday")
        day=date.fromisoformat(record["date"])
        home,away=record["team1"],record["team2"]
        require(isinstance(home,str) and isinstance(away,str) and home!=away,"invalid teams")
        key=(day,home,away)
        require(key not in seen and (home,away) not in pair,"duplicate fixture")
        seen.add(key);pair.add((home,away))
        ft=record.get("score",{}).get("ft")
        require(isinstance(ft,list) and len(ft)==2 and all(type(x) is int and 0<=x<=30 for x in ft),"missing/nonfinal score")
        matches.append((day,int(match.group(1)),home,away,ft[0],ft[1]))
    return sorted(matches)

def canonical_digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def select_side(visible, policy):
    if policy=="home":return "home"
    def rate(side):
        prior=visible[side+"_prior_clean_sheets"]
        return (sum(prior)+PSEUDOCOUNT*PRIOR_RATE)/(len(prior)+PSEUDOCOUNT)
    if policy!="prior-rate":raise ValueError("unknown policy")
    return "home" if rate("home")>=rate("away") else "away"

def independent_reward(side, home_goals, away_goals):
    require(side in ("home","away"),"invalid choice")
    return 4*int((away_goals if side=="home" else home_goals)==0)

def evaluate(matches,cutoff=CUTOFF,local_records=None):
    # Build candidate decisions by day batch; no score from that same
    # calendar day is in the feature history, even if a game finished earlier.
    history=defaultdict(list);batches=defaultdict(list)
    for m in matches:batches[m[0]].append(m)
    totals={"development":0,"held_out":0};coverage={"development":0,"held_out":0}
    rows=[]
    for day,day_matches in sorted(batches.items()):
        for _,gw,home,away,hg,ag in day_matches:
            split="held_out" if day>=cutoff else "development"
            totals[split]+=1
            # Matching eligibility for both baseline policies.
            if len(history[home])<MIN_PREVIOUS or len(history[away])<MIN_PREVIOUS:continue
            coverage[split]+=1
            visible={"matchday":gw,"date":day.isoformat(),
                     "home_prior_clean_sheets":history[home][-WINDOW:],
                     "away_prior_clean_sheets":history[away][-WINDOW:]}
            # Candidate choices receive no target goals. The verifier reads the
            # independent factual result only after both choices are formed.
            actions={policy:select_side(visible,policy) for policy in ("home","prior-rate")}
            if split=="held_out":
                home_reward=independent_reward(actions["home"],hg,ag)
                defensive_reward=independent_reward(actions["prior-rate"],hg,ag)
                rows.append((gw,home_reward,defensive_reward,int(actions["prior-rate"]!="home")))
                if local_records is not None:
                    # Match identity is a local pseudonym; no club names in
                    # trace, no outcome data in candidate trajectory.
                    observation_id=canonical_digest([day.isoformat(),home,away])
                    for policy,side in actions.items():
                        local_records.append((observation_id,visible,policy,side,(hg,ag)))
        for _,gw,home,away,hg,ag in day_matches:
            history[home].append(int(ag==0));history[away].append(int(hg==0))
    groups=defaultdict(list)
    for gw,h,d,disagree in rows:groups[gw].append((h,d,disagree))
    n=len(rows)
    require(n>0,"no common held-out matches")
    diffs=[d-h for _,h,d,_ in rows]
    # Paired resampling of gameweek groups, retaining all matches per sampled
    # group; not an independent-player or independent-fixture confidence claim.
    rng=random.Random(BOOTSTRAP_SEED)
    keys=sorted(groups)
    samples=[]
    for _ in range(BOOTSTRAP_N):
        picked=[r for _ in keys for r in groups[rng.choice(keys)]]
        samples.append(sum(d-h for h,d,_ in picked)/len(picked))
    samples.sort()
    return {"schema":"defence-choice-proxy/v1","claim":"retrospective fixture-conditioned team clean-sheet proxy, not FPL player outcomes",
            "cutoff":cutoff.isoformat(),"total_matches":len(matches),"matched_coverage":{k:{"total":totals[k],"eligible":coverage[k],"missing":totals[k]-coverage[k]} for k in totals},
            "held_out":{"matches":n,"gameweek_clusters":len(keys),"home_points":sum(h for _,h,_,_ in rows),"prior_rate_points":sum(d for _,_,d,_ in rows),
                        "home_mean":sum(h for _,h,_,_ in rows)/n,"prior_rate_mean":sum(d for _,_,d,_ in rows)/n,
                        "paired_mean_difference":statistics.mean(diffs),"policy_disagreements":sum(x for *_,x in rows),
                        "paired_cluster_bootstrap_95":[samples[int(.025*BOOTSTRAP_N)],samples[int(.975*BOOTSTRAP_N)-1]]},
            "gameweek_aggregates":[{"matchday":g,"matched":len(groups[g]),"home_points":sum(h for h,_,_ in groups[g]),"prior_rate_points":sum(d for _,d,_ in groups[g])} for g in keys],
            "method":{"prior_rate":PRIOR_RATE,"pseudocount":PSEUDOCOUNT,"window":WINDOW,"minimum_previous":MIN_PREVIOUS,"strict_prior_day":True,"bootstrap_seed":BOOTSTRAP_SEED,"bootstrap_draws":BOOTSTRAP_N}}

def write_json_atomic_in_dir(dir_fd, name, obj, mode=0o666):
    require(isinstance(name,str) and bool(name) and "/" not in name and "\\" not in name and name not in (".",".."),"invalid output filename")
    payload=(json.dumps(obj,sort_keys=True,indent=2,allow_nan=False)+"\n").encode("utf-8")
    try:
        os.lstat(name,dir_fd=dir_fd)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError(f"output already exists: {name}")
    flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0)
    tmp_name=None
    fd=None
    for _ in range(16):
        candidate=f".{name}.{secrets.token_hex(8)}.tmp"
        try:
            fd=os.open(candidate,flags,mode,dir_fd=dir_fd)
            tmp_name=candidate
            break
        except FileExistsError:
            continue
    if fd is None or tmp_name is None:
        raise FileExistsError(f"unable to allocate temp file for {name}")
    try:
        with os.fdopen(fd,"wb") as f:
            fd=None
            f.write(payload)
            f.flush()
        os.link(tmp_name,name,src_dir_fd=dir_fd,dst_dir_fd=dir_fd)
        os.unlink(tmp_name,dir_fd=dir_fd)
        tmp_name=None
    except BaseException:
        if fd is not None:
            try:os.close(fd)
            except OSError:pass
        if tmp_name is not None:
            try:os.unlink(tmp_name,dir_fd=dir_fd)
            except OSError:pass
        raise
    return payload

def write_json_atomic(path, obj, mode=0o666):
    if isinstance(path,str) and not path:
        raise ValueError("output path must not be empty")
    p=Path(path)
    if not p.name or p.name in (".",".."):
        raise ValueError(f"invalid output path: {p}")
    payload=(json.dumps(obj,sort_keys=True,indent=2,allow_nan=False)+"\n").encode("utf-8")
    p.parent.mkdir(parents=True,exist_ok=True)
    dir_fd=os.open(p.parent,os.O_RDONLY|getattr(os,"O_DIRECTORY",0))
    try:
        write_json_atomic_in_dir(dir_fd,p.name,obj,mode=mode)
    finally:
        os.close(dir_fd)
    return payload

def write_local_evidence(directory,records):
    directory=Path(directory)
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(f"output already exists: {directory}")
    directory.mkdir(mode=0o700,parents=False,exist_ok=False)
    dir_flags=os.O_RDONLY|getattr(os,"O_DIRECTORY",0)|getattr(os,"O_NOFOLLOW",0)
    dir_fd=None
    traces_fd=None
    try:
        dir_fd=os.open(directory,dir_flags)
        os.mkdir("traces",0o700,dir_fd=dir_fd)
        traces_fd=os.open("traces",dir_flags,dir_fd=dir_fd)
        verifier=[];trace_digests=[]
        for observation,visible,policy,side,actual in records:
            tid="defence-"+canonical_digest([observation,policy])[:24]
            trace={"schema_version":"ATIF-v1.8","trajectory_id":tid,"agent":{"name":"defence-choice-proxy","version":"1"},
                   "extra":{"partial_capture":True,"capture_kind":"decision-candidate-only","observation_sha256":observation,
                            "experiment":"retrospective-team-proxy"},
                   "steps":[{"step_id":1,"source":"user","message":json.dumps(visible,sort_keys=True,allow_nan=False)},
                            {"step_id":2,"source":"agent","message":json.dumps({"policy":policy,"choice":side},sort_keys=True,allow_nan=False)}]}
            h=canonical_digest(trace);trace_digests.append(h)
            write_json_atomic_in_dir(traces_fd,tid+".json",trace,mode=0o600)
            verifier.append({"trace_sha256":h,"policy":policy,"target_goals":list(actual),"proxy_reward":independent_reward(side,*actual)})
        write_json_atomic_in_dir(dir_fd,"verifier-outcomes.json",{"schema":"defence-choice-local-verifier/v1","outcomes":verifier},mode=0o600)
        return {"schema":"defence-choice-local-evidence-summary/v1","candidate_traces":len(trace_digests),
                "verifier_outcomes":len(verifier),"trace_manifest_sha256":canonical_digest(sorted(trace_digests)),
                "verifier_manifest_sha256":canonical_digest(verifier),
                "claim":"local retrospective candidate traces, separate deterministic team-proxy outcomes; not official FPL parity"}
    except BaseException:
        if not directory.is_symlink():
            shutil.rmtree(directory,ignore_errors=True)
        raise
    finally:
        if traces_fd is not None:
            try:os.close(traces_fd)
            except OSError:pass
        if dir_fd is not None:
            try:os.close(dir_fd)
            except OSError:pass

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("data");p.add_argument("--sha256",required=True);p.add_argument("--out",required=True)
    p.add_argument("--local-trace-dir");p.add_argument("--trace-evidence")
    a=p.parse_args();raw=read_bounded(a.data)
    require(a.sha256==SOURCE_SHA256 and sha256(raw).hexdigest()==SOURCE_SHA256,"input bytes differ from pinned source digest")
    matches=parse(json.loads(raw))
    require(len(matches)==380 and len({t for _,_,h,a,_,_ in matches for t in (h,a)})==20,"unexpected season coverage")
    require(bool(a.local_trace_dir)==bool(a.trace_evidence),"trace directory and summary must be supplied together")
    check_new_outputs(a.out,a.local_trace_dir,a.trace_evidence,trace_dir=a.local_trace_dir)
    records=[] if a.local_trace_dir else None
    result=evaluate(matches,local_records=records)
    result["source"]={"repository":"https://github.com/openfootball/football.json","revision":SOURCE_REVISION,"path":SOURCE_PATH,"sha256":a.sha256,"license":"CC0-1.0"}
    # Pre-validate serialization before creating any outputs on disk.
    json.dumps(result,sort_keys=True,indent=2,allow_nan=False)
    created_dir=None
    created_files=[]
    try:
        if records is not None:
            evidence=write_local_evidence(a.local_trace_dir,records)
            created_dir=Path(a.local_trace_dir)
            write_json_atomic(a.trace_evidence,evidence)
            created_files.append(Path(a.trace_evidence))
        write_json_atomic(a.out,result)
        created_files.append(Path(a.out))
    except BaseException:
        for f in reversed(created_files):
            try:f.unlink()
            except OSError:pass
        if created_dir is not None and not created_dir.is_symlink():
            shutil.rmtree(created_dir,ignore_errors=True)
        raise

if __name__=="__main__":main()
