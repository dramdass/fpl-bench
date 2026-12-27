"""Unit and live-guarded container isolation tests for fpl_bench.container_runner."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fpl_bench import container_runner as cr
from fpl_bench.replay import MAX_JSON_BYTES
from fpl_bench.suite import score, submit, visible_bundle
from test_suite import O, V


def _fpl_policy_image_ready(image: str = "fpl-policy:local") -> bool:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False
    try:
        info = subprocess.run([docker_bin, "info"], capture_output=True, timeout=5, check=False)
        if info.returncode != 0:
            return False
        img = subprocess.run([docker_bin, "image", "inspect", image], capture_output=True, timeout=5, check=False)
        return img.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class _FakePipe(io.BytesIO):
    def __init__(self, data: bytes = b"", *, delay: float = 0.0):
        super().__init__(data)
        self._delay = delay

    def read(self, size: int = -1) -> bytes:
        if self._delay:
            time.sleep(self._delay)
            self._delay = 0.0
        return super().read(size)


class _FakeStdin:
    def __init__(self):
        self.received = bytearray()
        self.closed = False

    def write(self, chunk) -> int:
        data = bytes(chunk)
        self.received.extend(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class _FakePopen:
    def __init__(
        self,
        *,
        stdout_bytes: bytes = b"",
        stderr_bytes: bytes = b"",
        returncode: int = 0,
        hang: bool = False,
    ):
        self.stdin = _FakeStdin()
        self.stdout = _FakePipe(stdout_bytes)
        self.stderr = _FakePipe(stderr_bytes)
        self._returncode = returncode
        self._hang = hang
        self.returncode = None if hang else returncode
        self.killed = False

    def poll(self):
        if self._hang and not self.killed:
            return None
        return self.returncode

    def kill(self):
        self.killed = True
        self._hang = False
        self.returncode = -9

    def wait(self, timeout=None):
        if self._hang and not self.killed:
            raise subprocess.TimeoutExpired(cmd="docker", timeout=timeout or 0)
        return self.returncode


class ContainerRunnerUnitTests(unittest.TestCase):
    def test_exact_hardened_docker_run_argv_flags_and_zero_host_env_leak(self):
        captured: dict[str, object] = {}
        valid_out = json.dumps({"schema": "fpl-policies/v1", "policies": {"cand": {}}}).encode()

        def fake_popen(argv, **kwargs):
            captured["argv"] = list(argv)
            captured["kwargs"] = kwargs
            proc = _FakePopen(stdout_bytes=valid_out, returncode=0)
            captured["proc"] = proc
            return proc

        with (
            mock.patch.dict(os.environ, {"FPL_HOST_SECRET": "top-secret-token", "AWS_SECRET_ACCESS_KEY": "aws-secret"}),
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(cr.subprocess, "Popen", side_effect=fake_popen),
            mock.patch.object(cr.subprocess, "run") as mock_run,
        ):
            policy, report = cr.run_policy_container(
                V,
                "cand",
                "ghcr.io/dramdass/fpl-policy@sha256:" + "a" * 64,
                ["python3", "-c", "pass"],
                5,
                runtime="docker",
                memory_mb=256,
                cpus=1.5,
                pids_limit=32,
            )

        self.assertEqual(report["status"], "completed")
        self.assertEqual(policy, {"schema": "fpl-policies/v1", "policies": {"cand": {}}})
        argv = captured["argv"]
        assert isinstance(argv, list)
        self.assertEqual(argv[0], "/usr/local/bin/docker")
        self.assertEqual(argv[1], "run")
        for expected_flag in (
            "--rm",
            "--pull=never",
            "--init",
            "--interactive",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--user=65532:65532",
            "--ipc=none",
            "--pids-limit=32",
            "--memory=256m",
            "--memory-swap=256m",
            "--cpus=1.5",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m",
            "--workdir=/tmp",
        ):
            self.assertIn(expected_flag, argv)

        # Verify container name pattern and exact explicit -e pairs (no host secrets leaked)
        name_idx = argv.index("--name")
        self.assertRegex(argv[name_idx + 1], r"^fpl-policy-[0-9a-f]{16}$")
        env_pairs = [argv[i + 1] for i, tok in enumerate(argv) if tok == "-e"]
        self.assertEqual(
            env_pairs,
            [
                "HOME=/tmp",
                "TMPDIR=/tmp",
                "PYTHONDONTWRITEBYTECODE=1",
                "PYTHONNOUSERSITE=1",
            ],
        )
        self.assertNotIn("FPL_HOST_SECRET", " ".join(argv))
        self.assertNotIn("top-secret-token", " ".join(argv))
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", " ".join(argv))
        self.assertEqual(argv[-4:], ["ghcr.io/dramdass/fpl-policy@sha256:" + "a" * 64, "python3", "-c", "pass"])

        # Stdin received exact visible bundle JSON (without any oracle fields)
        proc = captured["proc"]
        assert isinstance(proc, _FakePopen)
        sent = json.loads(proc.stdin.received.decode("utf-8"))
        self.assertEqual(sent, visible_bundle(V))
        self.assertNotIn("outcome", json.dumps(sent))

        # Isolation metadata recorded in receipt
        self.assertEqual(report["schema"], "fpl-policy-run/v1")
        self.assertEqual(report["boundary"], "hardened-oci-container")
        self.assertEqual(report["isolation"]["mode"], "container")
        self.assertEqual(report["isolation"]["runtime"], "docker")
        self.assertTrue(report["isolation"]["digest_pinned"])
        self.assertEqual(report["isolation"]["network"], "none")
        self.assertTrue(report["isolation"]["read_only"])
        self.assertEqual(report["isolation"]["user"], "65532:65532")
        self.assertEqual(report["isolation"]["pids_limit"], 32)
        self.assertEqual(report["isolation"]["memory_mb"], 256)
        self.assertEqual(report["isolation"]["cpus"], 1.5)
        mock_run.assert_not_called()

    def test_runtime_image_command_and_limit_validation(self):
        # Runtime allowlist
        for bad_runtime in ("bash", "/bin/sh", "runc", "nerdctl", "", None, 123):
            with self.subTest(runtime=bad_runtime), self.assertRaises(ValueError):
                cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2, runtime=bad_runtime)

        # Podman allowed in allowlist
        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/bin/podman"),
            mock.patch.object(
                cr.subprocess,
                "Popen",
                return_value=_FakePopen(
                    stdout_bytes=json.dumps({"schema": "fpl-policies/v1", "policies": {"cand": {}}}).encode()
                ),
            ),
        ):
            _, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2, runtime="podman")
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["isolation"]["runtime"], "podman")
        self.assertFalse(report["isolation"]["digest_pinned"])

        # Missing runtime binary -> launch_failed
        with mock.patch.object(cr.shutil, "which", return_value=None):
            _, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2, runtime="docker")
        self.assertEqual(report["status"], "launch_failed")

        # Strict OCI image ref validation
        for good_image in (
            "fpl-policy:local",
            "python:3.13-slim",
            "ghcr.io/dramdass/fpl-policy:0.1.6",
            "localhost:5000/org/sub_repo:v1.2-rc1",
            "ghcr.io/dramdass/fpl-policy@sha256:" + "0123456789abcdef" * 4,
            "ghcr.io/dramdass/fpl-policy:0.1.6@sha256:" + "0123456789abcdef" * 4,
        ):
            self.assertEqual(cr.validate_image_ref(good_image), good_image)

        for bad_image in (
            "",
            " ",
            "-v",
            "--privileged",
            "python:3.13;id",
            "python:3.13 | cat",
            "python:3.13\n",
            "python:3.13\x00",
            "python:3.13 $(whoami)",
            "a..b/img:tag",
            "python:3.13@sha256:short",
            "python:3.13@md5:" + "a" * 32,
            "UPPERCASE/repo:tag",
            None,
            123,
        ):
            with self.subTest(image=bad_image), self.assertRaises(ValueError):
                cr.validate_image_ref(bad_image)  # type: ignore[arg-type]

        # Command validation
        for bad_cmd in ("python3", [], (), [""], ["python3", 123], ["python3", "a\x00b"], None):
            with self.subTest(cmd=bad_cmd), self.assertRaises(ValueError):
                cr.run_policy_container(V, "cand", "fpl-policy:local", bad_cmd, 2)

        # Resource/timeout validation (including bool/NaN/inf)
        for kw in (
            {"timeout": 0},
            {"timeout": -1},
            {"timeout": 121},
            {"timeout": float("nan")},
            {"timeout": float("inf")},
            {"timeout": True},
            {"memory_mb": 0},
            {"memory_mb": True},
            {"memory_mb": 512.5},
            {"cpus": 0},
            {"cpus": -0.5},
            {"cpus": float("nan")},
            {"cpus": True},
            {"pids_limit": 0},
            {"pids_limit": -1},
            {"pids_limit": True},
        ):
            timeout = kw.pop("timeout", 2)
            with self.subTest(kw=kw, timeout=timeout), self.assertRaises(ValueError):
                cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], timeout, **kw)

    def test_timeout_and_output_limit_force_docker_rm_f_cleanup(self):
        # 1. Timeout must invoke `docker rm -f <container_name>`
        rm_calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            rm_calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0)

        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(cr.subprocess, "Popen", return_value=_FakePopen(hang=True)),
            mock.patch.object(cr.subprocess, "run", side_effect=fake_run),
        ):
            policy, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["sleep", "60"], 0.05)

        self.assertEqual(report["status"], "timeout")
        self.assertEqual(policy["policies"]["cand"], {})
        self.assertGreaterEqual(len(rm_calls), 1)
        self.assertTrue(all(c[:3] == ["/usr/local/bin/docker", "rm", "-f"] for c in rm_calls))
        self.assertRegex(rm_calls[0][3], r"^fpl-policy-[0-9a-f]{16}$")

        # 2. Oversized stdout -> output_limit + forced `docker rm -f`
        rm_calls.clear()
        oversized = b"x" * (MAX_JSON_BYTES + 128)
        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(cr.subprocess, "Popen", return_value=_FakePopen(stdout_bytes=oversized, hang=True)),
            mock.patch.object(cr.subprocess, "run", side_effect=fake_run),
        ):
            policy, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2)
        self.assertEqual(report["status"], "output_limit")
        self.assertEqual(policy["policies"]["cand"], {})
        self.assertGreaterEqual(len(rm_calls), 1)
        self.assertTrue(all(c[:3] == ["/usr/local/bin/docker", "rm", "-f"] for c in rm_calls))

        # 3. Oversized stderr -> output_limit + forced `docker rm -f`
        rm_calls.clear()
        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(cr.subprocess, "Popen", return_value=_FakePopen(stderr_bytes=oversized, hang=True)),
            mock.patch.object(cr.subprocess, "run", side_effect=fake_run),
        ):
            policy, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2)
        self.assertEqual(report["status"], "output_limit")
        self.assertGreaterEqual(len(rm_calls), 1)

        # 4. Deep nested action complexity bomb -> output_limit
        obs_key = next(iter(visible_bundle(V)["observations"]))
        nested = "x"
        for _ in range(40):
            nested = [nested]
        bomb_out = json.dumps({"schema": "fpl-policies/v1", "policies": {"cand": {obs_key: nested}}}).encode()
        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(cr.subprocess, "Popen", return_value=_FakePopen(stdout_bytes=bomb_out)),
            mock.patch.object(cr.subprocess, "run", side_effect=fake_run),
        ):
            policy, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2)
        self.assertEqual(report["status"], "output_limit")
        self.assertEqual(policy["policies"]["cand"], {})

        # 5. Nonzero exit & invalid output
        for proc, expected in (
            (_FakePopen(returncode=7), "nonzero_exit"),
            (_FakePopen(stdout_bytes=b"not-json"), "invalid_output"),
            (
                _FakePopen(stdout_bytes=json.dumps({"schema": "fpl-policies/v1", "policies": {"wrong": {}}}).encode()),
                "invalid_output",
            ),
            (
                _FakePopen(
                    stdout_bytes=json.dumps({"schema": "fpl-policies/v1", "policies": {"cand": {"unknown": {}}}}).encode()
                ),
                "invalid_output",
            ),
        ):
            with (
                mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
                mock.patch.object(cr.subprocess, "Popen", return_value=proc),
                mock.patch.object(cr.subprocess, "run", side_effect=fake_run),
            ):
                policy, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2)
            self.assertEqual(report["status"], expected)
            self.assertEqual(policy["policies"]["cand"], {})

    def test_teardown_kills_and_reaps_before_rm_and_finally_always_removes(self):
        class _OrderedPopen(_FakePopen):
            def __init__(self, events: list[str], **kwargs):
                super().__init__(**kwargs)
                self._events = events

            def kill(self):
                self._events.append("kill")
                super().kill()

            def wait(self, timeout=None):
                self._events.append("wait")
                return super().wait(timeout=timeout)

        # 1. Timeout: kill + wait must precede rm -f, and finally must still run rm -f.
        events: list[str] = []

        def record_rm(cmd, **kwargs):
            events.append("rm")
            return subprocess.CompletedProcess(cmd, 0)

        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(cr.subprocess, "Popen", return_value=_OrderedPopen(events, hang=True)),
            mock.patch.object(cr.subprocess, "run", side_effect=record_rm),
        ):
            _, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["sleep", "60"], 0.05)
        self.assertEqual(report["status"], "timeout")
        self.assertEqual(events, ["kill", "wait", "rm", "rm"])

        # 2. Output overflow: kill + wait must precede rm -f, and finally must still run rm -f.
        events.clear()
        oversized = b"x" * (MAX_JSON_BYTES + 128)
        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(
                cr.subprocess,
                "Popen",
                return_value=_OrderedPopen(events, stdout_bytes=oversized, hang=True),
            ),
            mock.patch.object(cr.subprocess, "run", side_effect=record_rm),
        ):
            _, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2)
        self.assertEqual(report["status"], "output_limit")
        self.assertEqual(events, ["kill", "wait", "rm", "rm"])

        # 3. Non-zero exit: finally still force-removes the container.
        events.clear()
        with (
            mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
            mock.patch.object(cr.subprocess, "Popen", return_value=_OrderedPopen(events, returncode=3)),
            mock.patch.object(cr.subprocess, "run", side_effect=record_rm),
        ):
            _, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["false"], 2)
        self.assertEqual(report["status"], "nonzero_exit")
        self.assertEqual(events, ["rm"])

    def test_stalled_reader_thread_force_removes_and_fails_closed(self):
        class _BlockingPipe:
            def __init__(self, release: threading.Event, payload: bytes = b""):
                self._release = release
                self._payload = payload
                self._sent = False

            def read(self, size: int = -1) -> bytes:
                self._release.wait(timeout=5.0)
                if self._sent:
                    return b""
                self._sent = True
                return self._payload

            def close(self) -> None:
                pass

        # Case 1: process exits 0, but stdout reader stays alive past join -> fail closed as timeout without reading buffer.
        release1 = threading.Event()
        rm_calls: list[list[str]] = []
        valid_out = json.dumps({"schema": "fpl-policies/v1", "policies": {"cand": {}}}).encode()

        def fake_run(cmd, **kwargs):
            rm_calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0)

        proc1 = _FakePopen(returncode=0)
        proc1.stdout = _BlockingPipe(release1, payload=valid_out)  # type: ignore[assignment]
        try:
            with (
                mock.patch.object(cr, "_THREAD_JOIN_TIMEOUT_SECONDS", 0.05),
                mock.patch.object(cr, "_FINALLY_JOIN_TIMEOUT_SECONDS", 0.02),
                mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
                mock.patch.object(cr.subprocess, "Popen", return_value=proc1),
                mock.patch.object(cr.subprocess, "run", side_effect=fake_run),
                mock.patch.object(cr, "load_json_bytes", side_effect=AssertionError("must not read live buffer")),
            ):
                policy, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2)
        finally:
            release1.set()

        self.assertEqual(report["status"], "timeout")
        self.assertEqual(policy["policies"]["cand"], {})
        self.assertGreaterEqual(len(rm_calls), 1)
        self.assertTrue(all(c[:3] == ["/usr/local/bin/docker", "rm", "-f"] for c in rm_calls))

        # Case 2: stdout reader stalled while stderr exceeded limit -> fail closed as output_limit without reading buffer.
        release2 = threading.Event()
        rm_calls.clear()
        proc2 = _FakePopen(stderr_bytes=b"e" * (MAX_JSON_BYTES + 128), returncode=0)
        proc2.stdout = _BlockingPipe(release2, payload=valid_out)  # type: ignore[assignment]
        try:
            with (
                mock.patch.object(cr, "_THREAD_JOIN_TIMEOUT_SECONDS", 0.05),
                mock.patch.object(cr, "_FINALLY_JOIN_TIMEOUT_SECONDS", 0.02),
                mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
                mock.patch.object(cr.subprocess, "Popen", return_value=proc2),
                mock.patch.object(cr.subprocess, "run", side_effect=fake_run),
                mock.patch.object(cr, "load_json_bytes", side_effect=AssertionError("must not read live buffer")),
            ):
                policy, report = cr.run_policy_container(V, "cand", "fpl-policy:local", ["python3"], 2)
        finally:
            release2.set()

        self.assertEqual(report["status"], "output_limit")
        self.assertEqual(policy["policies"]["cand"], {})
        self.assertGreaterEqual(len(rm_calls), 1)

    def test_cli_run_policy_mutual_exclusion_and_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p_out = root / "policy.json"
            r_out = root / "report.json"

            # Neither --trusted-local nor --container-image -> fail closed
            proc = subprocess.run(
                [sys.executable, "-m", "fpl_bench", "run-policy", str(V), "cand", str(p_out), str(r_out), "--", "true"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("either --trusted-local or --container-image", proc.stderr)
            self.assertFalse(p_out.exists())
            self.assertFalse(r_out.exists())

            # Both --trusted-local and --container-image -> fail closed
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "fpl_bench",
                    "run-policy",
                    "--trusted-local",
                    "--container-image",
                    "fpl-policy:local",
                    str(V),
                    "cand",
                    str(p_out),
                    str(r_out),
                    "--",
                    "true",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("mutually exclusive", proc.stderr)
            self.assertFalse(p_out.exists())

            # --container-runtime with --trusted-local -> fail closed
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "fpl_bench",
                    "run-policy",
                    "--trusted-local",
                    "--container-runtime",
                    "podman",
                    str(V),
                    "cand",
                    str(p_out),
                    str(r_out),
                    "--",
                    "true",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("--container-runtime requires --container-image", proc.stderr)

            # In-process CLI dispatch to run_policy_container + end-to-end suite-submit -> suite-score
            from fpl_bench import cli

            bundle = visible_bundle(V)
            hold_actions = {}
            for key, obs in bundle["observations"].items():
                pos_by_id = {p["id"]: p["pos"] for p in obs["players"]}
                by_pos = {"GK": [], "DEF": [], "MID": [], "FWD": []}
                for entry in obs["state"]["squad"]:
                    by_pos[pos_by_id[entry["id"]]].append(entry["id"])
                starters = by_pos["GK"][:1] + by_pos["DEF"][:4] + by_pos["MID"][:4] + by_pos["FWD"][:2]
                bench = by_pos["GK"][1:] + by_pos["DEF"][4:] + by_pos["MID"][4:] + by_pos["FWD"][2:]
                hold_actions[key] = {
                    "transfers": [],
                    "starters": starters,
                    "bench": bench,
                    "captain": starters[1],
                    "vice": starters[2],
                    "chip": None,
                }
            valid_out = json.dumps({"schema": "fpl-policies/v1", "policies": {"hold_box": hold_actions}}).encode()
            argv = [
                "fpl-bench",
                "run-policy",
                "--container-image",
                "fpl-policy:local",
                "--container-runtime",
                "docker",
                "--timeout",
                "5",
                str(V),
                "hold_box",
                str(p_out),
                str(r_out),
                "--",
                "python3",
                "-c",
                "pass",
            ]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(cr.shutil, "which", return_value="/usr/local/bin/docker"),
                mock.patch.object(cr.subprocess, "Popen", return_value=_FakePopen(stdout_bytes=valid_out)),
            ):
                cli.main()

            self.assertTrue(p_out.exists())
            self.assertTrue(r_out.exists())
            run_report = json.loads(r_out.read_text())
            self.assertEqual(run_report["status"], "completed")
            self.assertEqual(run_report["submitted_actions"], 6)
            self.assertEqual(run_report["missing_actions"], 0)
            self.assertEqual(run_report["isolation"]["mode"], "container")

            sub_path = root / "submission.json"
            sub_path.write_text(json.dumps(submit(V, p_out)))
            scored = score(V, sub_path, O)["policies"]["hold_box"]
            self.assertEqual(scored["coverage"], {"scored": 11, "illegal": 0, "missing_action": 0})
            self.assertIsNotNone(scored["mean_net_scored"])

    @unittest.skipUnless(_fpl_policy_image_ready(), "Docker daemon or fpl-policy:local unavailable")
    def test_live_container_runner_isolation_and_suite_scoring(self):
        # 1. Verify UID 65532, read-only rootfs, network unreachable, zero host env leak, and valid hold actions
        code = (
            "import json, os, socket, sys\n"
            "bundle = json.load(sys.stdin)\n"
            "assert os.getuid() == 65532 and os.getgid() == 65532\n"
            "assert 'FPL_LIVE_SECRET' not in os.environ\n"
            "try:\n"
            "    open('/etc/pwn', 'w').write('x')\n"
            "    raise AssertionError('rootfs was writable')\n"
            "except OSError as exc:\n"
            "    assert exc.errno in (30, 13), exc\n"
            "try:\n"
            "    s = socket.socket(); s.settimeout(2); s.connect(('1.1.1.1', 80))\n"
            "    raise AssertionError('network was reachable')\n"
            "except OSError as exc:\n"
            "    assert exc.errno == 101, exc\n"
            "acts = {}\n"
            "for k, obs in bundle['observations'].items():\n"
            "    pos = {p['id']: p['pos'] for p in obs['players']}\n"
            "    bp = {'GK': [], 'DEF': [], 'MID': [], 'FWD': []}\n"
            "    for e in obs['state']['squad']:\n"
            "        bp[pos[e['id']]].append(e['id'])\n"
            "    st = bp['GK'][:1] + bp['DEF'][:4] + bp['MID'][:4] + bp['FWD'][:2]\n"
            "    bn = bp['GK'][1:] + bp['DEF'][4:] + bp['MID'][4:] + bp['FWD'][2:]\n"
            "    acts[k] = {'transfers': [], 'starters': st, 'bench': bn, 'captain': st[1], 'vice': st[2], 'chip': None}\n"
            "print(json.dumps({'schema': 'fpl-policies/v1', 'policies': {'live_hold': acts}}))\n"
        )
        with mock.patch.dict(os.environ, {"FPL_LIVE_SECRET": "never-in-container"}):
            policy, report = cr.run_policy_container(
                V, "live_hold", "fpl-policy:local", ["python3", "-c", code], 10
            )
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["submitted_actions"], 6)
        self.assertEqual(report["isolation"]["user"], "65532:65532")
        with tempfile.TemporaryDirectory() as td:
            p_path = Path(td) / "policy.json"
            s_path = Path(td) / "sub.json"
            p_path.write_text(json.dumps(policy))
            s_path.write_text(json.dumps(submit(V, p_path)))
            scored = score(V, s_path, O)["policies"]["live_hold"]
        self.assertEqual(scored["coverage"], {"scored": 11, "illegal": 0, "missing_action": 0})

        # 2. Verify setsid() daemon dies immediately on timeout with 0 leftover fpl-policy-* containers
        setsid_code = (
            "import subprocess, time\n"
            "subprocess.Popen(['sleep', '300'], start_new_session=True)\n"
            "time.sleep(300)\n"
        )
        policy_t, report_t = cr.run_policy_container(
            V, "setsid_hang", "fpl-policy:local", ["python3", "-c", setsid_code], 1.0
        )
        self.assertEqual(report_t["status"], "timeout")
        self.assertEqual(policy_t["policies"]["setsid_hang"], {})
        leftover = subprocess.run(
            ["docker", "ps", "-a", "--filter", "name=fpl-policy-", "-q"],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout.strip()
        self.assertEqual(leftover, "")

    def test_dockerfile_policy_pins_base_image_digest(self):
        import re

        dockerfile = Path(__file__).resolve().parents[1] / "docker" / "Dockerfile.policy"
        from_lines = [
            line.strip()
            for line in dockerfile.read_text(encoding="utf-8").splitlines()
            if line.strip().upper().startswith("FROM ")
        ]
        self.assertEqual(len(from_lines), 1)
        self.assertRegex(
            from_lines[0],
            r"^FROM python:3\.13-slim@sha256:[0-9a-f]{64}$",
        )


if __name__ == "__main__":
    unittest.main()
