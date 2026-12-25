"""Retrospective club-level clean-sheet choice proxy, not official FPL points.

Method fixed before loading the selected held-out season results. Candidate
choices use only already-completed strictly earlier calendar-day scores;
the target fixture (home/away identity) is supplied retrospectively.
"""
from collections import defaultdict
from datetime import date
from hashlib import sha256
import argparse,json,random,statistics,re
from pathlib import Path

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

def evaluate(matches,cutoff=CUTOFF):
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
            def rate(team):
                recent=history[team][-WINDOW:]
                return (sum(recent)+PSEUDOCOUNT*PRIOR_RATE)/(len(recent)+PSEUDOCOUNT)
            # Ties choose home. All choices fixed before consuming target result.
            defensive=home if rate(home)>=rate(away) else away
            if split=="held_out":
                home_reward=4*int(ag==0)
                defensive_reward=4*int((ag==0) if defensive==home else (hg==0))
                rows.append((gw,home_reward,defensive_reward,int(defensive!=home)))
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

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("data");p.add_argument("--sha256",required=True);p.add_argument("--out",required=True)
    a=p.parse_args();raw=Path(a.data).read_bytes()
    require(len(raw)<=2*1024*1024,"input exceeds size limit")
    require(a.sha256==SOURCE_SHA256 and sha256(raw).hexdigest()==SOURCE_SHA256,"input bytes differ from pinned source digest")
    matches=parse(json.loads(raw))
    require(len(matches)==380 and len({t for _,_,h,a,_,_ in matches for t in (h,a)})==20,"unexpected season coverage")
    result=evaluate(matches)
    result["source"]={"repository":"https://github.com/openfootball/football.json","revision":SOURCE_REVISION,"path":SOURCE_PATH,"sha256":a.sha256,"license":"CC0-1.0"}
    with Path(a.out).open("x") as f:json.dump(result,f,indent=2,sort_keys=True);f.write("\n")

if __name__=="__main__":main()
