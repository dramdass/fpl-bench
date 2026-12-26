"""Bounded trusted POSIX subprocess boundary; NOT an OS security sandbox."""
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

def run_policy(manifest, name, command, timeout, *, trusted_local=False):
    require(trusted_local,"trusted-local acknowledgement required; use an external isolated worker for untrusted policies")
    require(isinstance(name,str) and 0<len(name)<=100,"invalid policy name")
    require(command and Path(command[0]).is_absolute(),"candidate executable must be absolute")
    require(type(timeout) in (int,float) and 0<timeout<=120,"timeout must be between 0 and 120 seconds")
    bundle=visible_bundle(manifest)
    payload=json.dumps(bundle,sort_keys=True,separators=(",",":")).encode()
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
                timed_out=False
                try:
                    process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    timed_out=True
                finally:
                    # Stop remaining children in the original process group.
                    try:os.killpg(process.pid,signal.SIGKILL)
                    except (ProcessLookupError,PermissionError):pass
                    process.wait()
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
