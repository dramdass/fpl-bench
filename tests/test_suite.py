import json,tempfile,unittest,shutil
from pathlib import Path
from fpl_bench.suite import submit,score,traces
from fpl_bench.replay import read,digest

ROOT=Path(__file__).resolve().parents[1]/"fixtures/suite"
V=ROOT/"visible/manifest.json";P=ROOT/"visible/policies.json";O=ROOT/"verifier/manifest.json"
class SuiteTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.d=Path(self.temp.name)
    def write(self,name,value):
        p=self.d/name;p.write_text(json.dumps(value));return p
    def test_coverage_and_trace_join(self):
        a=submit(V,P);s=self.write("s.json",a);r=score(V,s,O)
        self.assertEqual((r["observation_count"],r["case_count"]),(6,11))
        self.assertEqual(len(r["rejected_inputs"]),3)
        self.assertEqual(r["policies"]["transfer"]["coverage"],{"scored":10,"illegal":1,"missing_action":0})
        hashes={x["extra"]["receipt_sha256"] for x in traces(V,s)}
        self.assertEqual(len(hashes),6)
        self.assertEqual({row["receipt_sha256"] for row in r["rows"]},hashes)
        self.assertEqual(len(r["common_scored_cases"]),10)
        self.assertEqual(r["policies"]["transfer"]["common_observations"],5)
        self.assertNotIn("outcome_sha256",json.dumps(a))
    def test_policy_has_no_oracle_dependency(self):
        shutil.copytree(V.parent,self.d/"inputs")
        self.assertEqual(submit(self.d/"inputs/manifest.json",self.d/"inputs/policies.json"),submit(V,P))
    def test_missing_action_machine_readable(self):
        p=read(P);p["policies"]["hold"]={};s=self.write("s.json",submit(V,self.write("p.json",p)))
        r=score(V,s,O)
        self.assertEqual(r["policies"]["hold"]["coverage"]["missing_action"],11)
        self.assertIsNone(r["policies"]["hold"]["mean_net_scored"])
        self.assertEqual(r["common_scored_cases"],[])
    def test_repeated_oracle_is_rejected(self):
        shutil.copytree(O.parent,self.d/"oracle")
        o=self.d/"oracle/manifest.json";d=read(o)
        d["cases"].append({**d["cases"][0],"id":"new"})
        o.write_text(json.dumps(d))
        with self.assertRaisesRegex(ValueError,"duplicate outcome"):
            score(V,self.write("s.json",submit(V,P)),o)
    def test_oracle_tampering_and_unknown_action(self):
        p=read(P);p["policies"]["hold"]["unknown"]={}
        with self.assertRaisesRegex(ValueError,"unknown or rejected"):submit(V,self.write("p.json",p))
        shutil.copytree(O.parent,self.d/"oracle")
        o=self.d/"oracle/manifest.json";d=read(o)
        f=o.parent/d["cases"][0]["outcome"];a=read(f);a["scores"][0]["points"]+=1;f.write_text(json.dumps(a))
        with self.assertRaisesRegex(ValueError,"outcome digest mismatch"):score(V,self.write("s.json",submit(V,P)),o)

    def test_malformed_policy_action_is_counted_illegal_not_crash(self):
        p=read(P)
        key=next(iter(p["policies"]["hold"]))
        for broken in (None,{"transfers":[["p01"]]},[],{"transfers":[]}):
            copy=json.loads(json.dumps(p));copy["policies"]["hold"][key]=broken
            s=self.write("s.json",submit(V,self.write("p.json",copy)))
            r=score(V,s,O)
            self.assertGreater(r["policies"]["hold"]["coverage"]["illegal"],0)
            self.assertEqual(r["policies"]["captain"]["coverage"]["scored"],11)

    def test_candidate_bundle_contains_only_eligible_observations(self):
        from fpl_bench.suite import visible_bundle
        bundle=visible_bundle(V)
        self.assertEqual(len(bundle["observations"]),6)
        self.assertNotIn("outcome",json.dumps(bundle))
        self.assertEqual(set(bundle["observations"]),set(submit(V,P)["eligible"]))

    def test_duplicate_semantic_outcome_reordered_and_new_timestamp(self):
        shutil.copytree(O.parent,self.d/"oracle")
        o=self.d/"oracle/manifest.json";d=read(o)
        first=d["cases"][0]
        changed=read(o.parent/first["outcome"])
        changed["scores"].reverse()
        changed["resolved_at"]="2027-01-04T00:00:00+00:00"
        self.write("oracle/alternate.json",changed)
        d["cases"].append({**first,"id":"new","outcome":"alternate.json","outcome_sha256":digest(changed)})
        o.write_text(json.dumps(d))
        with self.assertRaisesRegex(ValueError,"duplicate outcome"):
            score(V,self.write("s.json",submit(V,P)),o)

    def test_forged_submission_unknown_observation_rejected(self):
        a=submit(V,P)
        a["policies"]["hold"]["not-an-observation"]={}
        with self.assertRaisesRegex(ValueError,"unknown observation"):
            score(V,self.write("s.json",a),O)

    def test_visible_bundle_never_rereads_verified_document(self):
        from unittest.mock import patch
        from fpl_bench.replay import read_with_sha256
        from fpl_bench.suite import visible_bundle
        calls={}
        def counted(path,*,dir_fd=None):
            p=str(path);calls[p]=calls.get(p,0)+1
            if calls[p]>1:raise AssertionError("reread verified bytes")
            return read_with_sha256(path,dir_fd=dir_fd)
        with patch("fpl_bench.suite.read_with_sha256",side_effect=counted):
            self.assertEqual(len(visible_bundle(V)["observations"]),6)
        self.assertGreaterEqual(len(calls),7)

    def test_wave3_oversized_illegal_action_compacted_without_dosing_other_policies(self):
        from fpl_bench.replay import MAX_JSON_BYTES
        p=read(P)
        # Hostile contestant submits huge/deep illegal actions under 2 MiB raw that
        # would otherwise indent-expand past MAX_JSON_BYTES and DoS suite-score/suite-trace.
        deep="x"
        for _ in range(45):
            deep=[deep]
        hostile={}
        for idx,k in enumerate(p["policies"]["hold"]):
            hostile[k]=deep if idx%2==0 else {"junk":"a"*250000}
        p["policies"]["hostile"]=hostile
        sub_obj=submit(V,self.write("p-hostile.json",p))
        indented=(json.dumps(sub_obj,sort_keys=True,indent=2,allow_nan=False)+"\n").encode("utf-8")
        self.assertLessEqual(len(indented),MAX_JSON_BYTES)
        for row in sub_obj["policies"]["hostile"].values():
            self.assertFalse(row["legal"])
            self.assertEqual(row["action"]["_compacted"],"oversized_illegal_action")
            self.assertEqual(len(row["action"]["sha256"]),64)
        s=self.write("s-hostile.json",sub_obj)
        r=score(V,s,O)
        self.assertEqual(r["policies"]["hold"]["coverage"]["scored"],11)
        self.assertEqual(r["policies"]["hostile"]["coverage"]["illegal"],11)
        tr_list=list(traces(V,s))
        self.assertEqual(len(tr_list),6)

    def test_wave3_asset_rejects_slashes_and_backslashes(self):
        from fpl_bench.suite import asset
        for bad in ("a/b.json","a\\b.json","../x.json","..\\x.json",".","..",""):
            with self.assertRaisesRegex(ValueError,"basename"):
                asset(V.parent,bad)

    def test_suite_trace_rejects_forged_transitions(self):
        from copy import deepcopy
        import subprocess,sys
        base=submit(V,P)
        key=next(iter(base["policies"]["hold"]))
        bad_key=next(k for k,v in base["policies"]["transfer"].items() if not v["legal"])
        mutations=[
            lambda s:s["policies"]["hold"][key].update(hit=4),
            lambda s:s["policies"]["hold"][key]["next_state"].update(bank=999),
            lambda s:s["policies"]["hold"].update({key:{"legal":False,"action":s["policies"]["hold"][key]["action"],"reason":"forged"}}),
            lambda s:s["policies"]["transfer"].update({bad_key:{"legal":True,"action":s["policies"]["transfer"][bad_key]["action"],"hit":0,"next_state":s["policies"]["hold"][bad_key]["next_state"]}}),
            lambda s:s["policies"]["transfer"][bad_key].update(reason=""),
        ]
        for idx,mutate in enumerate(mutations):
            forged=deepcopy(base);mutate(forged)
            sub=self.write(f"forged-{idx}.json",forged)
            with self.assertRaises(ValueError):list(traces(V,sub))
            out_dir=self.d/f"traces-{idx}"
            proc=subprocess.run([sys.executable,"-m","fpl_bench","suite-trace",str(V),str(sub),str(out_dir)],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertFalse(out_dir.exists())
