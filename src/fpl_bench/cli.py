import argparse,json
from pathlib import Path
from .replay import offer,digest,read
from .verifier import evaluate

def write(path,obj):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    with Path(path).open("x") as f:
        json.dump(obj,f,sort_keys=True,indent=2);f.write("\n")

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
        receipt,visible=select(a.manifest,materialize=bool(a.synthetic_visible_out))
        if visible is not None:write(a.synthetic_visible_out,visible)
        write(a.receipt,receipt);return
    elif a.cmd=='run-policy':
        from .runner import run_policy
        command=a.command[1:] if a.command and a.command[0]=='--' else a.command
        policy,report=run_policy(a.manifest,a.name,command,a.timeout,trusted_local=a.trusted_local)
        write(a.policy_out,policy);write(a.report_out,report)
        return
    elif a.cmd=='suite-inputs':
        from .suite import visible_bundle
        result=visible_bundle(a.manifest)
    elif a.cmd=='suite-submit':
        from .suite import submit
        result=submit(a.manifest,a.policies)
    elif a.cmd=='suite-trace':
        from .suite import traces
        for trace in traces(a.manifest,a.submission):write(Path(a.out)/(trace['trajectory_id']+'.json'),trace)
        return
    elif a.cmd=='suite-score':
        from .suite import score
        result=score(a.manifest,a.submission,a.oracle_manifest)
    else:
        visible,chosen=read(a.visible),read(a.candidates)
        if chosen["visible_sha256"]!=digest(visible):raise ValueError("candidate ancestry mismatch")
        result={"schema_version":"ATIF-v1.8","trajectory_id":"synthetic-"+digest(chosen)[:24],
                "agent":{"name":"fpl-bench-fixture","version":"0.1.2"},
                "extra":{"synthetic":True,"visible_sha256":digest(visible),"candidate_sha256":digest(chosen),"capture_kind":"decision-candidate-only","partial_capture":True},
                "steps":[{"step_id":1,"source":"user","message":"Compare legal actions from predeadline synthetic evidence."},
                         {"step_id":2,"source":"agent","message":json.dumps(chosen,sort_keys=True)}]}
    write(a.out,result)
