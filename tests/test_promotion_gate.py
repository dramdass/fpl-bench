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
