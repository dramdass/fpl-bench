import importlib.util
from datetime import date, timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory

spec=importlib.util.spec_from_file_location("feedback",Path(__file__).resolve().parents[1]/"examples/feedback-transfer/evaluate.py")
feedback=importlib.util.module_from_spec(spec);spec.loader.exec_module(feedback)

class FeedbackTransferTests(TestCase):
    def test_fit_uses_independent_label_not_observed_selected_reward(self):
        v={"home_prior_clean_sheets":[0]*5,"away_prior_clean_sheets":[1,0,0,0,0]}
        # Home concedes one, away concedes zero: away reward positive.
        rule=feedback.fit([("one",v,(0,1))])
        self.assertEqual(rule[1],{"n":1,"label_sum":1})
        self.assertEqual(feedback.choose(v,"verified-feedback",{"verified-feedback":rule}),"away")
        self.assertEqual(feedback.fit([("one",v,(1,0))])[1]["label_sum"],-1)
    def test_no_same_day_or_future_features(self):
        start=date(2025,8,1)
        past=[(start+timedelta(days=i),i+1,t,t+str(i),0,int(t=="A")) for i in range(5) for t in "ABC"]
        day=start+timedelta(days=8)
        low=past+[(day,6,"A","B",0,1),(day,6,"B","C",0,0)]
        high=past+[(day,6,"A","B",1,0),(day,6,"B","C",0,0),(day+timedelta(days=1),7,"A","C",4,3)]
        self.assertEqual([v for _,v,_ in feedback.observations(low)], [v for _,v,_ in feedback.observations(high)][:2])
    def test_placebo_preserves_label_totals_and_bin_sizes(self):
        rows=[(str(i),{"home_prior_clean_sheets":[0]*5,"away_prior_clean_sheets":[1]*i+[0]*(5-i)},(0,1) if i%2 else (1,0)) for i in range(6)]
        real=feedback.fit(rows);placebo=feedback.fit(rows,True)
        self.assertEqual(sum(x["label_sum"] for x in real.values()),sum(x["label_sum"] for x in placebo.values()))
        self.assertEqual({d:x["n"] for d,x in real.items()},{d:x["n"] for d,x in placebo.items()})
        self.assertEqual(placebo,feedback.fit(rows,True))
    def test_unsupported_score_encoding_fails_closed(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"fake.json";p.write_text('{"matches":[]}')
            with self.assertRaisesRegex(ValueError,"preregistered"):
                feedback.load(p,"test")
        with self.assertRaisesRegex(ValueError,"pinned blob"):
            feedback.normalize_short_scores({"matches":[]},b"not pinned")

    def test_load_rejects_symlink_and_oversized_text_and_prechecks_outputs(self):
        import sys
        with TemporaryDirectory() as d:
            root=Path(d)
            real=root/"real.json";real.write_text('{"matches":[]}')
            link=root/"link.json";link.symlink_to(real)
            with self.assertRaises(ValueError):feedback.load(link,"train")
            big=root/"big.json";big.write_bytes(b"a"*(feedback.base.MAX_BYTES+1))
            with self.assertRaisesRegex(ValueError,"size limit"):feedback.load(big,"train")
            # Symlink and oversized text_path rejected even if main test blob matches.
            fake_raw=b'{"matches":[]}'
            fake_blob=feedback.sha1(b"blob "+str(len(fake_raw)).encode()+b"\0"+fake_raw).hexdigest()
            fake_sha256=feedback.sha256(fake_raw).hexdigest()
            test_json=root/"test.json";test_json.write_bytes(fake_raw)
            txt_real=root/"txt.txt";txt_real.write_text("hi")
            txt_link=root/"txt-link.txt";txt_link.symlink_to(txt_real)
            txt_big=root/"txt-big.txt";txt_big.write_bytes(b"t"*(feedback.base.MAX_BYTES+1))
            with patch.dict(feedback.SOURCES,{"test":("2025-26",fake_blob,fake_sha256)}):
                with self.assertRaises(ValueError):feedback.load(test_json,"test",txt_link)
                with self.assertRaisesRegex(ValueError,"size limit"):feedback.load(test_json,"test",txt_big)
            # Wave 3: SHA-256 mismatch fails even when Git blob SHA-1 matches.
            with patch.dict(feedback.SOURCES,{"test":("2025-26",fake_blob,"0"*64)}):
                with self.assertRaisesRegex(ValueError,"preregistered"):feedback.load(test_json,"test",txt_real)
            fake_txt=b"fake"
            fake_txt_blob=feedback.sha1(b"blob "+str(len(fake_txt)).encode()+b"\0"+fake_txt).hexdigest()
            with patch.object(feedback,"TEXT_BLOB",fake_txt_blob), patch.object(feedback,"TEXT_SHA256","0"*64):
                with self.assertRaisesRegex(ValueError,"pinned blob"):
                    feedback.normalize_short_scores({"matches":[]},fake_txt)
            # Pre-check existing --out prevents trace side effects.
            out=root/"report.json";out.write_text("existing")
            trace_dir=root/"local";evidence=root/"evidence.json"
            argv=["evaluate.py","--train",str(real),"--validation",str(real),"--test",str(real),"--test-text",str(txt_real),"--out",str(out),"--local-trace-dir",str(trace_dir),"--trace-evidence",str(evidence)]
            with patch.object(sys,"argv",argv):
                with self.assertRaises(FileExistsError):feedback.main()
            self.assertFalse(trace_dir.exists())
            self.assertFalse(evidence.exists())
