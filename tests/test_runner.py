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
