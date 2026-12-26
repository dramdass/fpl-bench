"""Bounded trusted POSIX subprocess boundary; NOT an OS security sandbox."""
import errno
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time
from .replay import digest, load_json_bytes, require, MAX_JSON_BYTES
from .suite import visible_bundle


def _wait_process(process, timeout):
    """Wait up to timeout and clean up the process group BEFORE reaping process.pid."""
    timed_out = False
    waitid = getattr(os, "waitid", None)
    can_nowait = (
        waitid is not None
        and hasattr(os, "P_PID")
        and hasattr(os, "WEXITED")
        and hasattr(os, "WNOWAIT")
        and hasattr(os, "WNOHANG")
    )
    if can_nowait:
        deadline = time.monotonic() + timeout
        delay = 0.0005
        reaped = False
        fallback = False
        try:
            while True:
                try:
                    ready = waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None
                except OSError as e:
                    if e.errno in (errno.ENOSYS, getattr(errno, "ENOTSUP", -1)):
                        fallback = True
                        break
                    raise
                if ready:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                delay = min(delay * 2, remaining, 0.05)
                time.sleep(delay)
            if fallback:
                remaining = max(0.0, deadline - time.monotonic())
                try:
                    process.wait(timeout=remaining)
                    reaped = True
                except subprocess.TimeoutExpired:
                    timed_out = True
        finally:
            if not reaped:
                # Leader PID has not been reaped yet, so it cannot be reused by the OS.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                process.wait()
        return timed_out

    # Fallback when waitid(WNOWAIT) is unavailable: never killpg after reaping.
    reaped = False
    try:
        process.wait(timeout=timeout)
        reaped = True
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        if not reaped:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()
    return timed_out


def run_policy(manifest, name, command, timeout, *, trusted_local=False):
    require(trusted_local,"trusted-local acknowledgement required; use an external isolated worker for untrusted policies")
    require(isinstance(name,str) and 0<len(name)<=100,"invalid policy name")
    require(
        isinstance(command,(list,tuple))
        and bool(command)
        and all(isinstance(arg,str) for arg in command)
        and bool(command[0])
        and Path(command[0]).is_absolute(),
        "candidate executable must be an absolute command sequence",
    )
    require(type(timeout) in (int,float) and 0<timeout<=120,"timeout must be between 0 and 120 seconds")
    bundle=visible_bundle(manifest)
    payload=json.dumps(bundle,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    require(len(payload)<=MAX_JSON_BYTES,"candidate input exceeds byte limit")
    empty={"schema":"fpl-policies/v1","policies":{name:{}}}
    result=empty
    status="failed";start=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="fpl-policy-") as directory:
        root=Path(directory)
        work=root/"work";work.mkdir(mode=0o700)
        work_dir=str(work)
        out=root/"stdout";err=root/"stderr";inp=root/"input"
        inp.write_bytes(payload)
        def limits():
            _,cur_hard=resource.getrlimit(resource.RLIMIT_FSIZE)
            target=MAX_JSON_BYTES+1
            limit=target if cur_hard==resource.RLIM_INFINITY else min(target,cur_hard)
            resource.setrlimit(resource.RLIMIT_FSIZE,(limit,limit))
        # No inherited auth/API variables or oracle path. This does not
        # prevent filesystem/network access by hostile code.
        env={"PATH":"/usr/bin:/bin","HOME":work_dir,"TMPDIR":work_dir,"LANG":"C.UTF-8","PYTHONNOUSERSITE":"1"}
        try:
            with inp.open("rb") as i,out.open("w+b") as o,err.open("wb") as e:
                process=subprocess.Popen(command,cwd=work_dir,env=env,stdin=i,stdout=o,stderr=e,start_new_session=True,preexec_fn=limits)
                timed_out=_wait_process(process,timeout)
                if timed_out:status="timeout"
                elif (os.fstat(o.fileno()).st_size>MAX_JSON_BYTES
                      or os.fstat(e.fileno()).st_size>MAX_JSON_BYTES
                      or process.returncode==-signal.SIGXFSZ):
                    status="output_limit"
                elif process.returncode!=0:status="nonzero_exit"
                else:
                    try:
                        o.seek(0)
                        candidate=load_json_bytes(o.read(MAX_JSON_BYTES+1))
                        require(isinstance(candidate,dict) and set(candidate)=={"schema","policies"} and candidate["schema"]=="fpl-policies/v1" and isinstance(candidate["policies"],dict) and set(candidate["policies"])=={name},"expected exactly one named policy")
                        actions=candidate["policies"][name]
                        require(isinstance(actions,dict) and set(actions)<=set(bundle["observations"]),"unknown observation")
                        result=candidate;status="completed"
                    except ValueError:status="invalid_output"
        except (OSError,subprocess.SubprocessError):status="launch_failed"
    report={"schema":"fpl-policy-run/v1","policy":name,"status":status,"input_sha256":digest(bundle),"policy_sha256":digest(result),
            "eligible_observations":len(bundle["observations"]),"submitted_actions":len(result["policies"][name]),
            "missing_actions":len(bundle["observations"])-len(result["policies"][name]),"max_output_bytes":MAX_JSON_BYTES,
            "timeout_seconds":timeout,"elapsed_ms":round((time.monotonic()-start)*1000),
            "boundary":"trusted-local-subprocess-not-sandbox"}
    return result,report
