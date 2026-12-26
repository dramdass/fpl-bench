import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

example=Path(__file__).resolve().parents[1]/"examples/defence-choice"
script=example/"portable_receipts.py"

@unittest.skipUnless(importlib.util.find_spec("atif_evals"),"requires pinned ATIF Evals")
class PortableReceiptTests(unittest.TestCase):
    def imports(self):
        try:
            from atif_evals.receipts import join,open_directory
        except ImportError:
            self.skipTest("requires ATIF Evals v0.1.11")
        spec=importlib.util.spec_from_file_location("receipt_adapter",script)
        adapter=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        ev_spec=importlib.util.spec_from_file_location("defence_choice_evaluate",example/"evaluate.py")
        ev=importlib.util.module_from_spec(ev_spec)
        ev_spec.loader.exec_module(ev)
        return adapter,ev.write_local_evidence,ev.canonical_digest,join

    def fixture(self,root):
        adapter,write,digest,join=self.imports()
        source=root/"local"
        visible={"matchday":6,"date":"2025-03-01","home_prior_clean_sheets":[0]*5,"away_prior_clean_sheets":[1]*5}
        observation=digest(["synthetic"])
        write(source,[(observation,visible,"home","home",(0,1)),(observation,visible,"prior-rate","away",(0,1))])
        return adapter,source,join

    def test_real_cli_and_independent_join(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);adapter,source,join=self.fixture(root)
            h=hashlib.sha256((source/"verifier-outcomes.json").read_bytes()).hexdigest()
            out=root/"portable"
            proc=subprocess.run([sys.executable,str(script),str(source),"--legacy-receipt-sha256",h,"--out",str(out)],capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            result=json.loads(proc.stdout)
            report=join(out/"traces",out/"verifier-receipts.json",result["portable_receipt_sha256"])
            self.assertEqual(report["outcomes"],{"passed":1,"failed":1})
            self.assertEqual(report["full_trajectory_eligible"],0)
            self.assertEqual(out.stat().st_mode&0o077,0)
            for p in (out/"traces").glob("*.json"):
                self.assertEqual(p.stat().st_mode&0o077,0)
                trace=json.loads(p.read_text())
                self.assertIn("origin_trace_sha256",trace["extra"])
                self.assertNotIn("target_goals",json.dumps(trace))
            self.assertEqual((out/"verifier-receipts.json").stat().st_mode&0o077,0)

    def test_tampered_reward_even_with_new_digest_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);adapter,source,_=self.fixture(root)
            path=source/"verifier-outcomes.json"
            doc=json.loads(path.read_text())
            doc["outcomes"][0]["proxy_reward"]=4
            path.write_text(json.dumps(doc))
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            out=root/"portable"
            with self.assertRaises(ValueError):adapter.convert(source,digest,out)
            self.assertFalse(out.exists())

    def test_missing_receipt_and_wrong_legacy_hash_fail(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);adapter,source,_=self.fixture(root)
            out=root/"portable"
            with self.assertRaises(ValueError):adapter.convert(source,"0"*64,out)
            path=source/"verifier-outcomes.json"
            doc=json.loads(path.read_text());doc["outcomes"].pop()
            path.write_text(json.dumps(doc))
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):adapter.convert(source,digest,out)
            self.assertFalse(out.exists())

    def test_swapped_symlink_directory_and_receipt_reject(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);adapter,source,_=self.fixture(root)
            path=source/"verifier-outcomes.json"
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            out=root/"portable"
            (source/"traces").rename(root/"original")
            (source/"traces").symlink_to(root/"original",target_is_directory=True)
            with self.assertRaises(ValueError):adapter.convert(source,digest,out)
            self.assertFalse(out.exists())
            (source/"traces").unlink()
            (root/"original").rename(source/"traces")
            path.rename(root/"original-receipts")
            path.symlink_to(root/"original-receipts")
            with self.assertRaises(ValueError):adapter.convert(source,digest,out)
            self.assertFalse(out.exists())

    def test_wave3_convert_rolls_back_output_directory_on_write_error(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);adapter,source,_=self.fixture(root)
            digest=hashlib.sha256((source/"verifier-outcomes.json").read_bytes()).hexdigest()
            out=root/"portable-fail"
            real_pw=adapter.private_write
            calls={"n":0}
            def fail_second(*args,**kwargs):
                calls["n"]+=1
                if calls["n"]==2:
                    raise OSError("simulated disk full")
                return real_pw(*args,**kwargs)
            with patch.object(adapter,"private_write",side_effect=fail_second):
                with self.assertRaises(OSError):
                    adapter.convert(source,digest,out)
            self.assertFalse(out.exists())
