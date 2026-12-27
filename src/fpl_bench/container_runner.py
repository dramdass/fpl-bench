"""Hardened OCI container runner for isolated policy execution.

Runs untrusted or third-party policy executables inside a disposable rootless
OCI container (Docker or Podman) with:
- disabled networking (``--network=none``)
- read-only root filesystem (``--read-only``) with bounded ``noexec`` ``/tmp``
- all Linux capabilities dropped (``--cap-drop=ALL``)
- ``no-new-privileges:true``, ``--ipc=none``, ``--init``, non-root ``65532:65532``
- strict PID, memory (no swap), and CPU cgroup caps
- explicit minimal container environment (zero host env forwarded)
- bounded host-side stdout/stderr streaming and forced ``rm -f`` PID-namespace
  teardown on timeout, output overflow, or abnormal exit.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import shutil
import subprocess
import threading
import time

from .replay import (
    MAX_JSON_BYTES,
    digest,
    load_json_bytes,
    require,
)
from .runner import _OutputLimitError, _validate_policy_output_budget
from .suite import visible_bundle

ALLOWED_RUNTIMES = ("docker", "podman")
CONTAINER_USER = "65532:65532"
DEFAULT_MEMORY_MB = 512
DEFAULT_CPUS = 1.0
DEFAULT_PIDS_LIMIT = 64

_MAX_IMAGE_LEN = 512
_IMAGE_REF_RE = re.compile(
    r"\A(?:"
    r"(?:localhost|[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?)+)(?::[0-9]{1,5})?/"
    r"|[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?:[0-9]{1,5}/"
    r")?"
    r"[a-z0-9]+(?:(?:[._]|__|[-]+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|[-]+)[a-z0-9]+)*)*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?"
    r"(?:@sha256:[0-9a-f]{64})?\Z"
)
_RM_TIMEOUT_SECONDS = 15
_THREAD_JOIN_TIMEOUT_SECONDS = 2.0
_FINALLY_JOIN_TIMEOUT_SECONDS = 1.0


def validate_image_ref(image: str) -> str:
    """Validate an OCI image reference strictly; encourage @sha256:... digest pins."""
    require(
        isinstance(image, str)
        and 0 < len(image) <= _MAX_IMAGE_LEN
        and not image.startswith("-")
        and ".." not in image
        and all(0x21 <= ord(ch) <= 0x7E for ch in image)
        and bool(_IMAGE_REF_RE.match(image)),
        "invalid OCI container image reference",
    )
    return image


def resolve_runtime(runtime: str) -> str:
    """Validate runtime against the allowlist and resolve its absolute executable path."""
    require(
        isinstance(runtime, str) and runtime in ALLOWED_RUNTIMES,
        f"unsupported container runtime; expected one of {ALLOWED_RUNTIMES}",
    )
    resolved = shutil.which(runtime)
    if resolved is None:
        raise FileNotFoundError(f"container runtime {runtime!r} not found on PATH")
    return resolved


def build_container_argv(
    runtime_bin: str,
    container_name: str,
    image: str,
    command: list[str] | tuple[str, ...],
    *,
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
) -> list[str]:
    """Construct the hardened container runtime invocation."""
    return [
        runtime_bin,
        "run",
        "--rm",
        "--pull=never",
        "--init",
        "--name",
        container_name,
        "--interactive",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        f"--user={CONTAINER_USER}",
        "--ipc=none",
        f"--pids-limit={pids_limit}",
        f"--memory={memory_mb}m",
        f"--memory-swap={memory_mb}m",
        f"--cpus={cpus}",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m",
        "--workdir=/tmp",
        "-e",
        "HOME=/tmp",
        "-e",
        "TMPDIR=/tmp",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "PYTHONNOUSERSITE=1",
        image,
        *command,
    ]


def _kill_and_reap(process: subprocess.Popen) -> None:
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _force_remove_container(runtime_bin: str, container_name: str) -> None:
    try:
        subprocess.run(
            [runtime_bin, "rm", "-f", container_name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_RM_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _stream_stdin(pipe, payload: bytes) -> None:
    try:
        view = memoryview(payload)
        while view:
            written = pipe.write(view[:65536])
            if written is None or written <= 0:
                break
            view = view[written:]
        pipe.flush()
    except OSError:
        pass
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def _read_bounded(pipe, buf: bytearray, limit: int, exceeded: threading.Event) -> None:
    try:
        while True:
            chunk = pipe.read(65536)
            if not chunk:
                break
            if len(buf) + len(chunk) > limit:
                exceeded.set()
                break
            buf.extend(chunk)
    except OSError:
        pass
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def run_policy_container(
    manifest,
    name,
    image,
    command,
    timeout,
    *,
    runtime: str = "docker",
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
):
    """Run a candidate policy inside a hardened, network-disabled OCI container."""
    require(isinstance(name, str) and 0 < len(name) <= 100, "invalid policy name")
    require(
        isinstance(runtime, str) and runtime in ALLOWED_RUNTIMES,
        f"unsupported container runtime; expected one of {ALLOWED_RUNTIMES}",
    )
    image = validate_image_ref(image)
    require(
        isinstance(command, (list, tuple))
        and bool(command)
        and all(isinstance(arg, str) and "\x00" not in arg for arg in command)
        and bool(command[0]),
        "candidate command must be a non-empty sequence of strings",
    )
    require(
        type(timeout) in (int, float) and math.isfinite(timeout) and 0 < timeout <= 120,
        "timeout must be a finite number between 0 and 120 seconds",
    )
    require(
        type(memory_mb) is int and 16 <= memory_mb <= 16384,
        "memory_mb must be an integer between 16 and 16384",
    )
    require(
        type(cpus) in (int, float) and math.isfinite(cpus) and 0 < cpus <= 16.0,
        "cpus must be a finite number between 0 and 16",
    )
    require(
        type(pids_limit) is int and 1 <= pids_limit <= 1024,
        "pids_limit must be an integer between 1 and 1024",
    )

    bundle = visible_bundle(manifest)
    payload = json.dumps(bundle, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    require(len(payload) <= MAX_JSON_BYTES, "candidate input exceeds byte limit")

    empty = {"schema": "fpl-policies/v1", "policies": {name: {}}}
    result = empty
    status = "failed"
    start = time.monotonic()

    container_name = f"fpl-policy-{secrets.token_hex(8)}"
    runtime_bin: str | None = None
    process: subprocess.Popen | None = None
    timed_out = False
    output_exceeded = threading.Event()
    reader_stalled = False
    stdout_buf = bytearray()
    stderr_buf = bytearray()
    threads: list[threading.Thread] = []

    try:
        runtime_bin = resolve_runtime(runtime)
        argv = build_container_argv(
            runtime_bin,
            container_name,
            image,
            command,
            memory_mb=memory_mb,
            cpus=cpus,
            pids_limit=pids_limit,
        )
        process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        t_in = threading.Thread(target=_stream_stdin, args=(process.stdin, payload), daemon=True)
        t_out = threading.Thread(
            target=_read_bounded, args=(process.stdout, stdout_buf, MAX_JSON_BYTES, output_exceeded), daemon=True
        )
        t_err = threading.Thread(
            target=_read_bounded, args=(process.stderr, stderr_buf, MAX_JSON_BYTES, output_exceeded), daemon=True
        )
        threads = [t_in, t_out, t_err]
        for t in threads:
            t.start()

        deadline = time.monotonic() + timeout
        while process.poll() is None:
            if output_exceeded.is_set():
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            time.sleep(min(0.01, remaining))

        if timed_out or output_exceeded.is_set() or process.poll() is None:
            _kill_and_reap(process)
            _force_remove_container(runtime_bin, container_name)

        for t in threads:
            t.join(timeout=_THREAD_JOIN_TIMEOUT_SECONDS)

        reader_stalled = t_out.is_alive() or t_err.is_alive()
        if reader_stalled:
            _kill_and_reap(process)
            _force_remove_container(runtime_bin, container_name)

        if timed_out:
            status = "timeout"
        elif output_exceeded.is_set():
            status = "output_limit"
        elif reader_stalled:
            status = "timeout"
        elif len(stdout_buf) > MAX_JSON_BYTES or len(stderr_buf) > MAX_JSON_BYTES:
            status = "output_limit"
        elif process.returncode != 0:
            status = "nonzero_exit"
        else:
            try:
                candidate = load_json_bytes(bytes(stdout_buf))
                require(
                    isinstance(candidate, dict)
                    and set(candidate) == {"schema", "policies"}
                    and candidate["schema"] == "fpl-policies/v1"
                    and isinstance(candidate["policies"], dict)
                    and set(candidate["policies"]) == {name},
                    "expected exactly one named policy",
                )
                actions = candidate["policies"][name]
                require(
                    isinstance(actions, dict) and set(actions) <= set(bundle["observations"]),
                    "unknown observation",
                )
                _validate_policy_output_budget(candidate, actions)
                result = candidate
                status = "completed"
            except _OutputLimitError:
                status = "output_limit"
            except ValueError:
                status = "invalid_output"
    except (OSError, subprocess.SubprocessError):
        status = "launch_failed"
    finally:
        still_running = process is not None and process.poll() is None
        if still_running and process is not None:
            _kill_and_reap(process)
        if runtime_bin is not None and (
            timed_out
            or output_exceeded.is_set()
            or reader_stalled
            or still_running
            or (process is not None and process.returncode != 0)
        ):
            _force_remove_container(runtime_bin, container_name)
        for t in threads:
            if t.is_alive():
                t.join(timeout=_FINALLY_JOIN_TIMEOUT_SECONDS)

    report = {
        "schema": "fpl-policy-run/v1",
        "policy": name,
        "status": status,
        "input_sha256": digest(bundle),
        "policy_sha256": digest(result),
        "eligible_observations": len(bundle["observations"]),
        "submitted_actions": len(result["policies"][name]),
        "missing_actions": len(bundle["observations"]) - len(result["policies"][name]),
        "max_output_bytes": MAX_JSON_BYTES,
        "timeout_seconds": timeout,
        "elapsed_ms": round((time.monotonic() - start) * 1000),
        "boundary": "hardened-oci-container",
        "isolation": {
            "mode": "container",
            "runtime": runtime,
            "image": image,
            "digest_pinned": "@sha256:" in image,
            "network": "none",
            "read_only": True,
            "user": CONTAINER_USER,
            "cap_drop": ["ALL"],
            "no_new_privileges": True,
            "ipc": "none",
            "pids_limit": pids_limit,
            "memory_mb": memory_mb,
            "cpus": float(cpus),
        },
    }
    return result, report
