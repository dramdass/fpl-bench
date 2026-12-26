import importlib.util
from pathlib import Path
import sys
from unittest import TestCase
from tempfile import TemporaryDirectory
from unittest.mock import patch

path=Path(__file__).resolve().parents[1]/"examples/feedback-transfer"
with patch.object(sys,"path",[str(path),*sys.path]):
    spec=importlib.util.spec_from_file_location("promotion_gate",path/"promotion_gate.py")
    promotion=importlib.util.module_from_spec(spec);spec.loader.exec_module(promotion)

class PromotionTests(TestCase):
    def test_validation_must_beat_both_baselines(self):
        visible={"home_prior_clean_sheets":[1,0,0,0,0],"away_prior_clean_sheets":[0]*5}
        # Learned away on d=-1, loses to both on this validation example.
        learned={-1:{"n":1,"label_sum":1}}
        result=promotion.gate([("a",visible,(1,0))],1,learned)
        self.assertFalse(result["promote"])
        self.assertEqual(result["points"],{"verified-feedback":0,"home":4,"prior-rate":4})
        self.assertTrue(promotion.gate([("a",visible,(0,1))],1,learned)["promote"])
    def test_low_or_zero_coverage_blocks_promotion(self):
        visible={"home_prior_clean_sheets":[1,0,0,0,0],"away_prior_clean_sheets":[0]*5}
        learned={-1:{"n":1,"label_sum":1}}
        self.assertFalse(promotion.gate([("a",visible,(0,1))],2,learned)["promote"])
        self.assertFalse(promotion.gate([],2,learned)["promote"])
    def test_role_binding_rejects_test_blob_for_validation(self):
        # A supplied wrong byte sequence must fail the role-bound digest
        # before any fixture score is parsed.
        with TemporaryDirectory() as d:
            p=Path(d)/"test.json";p.write_text('{"matches":[]}')
            with self.assertRaisesRegex(ValueError,"preregistered"):
                promotion.load(p,"validation")

    def test_cli_prechecks_existing_and_symlink_outputs_before_loading(self):
        import subprocess
        script=path/"promotion_gate.py"
        with TemporaryDirectory() as d:
            root=Path(d)
            missing=root/"missing.json"
            existing=root/"existing.json";existing.write_text('{"keep":true}\n')
            proc=subprocess.run([sys.executable,str(script),"--train",str(missing),"--validation",str(missing),"--out",str(existing)],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn("FileExistsError",proc.stderr)
            self.assertEqual(existing.read_text(),'{"keep":true}\n')
            target=root/"target.json"
            link=root/"out-link.json";link.symlink_to(target)
            proc=subprocess.run([sys.executable,str(script),"--train",str(missing),"--validation",str(missing),"--out",str(link)],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn("FileExistsError",proc.stderr)
            self.assertFalse(target.exists())

    def test_historical_audit_uses_strict_replay_time_and_matches_report(self):
        import json,subprocess
        audit_dir=Path(__file__).resolve().parents[1]/"examples/historical-audit"
        spec=importlib.util.spec_from_file_location("historical_audit",audit_dir/"audit.py")
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        # Reject naive timestamp (requires timezone-aware fpl_bench.replay.time).
        manifest=json.loads((audit_dir/"manifest.json").read_text())
        manifest["cases"][0]["deadline"]="2025-05-10T12:30:00"
        with self.assertRaisesRegex(ValueError,"timezone"):
            mod.audit(manifest)
        # CLI output matches pinned aggregate-report.json byte-for-byte.
        proc=subprocess.run([sys.executable,str(audit_dir/"audit.py")],capture_output=True,text=True,check=True)
        self.assertEqual(proc.stdout,(audit_dir/"aggregate-report.json").read_text())

    def test_wave3_historical_audit_validates_cases_gameweek_and_rights_cleared(self):
        import copy,json
        audit_dir=Path(__file__).resolve().parents[1]/"examples/historical-audit"
        spec=importlib.util.spec_from_file_location("historical_audit",audit_dir/"audit.py")
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        base_manifest=json.loads((audit_dir/"manifest.json").read_text())
        for mutate in (
            lambda m:m.update(rights_cleared="false"),
            lambda m:m.update(rights_cleared=0),
            lambda m:m.update(cases=[]),
            lambda m:m.update(cases="not-a-list"),
            lambda m:m["cases"].__setitem__(0,"bad"),
            lambda m:m["cases"][0].update(gameweek=True),
            lambda m:m["cases"][0].update(gameweek=0),
            lambda m:m["cases"][0].update(gameweek=39),
            lambda m:m["cases"][1].update(gameweek=m["cases"][0]["gameweek"]),
            lambda m:m["cases"][0].update(snapshot="bad"),
            lambda m:m["cases"][0].update(outcome=None),
        ):
            m=copy.deepcopy(base_manifest);mutate(m)
            with self.assertRaises(ValueError):
                mod.audit(m)
