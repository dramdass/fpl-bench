import argparse,json,os,secrets,shutil
from pathlib import Path
from .replay import offer,digest,read
from .verifier import evaluate,validate_candidates

def _serialize_json(obj):
    return (json.dumps(obj,sort_keys=True,indent=2,allow_nan=False)+"\n").encode("utf-8")

def _write_bytes_in_dir(dir_fd, name, payload, mode=0o666):
    if not isinstance(name,str) or not name or "/" in name or "\\" in name or name in (".",".."):
        raise ValueError(f"invalid output filename: {name!r}")
    # Fail fast if target already exists or is a symlink (including dangling).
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
        raise FileExistsError(f"unable to allocate unique temp file for {name}")
    try:
        with os.fdopen(fd,"wb") as f:
            fd=None
            f.write(payload)
            f.flush()
        # Atomic exclusive publish anchored to dir_fd; fails with FileExistsError
        # if target was created concurrently or is a dangling symlink.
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

def _write_bytes(path,payload,mode=0o666):
    if isinstance(path,str) and not path:
        raise ValueError("output path must not be empty")
    p=Path(path)
    if not p.name or p.name in (".",".."):
        raise ValueError(f"invalid output path: {p}")
    p.parent.mkdir(parents=True,exist_ok=True)
    dir_fd=os.open(p.parent,os.O_RDONLY|getattr(os,"O_DIRECTORY",0))
    try:
        _write_bytes_in_dir(dir_fd,p.name,payload,mode=mode)
    finally:
        os.close(dir_fd)

def write(path,obj):
    _write_bytes(path,_serialize_json(obj))

def check_outputs(paths):
    seen=set()
    for path in paths:
        if isinstance(path,str) and not path:
            raise ValueError("output path must not be empty")
        p=Path(path)
        if not p.name or p.name in (".",".."):
            raise ValueError(f"invalid output path: {p}")
        if p.exists() or p.is_symlink():
            raise FileExistsError(f"output already exists: {p}")
        resolved=p.resolve()
        if resolved in seen:
            raise ValueError(f"duplicate output path: {p}")
        seen.add(resolved)

def write_all(items):
    check_outputs([path for path,_ in items])
    serialized=[(path,_serialize_json(obj)) for path,obj in items]
    written=[]
    try:
        for path,payload in serialized:
            _write_bytes(path,payload)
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
            "agent":{"name":"fpl-bench-fixture","version":"0.1.6"},
            "extra":{"synthetic":True,"visible_sha256":digest(visible),"candidate_sha256":digest(chosen),"capture_kind":"decision-candidate-only","partial_capture":True},
            "steps":[{"step_id":1,"source":"user","message":"Compare legal actions from predeadline synthetic evidence."},
                     {"step_id":2,"source":"agent","message":json.dumps(chosen,sort_keys=True,allow_nan=False)}]}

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
    q=sub.add_parser('run-policy');q.add_argument('manifest');q.add_argument('name');q.add_argument('policy_out');q.add_argument('report_out');q.add_argument('--timeout',type=float,default=10);q.add_argument('--trusted-local',action='store_true');q.add_argument('--container-image',default=None);q.add_argument('--container-runtime',default=None);q.add_argument('--memory-mb',type=int,default=512);q.add_argument('--cpus',type=float,default=1.0);q.add_argument('--pids-limit',type=int,default=64);q.add_argument('command',nargs=argparse.REMAINDER)
    q=sub.add_parser('asof-select');q.add_argument('manifest');q.add_argument('receipt');q.add_argument('--synthetic-visible-out')
    a=p.parse_args()
    if a.cmd=="offer": result=offer(a.visible,a.actions)
    elif a.cmd=="verify": result=evaluate(a.visible,a.candidates,a.oracle)
    elif a.cmd=='asof-select':
        from .asof import select
        materialize=a.synthetic_visible_out is not None
        if materialize and not a.synthetic_visible_out:
            raise ValueError("synthetic visible output path must not be empty")
        outputs=[a.receipt]+([a.synthetic_visible_out] if materialize else [])
        check_outputs(outputs)
        receipt,visible=select(a.manifest,materialize=materialize)
        items=([(a.synthetic_visible_out,visible)] if visible is not None else [])+[(a.receipt,receipt)]
        write_all(items);return
    elif a.cmd=='run-policy':
        if a.trusted_local and a.container_image is not None:
            raise ValueError("--trusted-local and --container-image are mutually exclusive")
        if not a.trusted_local and a.container_image is None:
            raise ValueError("specify either --trusted-local or --container-image")
        if a.trusted_local and a.container_runtime is not None:
            raise ValueError("--container-runtime requires --container-image")
        check_outputs([a.policy_out,a.report_out])
        command=a.command[1:] if a.command and a.command[0]=='--' else a.command
        if a.container_image is not None:
            from .container_runner import run_policy_container
            policy,report=run_policy_container(
                a.manifest,
                a.name,
                a.container_image,
                command,
                a.timeout,
                runtime=a.container_runtime or "docker",
                memory_mb=a.memory_mb,
                cpus=a.cpus,
                pids_limit=a.pids_limit,
            )
        else:
            from .runner import run_policy
            policy,report=run_policy(a.manifest,a.name,command,a.timeout,trusted_local=True)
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
        if not a.out:
            raise ValueError("output directory must not be empty")
        out_dir=Path(a.out)
        if not out_dir.name or out_dir.name in (".",".."):
            raise ValueError(f"invalid output directory: {out_dir}")
        if out_dir.exists() or out_dir.is_symlink():
            raise FileExistsError(f"output directory already exists: {out_dir}")
        serialized=[(trace['trajectory_id']+'.json',_serialize_json(trace)) for trace in traces(a.manifest,a.submission)]
        out_dir.parent.mkdir(parents=True,exist_ok=True)
        out_dir.mkdir(exist_ok=False)
        dir_fd=None
        try:
            dir_fd=os.open(out_dir,os.O_RDONLY|getattr(os,"O_DIRECTORY",0)|getattr(os,"O_NOFOLLOW",0))
            for fname,payload in serialized:
                _write_bytes_in_dir(dir_fd,fname,payload)
        except BaseException:
            if not out_dir.is_symlink():
                shutil.rmtree(out_dir,ignore_errors=True)
            raise
        finally:
            if dir_fd is not None:
                try:os.close(dir_fd)
                except OSError:pass
        return
    elif a.cmd=='suite-score':
        from .suite import score
        result=score(a.manifest,a.submission,a.oracle_manifest)
    else:
        result=build_trace(a.visible,a.candidates)
    write(a.out,result)
