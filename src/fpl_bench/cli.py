import argparse,json
from pathlib import Path
from .replay import offer,digest,read
from .verifier import evaluate,validate_candidates

def write(path,obj):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    with Path(path).open("x") as f:
        json.dump(obj,f,sort_keys=True,indent=2,allow_nan=False);f.write("\n")

def check_outputs(paths):
    seen=set()
    for path in paths:
        p=Path(path)
        if p.exists() or p.is_symlink():
            raise FileExistsError(f"output already exists: {p}")
        resolved=p.resolve()
        if resolved in seen:
            raise ValueError(f"duplicate output path: {p}")
        seen.add(resolved)

def write_all(items):
    check_outputs([path for path,_ in items])
    written=[]
    try:
        for path,obj in items:
            write(path,obj)
            written.append(Path(path))
    except BaseException:
        for p in reversed(written):
            try:p.unlink()
            except OSError:pass
        raise

def build_trace(visible_path, candidates_path):
    visible,chosen=read(visible_path),read(candidates_path)
    validate_candidates(visible,chosen,allow_empty=False)
    return {"schema_version":"ATIF-v1.8","trajectory_id":"synthetic-"+digest(chosen)[:24],
            "agent":{"name":"fpl-bench-fixture","version":"0.1.3"},
            "extra":{"synthetic":True,"visible_sha256":digest(visible),"candidate_sha256":digest(chosen),"capture_kind":"decision-candidate-only","partial_capture":True},
            "steps":[{"step_id":1,"source":"user","message":"Compare legal actions from predeadline synthetic evidence."},
                     {"step_id":2,"source":"agent","message":json.dumps(chosen,sort_keys=True)}]}

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest="cmd",required=True)
    q=sub.add_parser("offer");q.add_argument("visible");q.add_argument("actions");q.add_argument("out")
    q=sub.add_parser("verify");q.add_argument("visible");q.add_argument("candidates");q.add_argument("oracle");q.add_argument("out")
    q=sub.add_parser("trace");q.add_argument("visible");q.add_argument("candidates");q.add_argument("out")
    q=sub.add_parser('suite-submit');q.add_argument('manifest');q.add_argument('policies');q.add_argument('out')
    q=sub.add_parser('suite-score');q.add_argument('manifest');q.add_argument('submission');q.add_argument('oracle_manifest');q.add_argument('out')
    q=sub.add_parser('suite-trace');q.add_argument('manifest');q.add_argument('submission');q.add_argument('out')
    q=sub.add_parser('suite-inputs');q.add_argument('manifest');q.add_argument('out')
    q=sub.add_parser('run-policy');q.add_argument('manifest');q.add_argument('name');q.add_argument('policy_out');q.add_argument('report_out');q.add_argument('--timeout',type=float,default=10);q.add_argument('--trusted-local',action='store_true');q.add_argument('command',nargs=argparse.REMAINDER)
    q=sub.add_parser('asof-select');q.add_argument('manifest');q.add_argument('receipt');q.add_argument('--synthetic-visible-out')
    a=p.parse_args()
    if a.cmd=="offer": result=offer(a.visible,a.actions)
    elif a.cmd=="verify": result=evaluate(a.visible,a.candidates,a.oracle)
    elif a.cmd=='asof-select':
        from .asof import select
        outputs=[a.receipt]+([a.synthetic_visible_out] if a.synthetic_visible_out else [])
        check_outputs(outputs)
        receipt,visible=select(a.manifest,materialize=bool(a.synthetic_visible_out))
        items=([(a.synthetic_visible_out,visible)] if visible is not None else [])+[(a.receipt,receipt)]
        write_all(items);return
    elif a.cmd=='run-policy':
        from .runner import run_policy
        check_outputs([a.policy_out,a.report_out])
        command=a.command[1:] if a.command and a.command[0]=='--' else a.command
        policy,report=run_policy(a.manifest,a.name,command,a.timeout,trusted_local=a.trusted_local)
        write_all([(a.policy_out,policy),(a.report_out,report)])
        return
    elif a.cmd=='suite-inputs':
        from .suite import visible_bundle
        result=visible_bundle(a.manifest)
    elif a.cmd=='suite-submit':
        from .suite import submit
        result=submit(a.manifest,a.policies)
    elif a.cmd=='suite-trace':
        from .suite import traces
        items=[(Path(a.out)/(trace['trajectory_id']+'.json'),trace) for trace in traces(a.manifest,a.submission)]
        write_all(items)
        return
    elif a.cmd=='suite-score':
        from .suite import score
        result=score(a.manifest,a.submission,a.oracle_manifest)
    else:
        result=build_trace(a.visible,a.candidates)
    write(a.out,result)
