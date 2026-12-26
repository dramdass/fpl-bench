"""Post-study teaching gate: validation only, never opens held-out labels.

This is a prospective design example, not part of the preregistered study.
The candidate and both baselines are frozen by the original protocol.
"""
import argparse
from pathlib import Path
import json
from evaluate import base, load, observations, fit, choose

# Fixed illustrative gate; integer arithmetic avoids boundary ambiguity.
POLICY="verified-feedback"
BASELINES=("home","prior-rate")
MIN_COVERAGE_PERCENT=80
MIN_GAIN_POINTS_PER_100=5

def gate(rows, total, fitted):
    base.require(type(total) is int and total>0 and 0<=len(rows)<=total,"invalid validation coverage")
    n=len(rows)
    scores={p:0 for p in (POLICY,*BASELINES)}
    for _,visible,target in rows:
        for policy in scores:
            action=choose(visible,policy,{POLICY:fitted})
            scores[policy]+=base.independent_reward(action,*target)
    coverage_ok=n>0 and n*100>=total*MIN_COVERAGE_PERCENT
    gains={p:scores[POLICY]-scores[p] for p in BASELINES}
    gain_checks={p:n>0 and gain*100>=MIN_GAIN_POINTS_PER_100*n for p,gain in gains.items()}
    return {"schema":"defence-validation-promotion-gate/v1","role":"validation-only",
            "candidate":POLICY,"baselines":list(BASELINES),
            "candidate_rule_sha256":base.canonical_digest(fitted),"matched":n,"total":total,
            "minimum_coverage_percent":MIN_COVERAGE_PERCENT,
            "minimum_gain_points_per_100_matched":MIN_GAIN_POINTS_PER_100,
            "points":scores,"paired_total_gains":gains,"coverage_pass":coverage_ok,
            "gain_pass":gain_checks,"promote":coverage_ok and all(gain_checks.values()),
            "claim":"post-study illustration, not preregistered selection or a guarantee of test performance"}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", required=True)
    parser.add_argument("--validation", required=True)
    parser.add_argument("--out", required=True)
    args=parser.parse_args()
    train, train_meta=load(args.train,"train")
    validation, validation_meta=load(args.validation,"validation")
    # The loader validates pinned role-specific Git blobs; test input cannot
    # masquerade as either role. No test path or test-label argument exists.
    result=gate(observations(validation),len(validation),fit(observations(train)))
    result["sources"]={"train":train_meta,"validation":validation_meta}
    with Path(args.out).open("x") as f:
        json.dump(result,f,sort_keys=True,indent=2);f.write("\n")
if __name__=="__main__":main()
