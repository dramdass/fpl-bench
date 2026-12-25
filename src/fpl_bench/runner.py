"""Bounded trusted POSIX subprocess boundary; NOT an OS security sandbox."""
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time
from .replay import digest, read, require, MAX_JSON_BYTES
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
        out=root/"stdout";err=root/"stderr";inp=root/"input"
        inp.write_bytes(payload)
        def limits():
            resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_JSON_BYTES,MAX_JSON_BYTES))
        # No inherited auth/API variables or oracle path. This does not
        # prevent filesystem/network access by hostile code.
        env={"PATH":"/usr/bin:/bin","HOME":directory,"TMPDIR":directory,"LANG":"C.UTF-8","PYTHONNOUSERSITE":"1"}
        try:
            with inp.open("rb") as i,out.open("wb") as o,err.open("wb") as e:
                process=subprocess.Popen(command,cwd=directory,env=env,stdin=i,stdout=o,stderr=e,start_new_session=True,preexec_fn=limits)
                try:
                    process.wait(timeout=timeout)
                    if out.stat().st_size>=MAX_JSON_BYTES or err.stat().st_size>=MAX_JSON_BYTES:status="output_limit"
                    elif process.returncode!=0:status="nonzero_exit"
                    else:
                        try:
                            candidate=read(out)
                            require(isinstance(candidate,dict) and set(candidate)=={"schema","policies"} and candidate["schema"]=="fpl-policies/v1" and isinstance(candidate["policies"],dict) and set(candidate["policies"])=={name},"expected exactly one named policy")
                            actions=candidate["policies"][name]
                            require(isinstance(actions,dict) and set(actions)<=set(bundle["observations"]),"unknown observation")
                            result=candidate;status="completed"
                        except ValueError:status="invalid_output"
                except subprocess.TimeoutExpired:status="timeout"
                finally:
                    # Stop remaining children in the original process group.
                    try:os.killpg(process.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    process.wait()
        except OSError:status="launch_failed"
    report={"schema":"fpl-policy-run/v1","policy":name,"status":status,"input_sha256":digest(bundle),"policy_sha256":digest(result),
            "eligible_observations":len(bundle["observations"]),"submitted_actions":len(result["policies"][name]),
            "missing_actions":len(bundle["observations"])-len(result["policies"][name]),"max_output_bytes":MAX_JSON_BYTES,
            "timeout_seconds":timeout,"elapsed_ms":round((time.monotonic()-start)*1000),
            "boundary":"trusted-local-subprocess-not-sandbox"}
    return result,report
