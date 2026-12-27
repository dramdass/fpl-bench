"""Bounded trusted POSIX subprocess boundary; NOT an OS security sandbox.

Process-group cleanup via ``start_new_session=True`` + ``os.killpg(pid, SIGKILL)``
reaps descendants that stay in the child's process group, but a same-UID child
can call ``os.setsid()`` to escape into a new session/process group. Run
untrusted or hostile policies inside an OS container / PID namespace / cgroup
(``cgroup.kill``) boundary outside this runner.
"""
import errno
import json
import math
import os
from pathlib import Path
import resource
import select
import signal
import subprocess
import tempfile
import time
from .replay import (
    MAX_ACTION_BYTES,
    MAX_ACTION_DEPTH,
    MAX_ACTION_NODES,
    MAX_JSON_BYTES,
    check_json_complexity,
    digest,
    load_json_bytes,
    require,
)
from .suite import visible_bundle

MAX_POLICY_JSON_BYTES = MAX_JSON_BYTES // 8
MAX_POLICY_NODES = 16_384
MAX_CPU_MARGIN_SECONDS = 5
MAX_NOFILE = 256
MAX_NPROC = 1024
MAX_DATA_BYTES = 512 * 1024 * 1024


class _OutputLimitError(Exception):
    pass


def _wait_nonreaping_secondary(process, remaining):
    """Fallback non-reaping wait using pidfd_open (Linux) or kqueue (BSD/macOS).

    Returns (handled, timed_out). If handled is True, process.pid has NOT been
    reaped yet, so the caller can safely os.killpg(process.pid, SIGKILL) first.
    """
    pidfd_open = getattr(os, "pidfd_open", None)
    if pidfd_open is not None and hasattr(select, "poll"):
        pidfd = None
        try:
            pidfd = pidfd_open(process.pid, 0)
            poller = select.poll()
            poller.register(pidfd, select.POLLIN)
            events = poller.poll(max(0.0, remaining) * 1000.0)
            return True, not bool(events)
        except ProcessLookupError:
            return True, False
        except OSError as e:
            if e.errno not in (errno.ENOSYS, errno.EINVAL, getattr(errno, "ENOTSUP", -1), errno.EPERM):
                raise
        finally:
            if pidfd is not None:
                try:
                    os.close(pidfd)
                except OSError:
                    pass

    kqueue_cls = getattr(select, "kqueue", None)
    kevent_cls = getattr(select, "kevent", None)
    if (
        kqueue_cls is not None
        and kevent_cls is not None
        and hasattr(select, "KQ_FILTER_PROC")
        and hasattr(select, "KQ_NOTE_EXIT")
    ):
        kq = None
        try:
            kq = kqueue_cls()
            ev = kevent_cls(
                process.pid,
                filter=select.KQ_FILTER_PROC,
                flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                fflags=select.KQ_NOTE_EXIT,
            )
            events = kq.control([ev], 1, max(0.0, remaining))
            return True, not bool(events)
        except ProcessLookupError:
            return True, False
        except OSError as e:
            if e.errno not in (errno.ENOSYS, errno.EINVAL, getattr(errno, "ENOTSUP", -1), errno.EPERM):
                raise
        finally:
            if kq is not None:
                try:
                    kq.close()
                except OSError:
                    pass

    proc_stat = Path(f"/proc/{process.pid}/stat")
    if proc_stat.exists():
        deadline = time.monotonic() + max(0.0, remaining)
        delay = 0.0005
        while True:
            try:
                raw = proc_stat.read_bytes()
            except FileNotFoundError:
                return True, False
            except OSError:
                break
            rparen = raw.rfind(b")")
            if rparen != -1:
                fields = raw[rparen + 1 :].split()
                if fields and fields[0] in (b"Z", b"X", b"x"):
                    return True, False
            left = deadline - time.monotonic()
            if left <= 0:
                return True, True
            delay = min(delay * 2, left, 0.05)
            time.sleep(delay)

    return False, False


def _wait_process(process, timeout):
    """Wait up to timeout and clean up the process group BEFORE reaping process.pid."""
    timed_out = False
    deadline = time.monotonic() + timeout
    waitid = getattr(os, "waitid", None)
    can_nowait = (
        waitid is not None
        and hasattr(os, "P_PID")
        and hasattr(os, "WEXITED")
        and hasattr(os, "WNOWAIT")
        and hasattr(os, "WNOHANG")
    )
    reaped = False
    fallback = not can_nowait
    try:
        if can_nowait:
            delay = 0.0005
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
            handled, secondary_timed_out = _wait_nonreaping_secondary(process, remaining)
            if handled:
                timed_out = secondary_timed_out
            else:
                # Final fallback when no non-reaping wait primitive is available:
                # never call killpg after process.wait() has reaped process.pid.
                try:
                    process.wait(timeout=remaining)
                    reaped = True
                except subprocess.TimeoutExpired:
                    timed_out = True
    finally:
        if not reaped:
            # Leader PID has not been reaped yet, so it cannot be reused by the OS.
            # Same-UID children that called setsid() escape this PGID; enforce an
            # external container/cgroup/PID-namespace boundary for untrusted code.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()
    return timed_out


def _validate_policy_output_budget(candidate, actions):
    total_nodes = 0
    for action in actions.values():
        nodes = check_json_complexity(
            action,
            max_depth=MAX_ACTION_DEPTH,
            max_nodes=MAX_ACTION_NODES,
            max_bytes=MAX_ACTION_BYTES,
        )
        if nodes is None:
            raise _OutputLimitError("candidate action exceeds complexity or byte limit")
        total_nodes += nodes
        if total_nodes > MAX_POLICY_NODES:
            raise _OutputLimitError("candidate output exceeds total AST node limit")
    encoded = (json.dumps(candidate, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_POLICY_JSON_BYTES:
        raise _OutputLimitError("re-serialized candidate output exceeds byte limit")


def run_policy(manifest, name, command, timeout, *, trusted_local=False):
    require(trusted_local,"trusted-local acknowledgement required; use an external isolated worker for untrusted policies")
    require(isinstance(name,str) and 0<len(name)<=100,"invalid policy name")
    require(
        isinstance(command,(list,tuple))
        and bool(command)
        and all(isinstance(arg,str) and "\x00" not in arg for arg in command)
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
    with tempfile.TemporaryDirectory(prefix="fpl-policy-") as work_dir:
        os.chmod(work_dir,0o700)
        cpu_target=max(2,math.ceil(timeout)+MAX_CPU_MARGIN_SECONDS)
        def limits():
            def clamp_limit(res_name,target,*,required=False):
                res=getattr(resource,res_name,None)
                if res is None:
                    return
                _,cur_hard=resource.getrlimit(res)
                limit=target if cur_hard==resource.RLIM_INFINITY else min(target,cur_hard)
                try:
                    resource.setrlimit(res,(limit,limit))
                except (ValueError,OSError):
                    if required:
                        raise
            clamp_limit("RLIMIT_FSIZE",MAX_JSON_BYTES+1,required=True)
            clamp_limit("RLIMIT_CPU",cpu_target)
            clamp_limit("RLIMIT_NOFILE",MAX_NOFILE)
            clamp_limit("RLIMIT_NPROC",MAX_NPROC)
            # Avoid RLIMIT_AS (breaks dyld/Python virtual mappings on macOS);
            # apply RLIMIT_DATA where the OS kernel permits lowering it.
            clamp_limit("RLIMIT_DATA",MAX_DATA_BYTES)
        # No inherited auth/API variables or oracle path. This does not
        # prevent filesystem/network access or same-UID setsid() by hostile code.
        env={"PATH":"/usr/bin:/bin","HOME":work_dir,"TMPDIR":work_dir,"LANG":"C.UTF-8","PYTHONNOUSERSITE":"1"}
        try:
            # Use unlinked TemporaryFile descriptors so stdin/stdout/stderr have
            # no directory entries visible from work_dir or work_dir/..
            with tempfile.TemporaryFile() as i,tempfile.TemporaryFile() as o,tempfile.TemporaryFile() as e:
                i.write(payload)
                i.flush()
                i.seek(0)
                process=subprocess.Popen(command,cwd=work_dir,env=env,stdin=i,stdout=o,stderr=e,start_new_session=True,preexec_fn=limits)
                timed_out=_wait_process(process,timeout)
                sigxcpu=getattr(signal,"SIGXCPU",None)
                if timed_out or (sigxcpu is not None and process.returncode==-sigxcpu):status="timeout"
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
                        _validate_policy_output_budget(candidate,actions)
                        result=candidate;status="completed"
                    except _OutputLimitError:status="output_limit"
                    except ValueError:status="invalid_output"
        except (OSError,subprocess.SubprocessError):status="launch_failed"
    report={"schema":"fpl-policy-run/v1","policy":name,"status":status,"input_sha256":digest(bundle),"policy_sha256":digest(result),
            "eligible_observations":len(bundle["observations"]),"submitted_actions":len(result["policies"][name]),
            "missing_actions":len(bundle["observations"])-len(result["policies"][name]),"max_output_bytes":MAX_JSON_BYTES,
            "timeout_seconds":timeout,"elapsed_ms":round((time.monotonic()-start)*1000),
            "boundary":"trusted-local-subprocess-not-sandbox"}
    return result,report
