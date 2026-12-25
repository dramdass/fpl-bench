"""Offline grouped policy benchmark. Candidate interface never needs oracle files."""
from collections import defaultdict
import json
from pathlib import Path
from .replay import read, digest, load_visible, action_from
from .environment import apply, require
from .verifier import evaluate_receipt

def asset(root, name):
    require(isinstance(name,str) and name and Path(name).name==name and name not in (".",".."),"asset must be basename")
    p=root/name
    require(p.resolve().parent==root.resolve(),"asset escapes fixture directory")
    return p

def load_inputs(manifest):
    manifest=Path(manifest)
    m=read(manifest)
    require(set(m)=={"schema","inputs"} and m["schema"]=="fpl-suite-visible/v1","invalid visible manifest")
    seen=set(); eligible={}; rejected={}
    for row in m["inputs"]:
        require(set(row)=={"id","file","sha256"} and row["id"] not in seen,"duplicate/invalid input")
        seen.add(row["id"])
        path=asset(manifest.parent,row["file"])
        require(digest(read(path))==row["sha256"],"visible input manifest mismatch")
        try:doc,rules,state,players=load_visible(path)
        except ValueError as e:rejected[row["id"]]=str(e);continue
        key=digest(doc)
        require(key not in eligible,"duplicate visible digest")
        eligible[key]=(path,rules,state,players)
    return m,eligible,rejected

def visible_bundle(manifest):
    m,eligible,_=load_inputs(manifest)
    return {"schema":"fpl-policy-inputs/v1","manifest_sha256":digest(m),
            "observations":{key:read(path) for key,(path,*_) in sorted(eligible.items())}}

def submit(manifest, policy_path):
    m,eligible,rejected=load_inputs(manifest)
    policies=read(policy_path)
    require(set(policies)=={"schema","policies"} and policies["schema"]=="fpl-policies/v1","policy schema")
    result={}
    for name,actions in sorted(policies["policies"].items()):
        require(isinstance(actions,dict) and set(actions)<=set(eligible),"policy includes unknown or rejected observation")
        case={}
        for key,action in sorted(actions.items()):
            _,rules,state,players=eligible[key]
            try:
                tr=apply(rules,state,players,action_from(action))
                from dataclasses import asdict
                case[key]={"legal":True,"action":action,"hit":tr.hit,"next_state":asdict(tr.state)}
            except ValueError as e:case[key]={"legal":False,"action":action,"reason":str(e)}
        result[name]=case
    require(result,"at least one policy is required")
    return {"schema":"fpl-suite-submission/v1","manifest_sha256":digest(m),"policies":result,
            "eligible":sorted(eligible),"rejected":rejected}

def receipts(submitted, eligible):
    for key in sorted(eligible):
        yield key,{"schema":"fpl-candidates/v1","visible_sha256":key,
                   "candidates":{name:actions[key] for name,actions in submitted["policies"].items() if key in actions}}

def traces(manifest, submission_path):
    m,eligible,rejected=load_inputs(manifest)
    submitted=read(submission_path)
    require(submitted["schema"]=="fpl-suite-submission/v1" and submitted["manifest_sha256"]==digest(m)
            and submitted["eligible"]==sorted(eligible) and submitted["rejected"]==rejected,"submission manifest mismatch")
    for key,receipt in receipts(submitted,eligible):
        r=digest(receipt)
        yield {"schema_version":"ATIF-v1.8","trajectory_id":"synthetic-suite-"+r[:24],
               "agent":{"name":"fpl-policy-receipt","version":"0.1.0"},
               "extra":{"synthetic":True,"visible_sha256":key,"receipt_sha256":r,"submission_sha256":digest(submitted),
                        "partial_capture":True,"capture_kind":"decision-candidate-only"},
               "steps":[{"step_id":1,"source":"user","message":"Submit one policy action per predeadline observation."},
                        {"step_id":2,"source":"agent","message":json.dumps(receipt,sort_keys=True)}]}

def score(manifest, submission_path, oracle_manifest):
    m,eligible,rejected=load_inputs(manifest)
    submitted=read(submission_path);oracle=read(oracle_manifest);oracle_manifest=Path(oracle_manifest)
    require(submitted["schema"]=="fpl-suite-submission/v1" and submitted["manifest_sha256"]==digest(m)
            and submitted["eligible"]==sorted(eligible) and submitted["rejected"]==rejected,"submission manifest mismatch")
    require(set(oracle)=={"schema","visible_manifest_sha256","cases"} and oracle["schema"]=="fpl-suite-oracle/v1" and oracle["visible_manifest_sha256"]==digest(m),"oracle manifest mismatch")
    rows=[];seen=set();used=set()
    by_observation=dict(receipts(submitted,eligible))
    for case in oracle["cases"]:
        require(set(case)=={"id","family","visible_sha256","outcome","outcome_sha256"} and case["id"] not in seen,"duplicate/invalid case")
        seen.add(case["id"]);key=case["visible_sha256"];require(key in eligible,"oracle references noneligible input")
        outpath=asset(oracle_manifest.parent,case["outcome"]);outcome=read(outpath)
        require(digest(outcome)==case["outcome_sha256"],"outcome digest mismatch")
        require((key,digest(outcome)) not in used,"duplicate outcome for observation")
        used.add((key,digest(outcome)))
        path,*_=eligible[key]
        # One receipt is reused for every outcome attached to the same
        # observation. Candidate policies cannot choose per realized result.
        receipt=by_observation[key]
        report=evaluate_receipt(path,receipt,outcome)
        for name in submitted["policies"]:
            status=report["results"].get(name)
            rows.append({"case":case["id"],"family":case["family"],"observation":key,"policy":name,
                         "receipt_sha256":digest(receipt),"outcome_sha256":digest(outcome),
                         "status":"missing_action" if status is None else "scored" if status["legal"] else "illegal",
                         "net":status["net"] if status and status["legal"] else None})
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
