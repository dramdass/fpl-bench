"""Adapt existing local defence-choice receipts to portable ATIF decision receipts.

The original verifier digest is supplied independently by the operator.
No real match records, candidate choices or outcomes are printed.
"""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from atif_evals.receipts import (
    DIGEST, SCHEMA, MAX_TRACES, MAX_TRACE_BYTES, MAX_RECEIPT_BYTES,
    raw_digest, strict_json, read_bounded, open_directory, candidate_names, is_digest, require, ReceiptError,
)

def _load_local_evaluate():
    path = Path(__file__).resolve().with_name("evaluate.py")
    spec = importlib.util.spec_from_file_location("_defence_choice_evaluate", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

_evaluate = _load_local_evaluate()
canonical_digest = _evaluate.canonical_digest
independent_reward = _evaluate.independent_reward

MAX_INPUT_BYTES=64*1024*1024

def private_write(path, doc):
    raw=(json.dumps(doc,indent=2,sort_keys=True,allow_nan=False)+"\n").encode()
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:f.write(raw)
    return hashlib.sha256(raw).hexdigest()

def convert(source, expected, out):
    source=Path(source);out=Path(out)
    with open_directory(source) as source_fd:
        raw=read_bounded("verifier-outcomes.json",MAX_RECEIPT_BYTES,dir_fd=source_fd)
        require(is_digest(expected) and hashlib.sha256(raw).hexdigest()==expected,"trusted legacy receipt digest mismatch")
        receipt=strict_json(raw)
        require(isinstance(receipt,dict) and set(receipt)=={"schema","outcomes"} and
                receipt["schema"]=="defence-choice-local-verifier/v1" and
                isinstance(receipt["outcomes"],list) and 0<len(receipt["outcomes"])<=MAX_TRACES,
                "invalid legacy verifier schema")
        by_trace={}
        for item in receipt["outcomes"]:
            require(isinstance(item,dict) and set(item)=={"trace_sha256","policy","target_goals","proxy_reward"},"invalid legacy receipt")
            digest=item["trace_sha256"];goals=item["target_goals"]
            require(is_digest(digest) and digest not in by_trace and isinstance(item["policy"],str) and
                    isinstance(goals,list) and len(goals)==2 and all(type(x) is int and 0<=x<=30 for x in goals) and
                    type(item["proxy_reward"]) is int and item["proxy_reward"] in (0,4),"invalid or duplicate legacy receipt")
            by_trace[digest]=item
        decisions=set();origins=set();candidates=[];total_bytes=0
        with open_directory("traces",dir_fd=source_fd) as trace_fd:
            names=candidate_names(trace_fd)
            for name in sorted(names):
                require(len(candidates)<MAX_TRACES,"invalid candidate entry")
                trace_raw=read_bounded(name,MAX_TRACE_BYTES,dir_fd=trace_fd)
                total_bytes+=len(trace_raw);require(total_bytes<=MAX_INPUT_BYTES,"legacy input too large")
                trace=strict_json(trace_raw)
                require(isinstance(trace,dict),"invalid legacy trace")
                digest=canonical_digest(trace)
                require(digest==raw_digest(trace) and digest not in origins,"duplicate or incompatible legacy trace digest")
                item=by_trace.get(digest)
                require(item is not None,"missing legacy receipt")
                extra=trace.get("extra");steps=trace.get("steps")
                require(trace.get("schema_version")=="ATIF-v1.8" and isinstance(extra,dict) and
                        extra.get("partial_capture") is True and extra.get("capture_kind")=="decision-candidate-only" and
                        is_digest(extra.get("observation_sha256")) and isinstance(steps,list) and len(steps)==2 and
                        all(isinstance(x,dict) for x in steps) and steps[0].get("source")=="user" and
                        steps[1].get("source")=="agent" and type(steps[0].get("step_id")) is int and steps[0]["step_id"]==1 and
                        type(steps[1].get("step_id")) is int and steps[1]["step_id"]==2,
                        "invalid legacy partial candidate")
                require(isinstance(steps[1].get("message"),str),"invalid legacy action")
                action=strict_json(steps[1]["message"].encode())
                require(isinstance(action,dict) and set(action)=={"policy","choice"} and action["policy"]==item["policy"] and
                        action["choice"] in ("home","away"),"mismatched action or policy")
                observation=extra["observation_sha256"];policy=item["policy"]
                decision=canonical_digest([observation,policy])
                require(trace.get("trajectory_id")=="defence-"+decision[:24] and decision not in decisions,
                        "invalid or duplicate logical decision")
                # Run the original domain verifier over the receipt's outcome facts.
                # Do not infer correctness from the agent's claim.
                reward=independent_reward(action["choice"],*item["target_goals"])
                require(reward==item["proxy_reward"],"legacy verifier reward disagrees with independent scorer")
                portable=copy.deepcopy(trace)
                portable["extra"]["decision_id"]=decision
                portable["extra"]["origin_trace_sha256"]=digest
                from harbor.models.trajectories import Trajectory
                Trajectory.model_validate(portable)
                candidates.append((decision,portable,{"decision_id":decision,"trace_sha256":raw_digest(portable),
                                                      "outcome":"passed" if reward==4 else "failed"}))
                origins.add(digest);decisions.add(decision)
            require(names==candidate_names(trace_fd),"legacy candidate census changed")
        require(bool(candidates) and origins==set(by_trace),"unmatched legacy decision or outcome")
    # Validate everything before creating new private files. Existing paths
    # are never replaced. Adapter is local, not an authenticity service.
    out.mkdir(mode=0o700,parents=False,exist_ok=False)
    (out/"traces").mkdir(mode=0o700)
    for decision,trace,_ in candidates:private_write(out/"traces"/(decision+".json"),trace)
    receipt_hash=private_write(out/"verifier-receipts.json",{"schema":SCHEMA,"trace_digest_algorithm":DIGEST,
                            "outcomes":[item for _,_,item in candidates]})
    return {"candidate_decisions":len(candidates),"portable_receipt_sha256":receipt_hash,
            "binding":"local conversion; trusted verifier authority must provide digest independently"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("--legacy-receipt-sha256",required=True);p.add_argument("--out",required=True,type=Path)
    a=p.parse_args()
    try:
        print(json.dumps(convert(a.source,a.legacy_receipt_sha256,a.out),indent=2))
    except (ValueError,OSError,TypeError,KeyError,ReceiptError):
        print("receipt adaptation failed; check independent digest, schema and scorer agreement",file=sys.stderr)
        return 1
    return 0
if __name__=="__main__":raise SystemExit(main())
