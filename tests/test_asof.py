import json,tempfile,shutil,unittest
from pathlib import Path
from fpl_bench.asof import select
from fpl_bench.replay import read,digest,parse_visible,offer
from fpl_bench.verifier import evaluate

ROOT=Path(__file__).resolve().parents[1]/"fixtures"
class AsofTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d=Path(self.temp.name)/"asof"
        shutil.copytree(ROOT/"asof",self.d)
        self.manifest=self.d/"manifest.json"
    def change(self,edit):
        m=read(self.manifest);edit(m);self.manifest.write_text(json.dumps(m))
    def test_strict_cutoff_and_no_future_payload_read(self):
        r,v=select(self.manifest,materialize=True)
        self.assertEqual(r["status"],"selected")
        self.assertEqual(r["skipped"],{"not_predeadline":2,"wrong_context":1})
        self.assertEqual(r["selected"]["state"]["id"],"state-latest")
        self.assertEqual(v["state"]["bank"],10)
        self.assertEqual(r["visible_sha256"],digest(v))
        self.assertNotIn("must-not-read",json.dumps(r))
        self.assertEqual(parse_visible(v)[2].bank,10)
        # Candidate can use the synthetic output unchanged. Original oracle
        # cannot be reused with a different materialized observation digest.
        target=self.d/"visible.json";target.write_text(json.dumps(v))
        c=self.d/"candidate.json";c.write_text(json.dumps(offer(target,ROOT/"visible/actions.json")))
        with self.assertRaisesRegex(ValueError,"ancestry mismatch"):
            evaluate(target,c,ROOT/"verifier/week10-outcome.json")
    def test_real_manifest_audit_only(self):
        self.change(lambda m:m.update(synthetic=False))
        r,v=select(self.manifest)
        self.assertFalse(r["synthetic"]);self.assertIsNone(v)
        self.assertNotIn("squad",json.dumps(r))
        with self.assertRaisesRegex(ValueError,"audit-only"):select(self.manifest,materialize=True)
    def test_missing_and_conflicting_evidence(self):
        self.change(lambda m:m["records"].pop(0))
        r,v=select(self.manifest);self.assertEqual(r["missing"],["rules"])
        with self.assertRaisesRegex(ValueError,"missing evidence"):select(self.manifest,materialize=True)
        shutil.copy(ROOT/"asof/manifest.json",self.manifest)
        def conflict(m):
            r=dict(m["records"][1]);r.update(id="conflict",sha256="a"*64)
            m["records"].append(r)
        self.change(conflict)
        with self.assertRaisesRegex(ValueError,"conflicting evidence"):select(self.manifest)
    def test_byte_mutation_availability_and_wrong_context(self):
        p=self.d/"state.json";p.write_text(p.read_text()+"\n")
        with self.assertRaisesRegex(ValueError,"bytes changed"):select(self.manifest)
        shutil.copy(ROOT/"asof/state.json",p)
        self.change(lambda m:m["records"][1].update(available_at="2027-01-02T09:59:00+00:00"))
        with self.assertRaisesRegex(ValueError,"availability precedes"):select(self.manifest)
    def test_visible_available_time_must_also_precede_deadline(self):
        _,v=select(self.manifest,materialize=True)
        v["evidence"][0]["available_at"]=v["deadline"]
        with self.assertRaisesRegex(ValueError,"deadline"):parse_visible(v)
    def test_state_gameweek_requires_strict_int_without_materialize(self):
        from hashlib import sha256
        for bad_gw in (True, 1.0):
            shutil.copy(ROOT/"asof/manifest.json",self.manifest)
            shutil.copy(ROOT/"asof/state.json",self.d/"state.json")
            state=read(self.d/"state.json");state["gameweek"]=bad_gw
            raw=(json.dumps(state)+"\n").encode()
            (self.d/"state.json").write_bytes(raw)
            digest_hex=sha256(raw).hexdigest()
            def edit(m):
                m["gameweek"]=1
                for r in m["records"]:
                    if r["gameweek"]==10:
                        r["gameweek"]=1
                    if r["id"]=="state-latest":
                        r["sha256"]=digest_hex
            self.change(edit)
            with self.assertRaisesRegex(ValueError,"state gameweek mismatch"):
                select(self.manifest,materialize=False)

    def test_wave3_audit_only_validates_schemas_and_rejects_postdeadline_fields(self):
        from hashlib import sha256
        def rewrite_asset(record_id, filename, mutate_fn):
            shutil.copy(ROOT/"asof/manifest.json",self.manifest)
            for name in ("players.json","state.json","rules.json"):
                shutil.copy(ROOT/"asof"/name,self.d/name)
            doc=read(self.d/filename)
            doc=mutate_fn(doc)
            raw=(json.dumps(doc)+"\n").encode()
            (self.d/filename).write_bytes(raw)
            h=sha256(raw).hexdigest()
            def edit(m):
                m["synthetic"]=False
                for r in m["records"]:
                    if r["id"]==record_id:
                        r["sha256"]=h
            self.change(edit)
        # Forbidden post-deadline/outcome fields on players, state, rules must fail even with materialize=False.
        rewrite_asset("players-latest","players.json",lambda d:[{**d[0],"points":15},*d[1:]])
        with self.assertRaises(ValueError):select(self.manifest,materialize=False)
        rewrite_asset("players-latest","players.json",lambda d:{"scores":[{"id":"p01","points":10}]})
        with self.assertRaises(ValueError):select(self.manifest,materialize=False)
        rewrite_asset("state-latest","state.json",lambda d:{**d,"outcomes":[]})
        with self.assertRaises(ValueError):select(self.manifest,materialize=False)
        rewrite_asset("state-latest","state.json",lambda d:{**d,"bank":-5})
        with self.assertRaises(ValueError):select(self.manifest,materialize=False)
        rewrite_asset("rules-latest","rules.json",lambda d:{**d,"scores":[]})
        with self.assertRaises(ValueError):select(self.manifest,materialize=False)

    def test_wave3_canonical_player_and_squad_ordering(self):
        from hashlib import sha256
        r_orig,v_orig=select(self.manifest,materialize=True)
        # Reverse players.json and state.json squad ordering; canonical digests and visible must match.
        players=list(reversed(read(self.d/"players.json")))
        raw_p=(json.dumps(players)+"\n").encode()
        (self.d/"players.json").write_bytes(raw_p)
        state=read(self.d/"state.json")
        state["squad"]=list(reversed(state["squad"]))
        state["chips"]=list(reversed(state["chips"]))
        raw_s=(json.dumps(state)+"\n").encode()
        (self.d/"state.json").write_bytes(raw_s)
        hp,hs=sha256(raw_p).hexdigest(),sha256(raw_s).hexdigest()
        def edit(m):
            for r in m["records"]:
                if r["id"]=="players-latest":r["sha256"]=hp
                if r["id"]=="state-latest":r["sha256"]=hs
        self.change(edit)
        r_rev,v_rev=select(self.manifest,materialize=True)
        self.assertEqual([p["id"] for p in v_rev["players"]],sorted(p["id"] for p in v_rev["players"]))
        self.assertEqual([h["id"] for h in v_rev["state"]["squad"]],sorted(h["id"] for h in v_rev["state"]["squad"]))
        self.assertEqual(r_rev["selected"]["players"]["normalized_sha256"],r_orig["selected"]["players"]["normalized_sha256"])
        self.assertEqual(r_rev["selected"]["state"]["normalized_sha256"],r_orig["selected"]["state"]["normalized_sha256"])
        self.assertEqual(r_rev["visible_sha256"],r_orig["visible_sha256"])
        self.assertEqual(v_rev,v_orig)
