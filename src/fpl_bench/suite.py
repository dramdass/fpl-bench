"""Offline grouped policy benchmark. Candidate interface never needs oracle files."""
from collections import defaultdict
from dataclasses import asdict
import json
import os
from pathlib import Path
from .replay import (
    MAX_JSON_BYTES,
    action_from,
    compact_illegal_action,
    digest,
    parse_visible,
    read,
    read_with_sha256,
)
from .environment import apply, require
from .verifier import evaluate_receipt, validate_candidate_row

def asset(root, name):
    require(
        isinstance(name,str)
        and bool(name)
        and "/" not in name
        and "\\" not in name
        and Path(name).name==name
        and name not in (".",".."),
        "asset must be basename",
    )
    p=root/name
    require(p.resolve().parent==root.resolve(),"asset escapes fixture directory")
    return p

def _open_dir(path):
    try:
        return os.open(path,os.O_RDONLY|getattr(os,"O_DIRECTORY",0))
    except OSError as e:
        raise ValueError("unreadable or non-directory fixture root") from e

def load_inputs(manifest):
    manifest=Path(manifest)
    require(bool(manifest.name) and manifest.name not in (".",".."),"invalid manifest path")
    dir_fd=_open_dir(manifest.parent)
    try:
        m,_=read_with_sha256(manifest.name,dir_fd=dir_fd)
        require(isinstance(m,dict) and set(m)=={"schema","inputs"} and m["schema"]=="fpl-suite-visible/v1" and isinstance(m["inputs"],list) and 1<=len(m["inputs"])<=256,"invalid visible manifest")
        seen=set(); eligible={}; rejected={}
        for row in m["inputs"]:
            require(isinstance(row,dict) and set(row)=={"id","file","sha256"} and isinstance(row["id"],str) and row["id"] and row["id"] not in seen,"duplicate/invalid input")
            seen.add(row["id"])
            path=asset(manifest.parent,row["file"])
            doc,_=read_with_sha256(path.name,dir_fd=dir_fd)
            require(digest(doc)==row["sha256"],"visible input manifest mismatch")
            try:doc,rules,state,players=parse_visible(doc)
            except ValueError as e:rejected[row["id"]]=str(e);continue
            key=digest(doc)
            require(key not in eligible,"duplicate visible digest")
            eligible[key]=(doc,rules,state,players)
        return m,eligible,rejected
    finally:
        os.close(dir_fd)

def visible_bundle(manifest):
    m,eligible,_=load_inputs(manifest)
    return {"schema":"fpl-policy-inputs/v1","manifest_sha256":digest(m),
            "observations":{key:doc for key,(doc,*_) in sorted(eligible.items())}}

def submit(manifest, policy_path):
    m,eligible,rejected=load_inputs(manifest)
    policies=read(policy_path)
    require(isinstance(policies,dict) and set(policies)=={"schema","policies"} and policies["schema"]=="fpl-policies/v1" and isinstance(policies["policies"],dict) and 1<=len(policies["policies"])<=32,"policy schema")
    result={}
    for name,actions in sorted(policies["policies"].items()):
        require(isinstance(name,str) and 0<len(name)<=100 and isinstance(actions,dict) and set(actions)<=set(eligible),"policy includes unknown or rejected observation")
        case={}
        for key,action in sorted(actions.items()):
            _,rules,state,players=eligible[key]
            try:
                tr=apply(rules,state,players,action_from(action))
                case[key]={"legal":True,"action":action,"hit":tr.hit,"next_state":asdict(tr.state)}
            except ValueError as e:
                case[key]={"legal":False,"action":compact_illegal_action(action),"reason":str(e)}
        result[name]=case
    require(result,"at least one policy is required")
    submission={"schema":"fpl-suite-submission/v1","manifest_sha256":digest(m),"policies":result,
                "eligible":sorted(eligible),"rejected":rejected}
    serialized=(json.dumps(submission,sort_keys=True,indent=2,allow_nan=False)+"\n").encode("utf-8")
    require(len(serialized)<=MAX_JSON_BYTES,"submission exceeds byte limit")
    return submission

def receipts(submitted, eligible):
    for key in sorted(eligible):
        yield key,{"schema":"fpl-candidates/v1","visible_sha256":key,
                   "candidates":{name:actions[key] for name,actions in submitted["policies"].items() if key in actions}}

def validate_submission(submitted,m,eligible,rejected):
    require(isinstance(submitted,dict) and set(submitted)=={"schema","manifest_sha256","policies","eligible","rejected"}
            and submitted["schema"]=="fpl-suite-submission/v1" and submitted["manifest_sha256"]==digest(m)
            and submitted["eligible"]==sorted(eligible) and submitted["rejected"]==rejected,"submission manifest mismatch")
    require(isinstance(submitted["policies"],dict) and 1<=len(submitted["policies"])<=32,"submission policy set required")
    for name,actions in submitted["policies"].items():
        require(isinstance(name,str) and 0<len(name)<=100 and isinstance(actions,dict) and set(actions)<=set(eligible),"unknown observation or invalid policy")
        for key,receipt in actions.items():
            _,rules,state,players=eligible[key]
            validate_candidate_row(rules,state,players,receipt)

def traces(manifest, submission_path):
    m,eligible,rejected=load_inputs(manifest)
    submitted=read(submission_path)
    validate_submission(submitted,m,eligible,rejected)
    for key,receipt in receipts(submitted,eligible):
        r=digest(receipt)
        yield {"schema_version":"ATIF-v1.8","trajectory_id":"synthetic-suite-"+r[:24],
               "agent":{"name":"fpl-policy-receipt","version":"0.1.5"},
               "extra":{"synthetic":True,"visible_sha256":key,"receipt_sha256":r,"submission_sha256":digest(submitted),
                        "partial_capture":True,"capture_kind":"decision-candidate-only"},
               "steps":[{"step_id":1,"source":"user","message":"Submit one policy action per predeadline observation."},
                        {"step_id":2,"source":"agent","message":json.dumps(receipt,sort_keys=True,allow_nan=False)}]}

def score(manifest, submission_path, oracle_manifest):
    m,eligible,rejected=load_inputs(manifest)
    submitted=read(submission_path)
    oracle_manifest=Path(oracle_manifest)
    require(bool(oracle_manifest.name) and oracle_manifest.name not in (".",".."),"invalid oracle manifest path")
    validate_submission(submitted,m,eligible,rejected)
    oracle_dir_fd=_open_dir(oracle_manifest.parent)
    try:
        oracle,_=read_with_sha256(oracle_manifest.name,dir_fd=oracle_dir_fd)
        require(isinstance(oracle,dict) and set(oracle)=={"schema","visible_manifest_sha256","cases"} and oracle["schema"]=="fpl-suite-oracle/v1" and oracle["visible_manifest_sha256"]==digest(m) and isinstance(oracle["cases"],list) and 1<=len(oracle["cases"])<=2048,"oracle manifest mismatch")
        rows=[];seen=set();used=set()
        by_observation=dict(receipts(submitted,eligible))
        for case in oracle["cases"]:
            require(isinstance(case,dict) and set(case)=={"id","family","visible_sha256","outcome","outcome_sha256"} and all(isinstance(case[k],str) and case[k] for k in ("id","family","visible_sha256","outcome","outcome_sha256")) and case["id"] not in seen,"duplicate/invalid case")
            seen.add(case["id"]);key=case["visible_sha256"];require(key in eligible,"oracle references noneligible input")
            outpath=asset(oracle_manifest.parent,case["outcome"])
            outcome,_=read_with_sha256(outpath.name,dir_fd=oracle_dir_fd)
            require(digest(outcome)==case["outcome_sha256"],"outcome digest mismatch")
            require(isinstance(outcome,dict) and isinstance(outcome.get("scores"),list) and all(isinstance(r,dict) and isinstance(r.get("id"),str) for r in outcome["scores"]),"invalid outcome labels")
            label_digest=digest(sorted(outcome["scores"],key=lambda r:r["id"]))
            require((key,label_digest) not in used,"duplicate outcome for observation")
            used.add((key,label_digest))
            doc,*_=eligible[key]
            # One receipt is reused for every outcome attached to the same
            # observation. Candidate policies cannot choose per realized result.
            receipt=by_observation[key]
            report=evaluate_receipt(doc,receipt,outcome)
            for name in submitted["policies"]:
                status=report["results"].get(name)
                rows.append({"case":case["id"],"family":case["family"],"observation":key,"policy":name,
                             "receipt_sha256":digest(receipt),"outcome_sha256":digest(outcome),
                             "status":"missing_action" if status is None else "scored" if status["legal"] else "illegal",
                             "net":status["net"] if status and status["legal"] else None})
    finally:
        os.close(oracle_dir_fd)
    require({k for k,_ in used}==set(eligible),"eligible observation lacks oracle case")
    summary={}
    for name in submitted["policies"]:
        selected=[r for r in rows if r["policy"]==name]
        coverage={s:sum(r["status"]==s for r in selected) for s in ("scored","illegal","missing_action")}
        # Mean only over scored cases. Never rank incomplete policies as if
        # their omitted cases were free; all-policy comparison requires common support.
        summary[name]={"coverage":coverage,"mean_net_scored":sum(r["net"] for r in selected if r["status"]=="scored")/coverage["scored"] if coverage["scored"] else None}
    common=[c for c in seen if all(r["status"]=="scored" for r in rows if r["case"]==c)]
    for name in submitted["policies"]:
        groups=defaultdict(list)
        for row in rows:
            if row["policy"]==name and row["case"] in common:
                groups[row["observation"]].append(row["net"])
        summary[name]["common_observation_mean"]=sum(sum(v)/len(v) for v in groups.values())/len(groups) if groups else None
        summary[name]["common_observations"]=len(groups)
    return {"schema":"fpl-suite-report/v1","synthetic":True,"manifest_sha256":digest(m),"submission_sha256":digest(submitted),
            "oracle_manifest_sha256":digest(oracle),"observation_count":len(eligible),"case_count":len(seen),
            "rejected_inputs":rejected,"common_scored_cases":sorted(common),"rows":rows,"policies":summary}
