"""Pre-registered retrospective season transfer; see PREREGISTRATION.md."""
import argparse
from collections import defaultdict
from hashlib import sha1, sha256
import importlib.util
import json
from pathlib import Path
import random
import re
import shutil

spec = importlib.util.spec_from_file_location("defence", Path(__file__).parents[1]/"defence-choice/evaluate.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
SOURCES = {
    "train": (
        "2022-23",
        "0b6230e60d8cd7402810a5f515f6762d8b385b74",
        "8d09f0f9846981626cdfec48903e1f21e7c79aabe6f92535c9e092e8e79b808b",
    ),
    "validation": (
        "2023-24",
        "f62b11dfaf06cffd1236c2777caebb880a0cfea1",
        "03e13eafbf78dfe00d7e89dd3bf6643986eb6e8fd86c7664aeb8c5bc0bed88d0",
    ),
    "test": (
        "2025-26",
        "41e223ee5954e6b634beb4bc70d7188b3183c665",
        "d6070bdf731546ccf97767f062e8af4bd26dd309dee69f6092025bf9c78f43c1",
    ),
}
POLICIES = ("home", "prior-rate", "verified-feedback", "misaligned-feedback")
SEED = 20261225

TEXT_REVISION = "cfb3b0c1c229263591b0cf8d6f95b5d8657d0c8d"
TEXT_BLOB = "918adf1c0af4f613c73530cb528ab0df72461cfb"
TEXT_SHA256 = "38c1de56c9e9b6662c7efc1420b7e1fe00dddbb502fe72d8f759e773ba3c093b"

def normalize_short_scores(doc, text_raw):
    # 27 short scores in the frozen 2025/26 JSON are not documented in
    # the README. Resolve only against the pinned upstream Football.TXT.
    blob = sha1(b"blob " + str(len(text_raw)).encode() + b"\0" + text_raw).hexdigest()
    text_digest = sha256(text_raw).hexdigest()
    base.require(blob == TEXT_BLOB and text_digest == TEXT_SHA256, "upstream text differs from pinned blob/sha256")
    def norm(team):
        return re.sub(r"(^afc | afc$| fc$)", "", team.strip().lower())
    expected={}
    for m in re.finditer(r"^\s*\d{1,2}:\d{2}\s+(.*?)\s+(\d+)-(\d+)(?:\s+\(\d+-\d+\))?\s+(.*?)\s*$", text_raw.decode(), re.M):
        key=norm(m[1]),norm(m[4])
        base.require(key not in expected,"duplicate upstream pair")
        expected[key]=[int(m[2]),int(m[3])]
    base.require(len(expected)==380,"incomplete upstream source")
    count=0
    for record in doc["matches"]:
        if isinstance(record.get("score"),list):
            key=norm(record["team1"]),norm(record["team2"])
            base.require(expected.get(key)==record["score"],"short-form score not corroborated")
            record["score"]={"ft":record["score"]}
            count+=1
    base.require(count==27,"unexpected short-form score count")
    return count

def load(path, role, text_path=None):
    raw = base.read_bounded(path)
    blob = sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    digest_sha256 = sha256(raw).hexdigest()
    season, expected_blob, expected_sha256 = SOURCES[role]
    base.require(blob == expected_blob and digest_sha256 == expected_sha256, "source differs from preregistered git blob/sha256")
    doc=json.loads(raw)
    short_scores=0
    if role=="test":
        base.require(text_path is not None,"upstream score corroboration required")
        short_scores=normalize_short_scores(doc,base.read_bounded(text_path))
    matches = base.parse(doc)
    teams = {t for _,_,h,a,_,_ in matches for t in (h,a)}
    base.require(len(matches)==380 and len(teams)==20, "incomplete season")
    base.require({(h,a) for _,_,h,a,_,_ in matches} == {(h,a) for h in teams for a in teams if h != a},"incomplete round robin")
    base.require(all(str(day.year) in (season[:4], "20"+season[-2:]) for day,*_ in matches),"wrong season date")
    return matches, {"season":season,"blob_sha1":blob,"sha256":digest_sha256,"corroborated_short_scores":short_scores}

def observations(matches):
    batches=defaultdict(list)
    history=defaultdict(list)
    for m in matches:batches[m[0]].append(m)
    rows=[]
    for day, matches_today in sorted(batches.items()):
        for _,gw,h,a,hg,ag in matches_today:
            if len(history[h])>=5 and len(history[a])>=5:
                visible={"matchday":gw,"date":day.isoformat(),
                         "home_prior_clean_sheets":history[h][-5:],
                         "away_prior_clean_sheets":history[a][-5:]}
                rows.append((base.canonical_digest([day.isoformat(),h,a]),visible,(hg,ag)))
        for _,_,h,a,hg,ag in matches_today:
            history[h].append(int(ag==0));history[a].append(int(hg==0))
    return rows

def feature(v):
    return sum(v["away_prior_clean_sheets"])-sum(v["home_prior_clean_sheets"])

def fit(rows, placebo=False):
    labels=[(base.independent_reward("away",*outcome)-base.independent_reward("home",*outcome))//4 for _,_,outcome in rows]
    if placebo:random.Random(SEED).shuffle(labels)
    counts={d:{"n":0,"label_sum":0} for d in range(-5,6)}
    for (_,v,_),label in zip(rows,labels,strict=True):
        cell=counts[feature(v)]
        cell["n"]+=1;cell["label_sum"]+=label
    return counts

def choose(v, policy, rules):
    if policy in ("home","prior-rate"):return base.select_side(v,policy)
    # Ten zero-centred pseudo-labels leave sign unchanged; explicit sign rule.
    return "away" if rules[policy][feature(v)]["label_sum"]>0 else "home"

def evaluate(rows, rules, total, local_records=None):
    base.require(bool(rows),"no common support")
    groups=defaultdict(list)
    choices={p:0 for p in POLICIES}
    for obs,v,target in rows:
        actions={p:choose(v,p,rules) for p in POLICIES}
        rewards={p:base.independent_reward(a,*target) for p,a in actions.items()}
        groups[v["matchday"]].append((actions,rewards))
        for p,a in actions.items():
            choices[p]+=int(a=="away")
            if local_records is not None:local_records.append((obs,v,p,a,target))
    n=len(rows)
    keys=sorted(groups)
    comparisons = [( "verified-feedback", q) for q in ("prior-rate","home","misaligned-feedback")]
    all_rows=[r for g in keys for r in groups[g]]
    policies={}
    for p in POLICIES:
        points=sum(r[1][p] for r in all_rows)
        policies[p]={"points":points,"mean":points/n,"away_choices":choices[p],"zero_reward":n-points//4}
    # Paired cluster totals and common group samples; avoid expanding matches per draw.
    differences={}
    for p,q in comparisons:
        clusters={g:sum(r[1][p]-r[1][q] for r in groups[g]) for g in keys}
        rng=random.Random(SEED)
        samples=[]
        for _ in range(10000):
            drawn=rng.choices(keys,k=len(keys))
            samples.append(sum(clusters[g] for g in drawn)/sum(len(groups[g]) for g in drawn))
        samples.sort()
        differences[p+" minus "+q]={"mean_difference":sum(clusters.values())/n,
              "disagreements":sum(r[0][p]!=r[0][q] for r in all_rows),
              "paired_cluster_bootstrap_95":[samples[250],samples[9749]]}
    return {"matched":n,"total":total,"excluded":total-n,"matchday_clusters":len(keys),
            "policies":policies,"contrasts":differences}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for role in SOURCES:p.add_argument("--"+role,required=True)
    p.add_argument("--test-text",required=True)
    p.add_argument("--out",required=True)
    p.add_argument("--local-trace-dir");p.add_argument("--trace-evidence")
    a=p.parse_args()
    base.require(bool(a.local_trace_dir)==bool(a.trace_evidence),"trace and evidence must be paired")
    base.check_new_outputs(a.out,a.local_trace_dir,a.trace_evidence,trace_dir=a.local_trace_dir)
    datasets={role:load(getattr(a,role),role,a.test_text) for role in SOURCES}
    rows={role:observations(m) for role,(m,_) in datasets.items()}
    rules={"verified-feedback":fit(rows["train"]),"misaligned-feedback":fit(rows["train"],True)}
    records=[] if a.local_trace_dir else None
    result={"schema":"defence-feedback-transfer/v1","claim":"retrospective verified-label association, team proxy not official FPL or LLM learning",
        "source_revision":base.SOURCE_REVISION,"test_text_source":{"revision":TEXT_REVISION,"blob_sha1":TEXT_BLOB},"sources":{role:meta for role,(_,meta) in datasets.items()},
        "fitted_rules":rules,"train": {"matched":len(rows["train"]),"total":len(datasets["train"][0]),"excluded":len(datasets["train"][0])-len(rows["train"])},
        "validation":evaluate(rows["validation"],rules,len(datasets["validation"][0])),
        "test":evaluate(rows["test"],rules,len(datasets["test"][0]),records)}
    # Pre-validate serialization before touching disk.
    json.dumps(result,sort_keys=True,indent=2,allow_nan=False)
    created_dir=None
    created_files=[]
    try:
        if records is not None:
            evidence=base.write_local_evidence(a.local_trace_dir,records)
            created_dir=Path(a.local_trace_dir)
            base.write_json_atomic(a.trace_evidence,evidence)
            created_files.append(Path(a.trace_evidence))
        base.write_json_atomic(a.out,result)
        created_files.append(Path(a.out))
    except BaseException:
        for f in reversed(created_files):
            try:f.unlink()
            except OSError:pass
        if created_dir is not None and not created_dir.is_symlink():
            shutil.rmtree(created_dir,ignore_errors=True)
        raise

if __name__=="__main__":main()
