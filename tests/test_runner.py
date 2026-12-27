import json,os,sys,unittest,tempfile
from pathlib import Path
from fpl_bench.runner import run_policy
from fpl_bench.replay import read,MAX_JSON_BYTES
from fpl_bench.suite import submit,score
from test_suite import V,P,O

@unittest.skipUnless(os.name=="posix","POSIX subprocess budgets")
class RunnerTests(unittest.TestCase):
    def run_code(self,code,timeout=2):
        return run_policy(V,"candidate",[sys.executable,"-c",code],timeout,trusted_local=True)
    def test_candidate_visible_input_only_and_clean_environment(self):
        code='''import sys,json,os
d=json.load(sys.stdin);assert len(d["observations"])==6 and "outcome" not in json.dumps(d)
assert "FPL_SECRET_TEST" not in os.environ
assert os.path.realpath(os.getcwd())==os.path.realpath(os.environ["HOME"])
print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{}}}))'''
        os.environ["FPL_SECRET_TEST"]="not-passed"
        try:p,r=self.run_code(code)
        finally:os.environ.pop("FPL_SECRET_TEST")
        self.assertEqual(r["status"],"completed")
        self.assertEqual(r["missing_actions"],6)
        self.assertEqual(p["policies"]["candidate"],{})
    def test_timeout_nonzero_invalid_output_budget(self):
        for code,expected in [
            ('import time;time.sleep(30)',"timeout"),
            ('raise SystemExit(42)',"nonzero_exit"),
            ('print("not JSON")',"invalid_output"),
            ('print("{\\"schema\\":\\"fpl-policies/v1\\",\\"policies\\":{\\"wrong\\":{}}}")',"invalid_output"),
            ('import sys;sys.stdout.write("x"*3000000)',"output_limit")
        ]:
            p,r=self.run_code(code,timeout=0.15 if expected=="timeout" else 2)
            self.assertEqual(r["status"],expected)
            self.assertEqual(r["submitted_actions"],0)
            self.assertEqual(r["missing_actions"],6)
    def test_ack_required(self):
        with self.assertRaisesRegex(ValueError,"trusted-local"):
            run_policy(V,"candidate",[sys.executable,"-c","pass"],1)
    def test_json_limits(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"file"
            for text in ("1e999","{\"x\":1,\"x\":2}","["*2000+"]"*2000,"x"*(MAX_JSON_BYTES+1)):
                p.write_text(text)
                with self.assertRaises(ValueError):read(p)
            p.unlink();p.symlink_to(V)
            with self.assertRaises(ValueError):read(p)

    def test_invalid_state_rules_and_types_fail_before_export(self):
        from fpl_bench.replay import parse_visible,digest
        from test_replay import V as visible
        from copy import deepcopy
        orig=read(visible)
        for mutate in (
            lambda x:x["state"].update(bank=True),
            lambda x:x["state"].update(chips=["TC","TC"]),
            lambda x:x["players"][0].update(pos="unknown"),
            lambda x:x["rules"]["minimum"][0].__setitem__(1,0),
            lambda x:x["state"]["squad"][0].update(id="missing"),
        ):
            x=deepcopy(orig);mutate(x)
            for e in x["evidence"]:e["sha256"]=digest(x[e["kind"]])
            with self.assertRaises(ValueError):parse_visible(x)

    def test_failed_run_flows_to_missing_case_coverage(self):
        p,r=self.run_code("import time;time.sleep(30)",timeout=0.1)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"policy.json";path.write_text(json.dumps(p))
            sub=Path(d)/"submission.json";sub.write_text(json.dumps(submit(V,path)))
            result=score(V,sub,O)["policies"]["candidate"]
        self.assertEqual(r["status"],"timeout")
        self.assertEqual(result["coverage"],{"scored":0,"illegal":0,"missing_action":11})
        self.assertIsNone(result["mean_net_scored"])

    def test_child_cwd_isolated_from_harness_io(self):
        code='''import sys,json,os
from pathlib import Path
json.load(sys.stdin)
for name in ("stdout","stderr","input"):
    assert not Path(name).exists(), f"harness file {name} exposed in cwd"
    Path(name).write_text("child-scratch")
assert os.path.realpath(os.getcwd())==os.path.realpath(os.environ["HOME"])
assert os.path.realpath(os.getcwd())==os.path.realpath(os.environ["TMPDIR"])
print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{}}}))'''
        p,r=self.run_code(code)
        self.assertEqual(r["status"],"completed")
        self.assertEqual(p["policies"]["candidate"],{})

    def test_exact_max_json_bytes_allowed_and_over_by_one_or_sigxfsz_classified(self):
        # Exact MAX_JSON_BYTES valid JSON should succeed (no off-by-one rejection).
        exact_code=f'''import sys,json
json.load(sys.stdin)
base=json.dumps({{"schema":"fpl-policies/v1","policies":{{"candidate":{{}}}}}})
sys.stdout.write(base+" "*(({MAX_JSON_BYTES})-len(base)))'''
        p,r=self.run_code(exact_code,timeout=5)
        self.assertEqual(r["status"],"completed")
        self.assertEqual(p["policies"]["candidate"],{})
        # MAX_JSON_BYTES + 1 bytes on stdout -> output_limit.
        over_code=f'''import sys,json
json.load(sys.stdin)
base=json.dumps({{"schema":"fpl-policies/v1","policies":{{"candidate":{{}}}}}})
sys.stdout.write(base+" "*(({MAX_JSON_BYTES}+1)-len(base)))'''
        _,r=self.run_code(over_code,timeout=5)
        self.assertEqual(r["status"],"output_limit")
        # MAX_JSON_BYTES + 1 bytes on stderr -> output_limit even when stdout is valid.
        err_code=f'''import sys,json
json.load(sys.stdin)
sys.stderr.write("e"*({MAX_JSON_BYTES}+1))
sys.stderr.flush()
print(json.dumps({{"schema":"fpl-policies/v1","policies":{{"candidate":{{}}}}}}))'''
        _,r=self.run_code(err_code,timeout=5)
        self.assertEqual(r["status"],"output_limit")
        # Direct SIGXFSZ termination classified as output_limit (not nonzero_exit).
        sig_code='import os,signal;signal.signal(signal.SIGXFSZ,signal.SIG_DFL);os.kill(os.getpid(),signal.SIGXFSZ)'
        _,r=self.run_code(sig_code,timeout=2)
        self.assertEqual(r["status"],"output_limit")

    def test_lower_parent_rlimit_fsize_does_not_fail_launch(self):
        import subprocess
        # Run run_policy in a subprocess with a lower RLIMIT_FSIZE hard cap (128 KiB > input size, < MAX_JSON_BYTES).
        harness=f'''import json,resource,sys
resource.setrlimit(resource.RLIMIT_FSIZE,(131072,131072))
from fpl_bench.runner import run_policy
_,r=run_policy({str(V)!r},"candidate",[sys.executable,"-c","import sys,json;json.load(sys.stdin);print(json.dumps({{\\"schema\\":\\"fpl-policies/v1\\",\\"policies\\":{{\\"candidate\\":{{}}}}}}))"],5,trusted_local=True)
print(json.dumps(r))'''
        env={**os.environ,"PYTHONPATH":str(Path(__file__).resolve().parents[1]/"src")}
        proc=subprocess.run([sys.executable,"-c",harness],capture_output=True,text=True,env=env,check=True)
        report=json.loads(proc.stdout)
        self.assertEqual(report["status"],"completed")

    def test_subprocess_error_classified_as_launch_failed(self):
        import subprocess
        from unittest.mock import patch
        _,r=run_policy(V,"candidate",["/nonexistent/fpl-policy-binary"],1,trusted_local=True)
        self.assertEqual(r["status"],"launch_failed")
        with patch("fpl_bench.runner.subprocess.Popen",side_effect=subprocess.SubprocessError("preexec failed")):
            _,r=self.run_code("pass")
        self.assertEqual(r["status"],"launch_failed")

    def test_command_validation_rejects_bare_string_and_invalid_sequences(self):
        for bad_cmd in (
            "/usr/bin/true",
            [],
            (),
            [""],
            ["python3"],
            [sys.executable, 123],
            None,
            [sys.executable + "\x00extra"],
            [sys.executable, "-c", "pass\x00evil"],
        ):
            with self.assertRaises(ValueError):
                run_policy(V,"candidate",bad_cmd,1,trusted_local=True)
        # Tuple command sequence with absolute executable is accepted.
        p,r=run_policy(V,"candidate",(sys.executable,"-c",'import sys,json;json.load(sys.stdin);print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{}}}))'),2,trusted_local=True)
        self.assertEqual(r["status"],"completed")
        self.assertEqual(p["policies"]["candidate"],{})

    def test_killpg_never_runs_after_reap_and_cleans_grandchildren(self):
        import errno,signal,subprocess,time
        from unittest.mock import patch
        from fpl_bench import runner
        # 1. On normal exit, killpg must be called BEFORE Popen.wait() reaps pid.
        events=[]
        real_killpg=os.killpg
        real_wait=subprocess.Popen.wait
        def spy_killpg(pgid,sig):
            events.append("killpg")
            return real_killpg(pgid,sig)
        def spy_wait(self_proc,*a,**kw):
            events.append("wait")
            return real_wait(self_proc,*a,**kw)
        with patch.object(runner.os,"killpg",side_effect=spy_killpg), patch.object(subprocess.Popen,"wait",spy_wait):
            _,r=self.run_code('import sys,json;json.load(sys.stdin);print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{}}}))')
        self.assertEqual(r["status"],"completed")
        self.assertEqual(events,["killpg","wait"])
        # 2. On timeout, killpg also runs BEFORE wait().
        events.clear()
        with patch.object(runner.os,"killpg",side_effect=spy_killpg), patch.object(subprocess.Popen,"wait",spy_wait):
            _,r=self.run_code("import time;time.sleep(30)",timeout=0.1)
        self.assertEqual(r["status"],"timeout")
        self.assertEqual(events,["killpg","wait"])
        # 3. Lingering grandchild in process group is terminated on normal exit.
        with tempfile.TemporaryDirectory() as d:
            pid_file=Path(d)/"gpid"
            code=f'''import sys,json,subprocess
from pathlib import Path
json.load(sys.stdin)
g=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"])
Path({str(pid_file)!r}).write_text(str(g.pid))
print(json.dumps({{"schema":"fpl-policies/v1","policies":{{"candidate":{{}}}}}}))'''
            _,r=self.run_code(code,timeout=2)
            self.assertEqual(r["status"],"completed")
            gpid=int(pid_file.read_text())
            # Give the OS a brief moment to reap the SIGKILLed grandchild.
            dead=False
            for _ in range(20):
                try:
                    os.kill(gpid,0)
                    time.sleep(0.02)
                except ProcessLookupError:
                    dead=True;break
            if not dead:
                try:os.kill(gpid,signal.SIGKILL)
                except ProcessLookupError:pass
            self.assertTrue(dead,"grandchild survived process group cleanup")
        # 4. Secondary non-reaping fallback (ENOSYS on waitid): pidfd/kqueue still kills
        # process group BEFORE reaping process.pid.
        events.clear()
        def enosys(*a,**kw):raise OSError(errno.ENOSYS,"unsupported")
        with patch.object(runner.os,"waitid",side_effect=enosys), patch.object(runner.os,"killpg",side_effect=spy_killpg), patch.object(subprocess.Popen,"wait",spy_wait):
            _,r=self.run_code('import sys,json;json.load(sys.stdin);print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{}}}))')
        self.assertEqual(r["status"],"completed")
        self.assertEqual(events,["killpg","wait"])
        # 5. Final fallback (all non-reaping waiters unavailable): normal exit must NOT call killpg after wait().
        events.clear()
        with patch.object(runner.os,"waitid",side_effect=enosys), patch.object(runner,"_wait_nonreaping_secondary",return_value=(False,False)), patch.object(runner.os,"killpg",side_effect=spy_killpg), patch.object(subprocess.Popen,"wait",spy_wait):
            _,r=self.run_code('import sys,json;json.load(sys.stdin);print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{}}}))')
        self.assertEqual(r["status"],"completed")
        self.assertEqual(events,["wait"])
        # 6. Final fallback timeout calls killpg BEFORE final reap wait().
        events.clear()
        with patch.object(runner.os,"waitid",side_effect=enosys), patch.object(runner,"_wait_nonreaping_secondary",return_value=(False,False)), patch.object(runner.os,"killpg",side_effect=spy_killpg), patch.object(subprocess.Popen,"wait",spy_wait):
            _,r=self.run_code("import time;time.sleep(30)",timeout=0.1)
        self.assertEqual(r["status"],"timeout")
        self.assertEqual(events,["wait","killpg","wait"])

    def test_wave3_reserialization_expansion_dos_and_action_complexity_caps(self):
        from fpl_bench.runner import MAX_POLICY_JSON_BYTES
        # 1. Nesting depth expansion bomb (compact < 2 MiB, depth > MAX_ACTION_DEPTH).
        deep_code='''import sys,json
d=json.load(sys.stdin);k=next(iter(d["observations"]))
v="x"
for _ in range(40):v=[v]
print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{k:v}}},separators=(",",":")))'''
        p,r=self.run_code(deep_code,timeout=3)
        self.assertEqual(r["status"],"output_limit")
        self.assertEqual(p["policies"]["candidate"],{})
        # 2. High AST node count bomb in a single action (> MAX_ACTION_NODES).
        nodes_code='''import sys,json
d=json.load(sys.stdin);k=next(iter(d["observations"]))
print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{k:[0]*2000}}},separators=(",",":")))'''
        p,r=self.run_code(nodes_code,timeout=3)
        self.assertEqual(r["status"],"output_limit")
        self.assertEqual(p["policies"]["candidate"],{})
        # 3. Single oversized action (> MAX_ACTION_BYTES, still well under MAX_JSON_BYTES).
        big_action_code='''import sys,json
d=json.load(sys.stdin);k=next(iter(d["observations"]))
print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{k:{"blob":"a"*30000}}}},separators=(",",":")))'''
        p,r=self.run_code(big_action_code,timeout=3)
        self.assertEqual(r["status"],"output_limit")
        self.assertEqual(p["policies"]["candidate"],{})
        # 4. Aggregate re-serialized policy exceeding MAX_POLICY_JSON_BYTES.
        from unittest.mock import patch
        from fpl_bench import runner
        self.assertEqual(MAX_POLICY_JSON_BYTES,MAX_JSON_BYTES//8)
        agg_code='''import sys,json
d=json.load(sys.stdin)
acts={k:{"pad":"a"*500} for k in d["observations"]}
print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":acts}},separators=(",",":")))'''
        with patch.object(runner,"MAX_POLICY_JSON_BYTES",1024):
            p,r=self.run_code(agg_code,timeout=3)
        self.assertEqual(r["status"],"output_limit")
        self.assertEqual(p["policies"]["candidate"],{})

    def test_wave3_rlimits_applied_and_unlinked_temp_io(self):
        import resource
        # Verify child sees lowered RLIMIT_FSIZE, RLIMIT_CPU, RLIMIT_NOFILE, RLIMIT_NPROC
        # and no harness stdout/stderr/input files exist in cwd or parent dir.
        code='''import sys,json,os,resource
from pathlib import Path
json.load(sys.stdin)
for base in (Path("."), Path("..")):
    for name in ("stdout","stderr","input"):
        assert not (base/name).exists(), f"exposed {base/name}"
fsize=resource.getrlimit(resource.RLIMIT_FSIZE)[0]
cpu=resource.getrlimit(resource.RLIMIT_CPU)[0]
nofile=resource.getrlimit(resource.RLIMIT_NOFILE)[0]
nproc=resource.getrlimit(resource.RLIMIT_NPROC)[0]
assert fsize<=2*1024*1024+1, fsize
assert cpu<=15, cpu
assert nofile<=256, nofile
assert nproc<=1024, nproc
print(json.dumps({"schema":"fpl-policies/v1","policies":{"candidate":{}}}))'''
        p,r=self.run_code(code,timeout=2)
        self.assertEqual(r["status"],"completed")
        self.assertEqual(p["policies"]["candidate"],{})
