import json, tempfile, unittest, shutil
from pathlib import Path
from dataclasses import replace
from fpl_bench.replay import load_visible,offer,digest,read,action_from
from fpl_bench.environment import apply,sell
from fpl_bench.verifier import evaluate

ROOT=Path(__file__).resolve().parents[1]
V=ROOT/"fixtures/visible/week10.json"
A=ROOT/"fixtures/visible/actions.json"
O=ROOT/"fixtures/verifier/week10-outcome.json"

class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name)
        self.doc,self.rules,self.state,self.players=load_visible(V)
        self.hold=action_from(read(A)["hold"])
    def write(self,name,value):
        p=self.dir/name;p.write_text(json.dumps(value));return p
    def test_actual_comparison(self):
        actions=offer(V,A)
        result=evaluate(V,self.write("c.json",actions),O)
        self.assertEqual(result["results"]["hold"]["net"],32)
        self.assertEqual(result["results"]["captain"]["net"],37)
        self.assertEqual(result["results"]["transfer"]["net"],46)
        self.assertFalse(result["results"]["unaffordable"]["legal"])
    def test_no_oracle_required_for_offer(self):
        v=self.dir/"visible";v.mkdir()
        shutil.copy(V,v/"week.json");shutil.copy(A,v/"actions.json")
        self.assertEqual(offer(v/"week.json",v/"actions.json"),offer(V,A))
        self.assertFalse((v/"week10-outcome.json").exists())
    def test_future_and_changed_evidence(self):
        doc=read(V);doc["evidence"][0]["observed_at"]="2027-01-03T00:00:00+00:00"
        with self.assertRaisesRegex(ValueError,"future evidence"):load_visible(self.write("v.json",doc))
        doc=read(V);doc["state"]["bank"]=100
        with self.assertRaisesRegex(ValueError,"digest mismatch"):load_visible(self.write("v2.json",doc))
    def test_incomplete_duplicate_and_early_outcomes(self):
        c=self.write("c.json",offer(V,A))
        for kind in ("missing","double","early"):
            o=read(O)
            if kind=="missing":o["scores"].pop()
            elif kind=="double":o["scores"].append(o["scores"][0])
            else:o["resolved_at"]=self.doc["deadline"]
            with self.assertRaises(ValueError):evaluate(V,c,self.write(kind+".json",o))
    def test_all_one_player_swaps_preserve_invariants(self):
        legal=0
        for outgoing in self.state.squad:
            for incoming in ("p16","p17"):
                p=outgoing.id
                a=replace(self.hold,transfers=((p,incoming),),starters=tuple(incoming if x==p else x for x in self.hold.starters),
                          bench=tuple(incoming if x==p else x for x in self.hold.bench),captain=incoming if self.hold.captain==p else self.hold.captain,
                          vice=incoming if self.hold.vice==p else self.hold.vice)
                try:tr=apply(self.rules,self.state,self.players,a)
                except ValueError:continue
                legal+=1
                self.assertEqual(self.players[p].pos,self.players[incoming].pos)
                self.assertGreaterEqual(tr.state.bank,0);self.assertEqual(len(set(h.id for h in tr.state.squad)),15)
                self.assertEqual(tr.hit,0);self.assertEqual(tr.state.gameweek,11)
        self.assertGreater(legal,0)
    def test_chips_rollover_and_cost(self):
        tr=apply(self.rules,replace(self.state,free_transfers=5),self.players,replace(self.hold,chip="TC"))
        self.assertEqual(tr.state.free_transfers,5);self.assertNotIn("TC",tr.state.chips)
        with self.assertRaises(ValueError):apply(self.rules,self.state,self.players,replace(self.hold,chip="WC"))
        with self.assertRaises(ValueError):apply(self.rules,self.state,self.players,replace(self.hold,captain=self.hold.vice))
        self.assertEqual([sell(50,p) for p in (47,50,51,52,55)],[47,50,50,51,52])
        transfer=action_from(read(A)["transfer"])
        tr=apply(self.rules,replace(self.state,free_transfers=0),self.players,transfer)
        self.assertEqual(tr.hit,4);self.assertEqual(tr.state.bank,5)
    def test_tampered_candidate(self):
        c=offer(V,A);c["candidates"]["hold"]["hit"]=9
        with self.assertRaisesRegex(ValueError,"transition mismatch"):evaluate(V,self.write("c.json",c),O)

if __name__=="__main__":unittest.main()

class ChipTests(unittest.TestCase):
    def test_chip_point_accounting_and_keeper_substitution(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            a=read(A)["hold"]
            (p/"actions.json").write_text(json.dumps({"normal":a,"tc":{**a,"chip":"TC"},"bb":{**a,"chip":"BB"}}))
            (p/"c.json").write_text(json.dumps(offer(V,p/"actions.json")))
            r=evaluate(V,p/"c.json",O)["results"]
            self.assertEqual(r["tc"]["net"]-r["normal"]["net"],3)
            self.assertEqual(r["bb"]["net"]-r["normal"]["net"],8)
            o=read(O);o["scores"][0].update(minutes=0,appeared=False,points=0)
            (p/"o.json").write_text(json.dumps(o))
            self.assertIn("p02",evaluate(V,p/"c.json",p/"o.json")["results"]["normal"]["autosub_in"])


class AutosubTests(unittest.TestCase):
    def test_fixtures(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"c.json";p.write_text(json.dumps(offer(V,A)))
            def score(name):return evaluate(V,p,ROOT/f"fixtures/verifier/{name}.json")["results"]["hold"]
            self.assertIn("p02",score("missed-keeper")["autosub_in"])
            self.assertEqual(score("vice-fallback")["captain"],"p09")
            self.assertIsNone(score("both-captains-miss")["captain"])
            self.assertNotIn("p07",score("zero-minute-card")["autosub_in"])
            self.assertEqual(score("zero-minute-card")["captain"],"p09")
            self.assertEqual(len(score("multiple-absences")["autosub_in"]),3)

    def test_exhaustive_absence_masks_and_bench_orders(self):
        from itertools import permutations
        from fpl_bench.environment import formation
        from fpl_bench.verifier import select_lineup
        _,rules,state,players=load_visible(V)
        h=action_from(read(A)["hold"])
        # Every availability mask for the 15-player squad, with all six
        # orderings of the outfield bench (196,608 deterministic states).
        for perm in permutations(("p07","p12","p15")):
            a=replace(h,bench=("p02",)+perm)
            for mask in range(1<<15):
                unavailable={x for i,x in enumerate(a.starters+a.bench) if mask & (1<<i)}
                scores={p:{"minutes":0 if p in unavailable else 90,"appeared":p not in unavailable,"carded":False} for p in players}
                lineup=select_lineup(a,players,rules,scores)
                self.assertEqual(len(lineup),11)
                self.assertEqual(len(set(lineup)),11)
                self.assertTrue(formation(lineup,players,rules))
                self.assertTrue(set(a.starters)-unavailable<=set(lineup))
                self.assertTrue(all(scores[p]["minutes"]>0 for p in set(lineup)-set(a.starters)))
                self.assertEqual("p02" in lineup,"p01" in unavailable and "p02" not in unavailable)
        # With three starting defenders, only a defender can fill a missing defender;
        # a higher-priority midfielder or forward is not eligible.
        a=replace(h,starters=tuple("p12" if p=="p06" else p for p in h.starters),bench=("p02","p15","p07","p06"))
        scores={p:{"minutes":0 if p=="p03" else 90,"appeared":p!="p03","carded":False} for p in players}
        lineup=select_lineup(a,players,rules,scores)
        self.assertIn("p07",lineup);self.assertNotIn("p15",lineup)

    def test_bench_priority_not_points_and_no_eligible_replacement(self):
        from fpl_bench.verifier import select_lineup
        _,rules,state,players=load_visible(V)
        h=action_from(read(A)["hold"])
        scores={p:{"minutes":90,"appeared":True,"carded":False,"points":999 if p=="p15" else 1} for p in players}
        scores["p08"].update(minutes=0,appeared=False,points=0)
        a=replace(h,bench=("p02","p12","p15","p07"))
        self.assertIn("p12",select_lineup(a,players,rules,scores))
        self.assertNotIn("p15",select_lineup(a,players,rules,scores))
        for p in a.bench+("p01",):
            scores[p].update(minutes=0,appeared=False,points=0)
        self.assertEqual(select_lineup(a,players,rules,scores),h.starters)

class SeasonBoundaryTests(unittest.TestCase):
    def test_chip_inventory_expires_and_resets_at_configured_boundary(self):
        _,rules,state,players=load_visible(V);a=action_from(read(A)["hold"])
        rules=replace(rules,chip_reset_after=19)
        # GW19 uses last first-half chip, but GW20 has a new set.
        tr=apply(rules,replace(state,gameweek=19,chips=("TC",)),players,replace(a,chip="TC"))
        self.assertEqual(tr.state.gameweek,20)
        self.assertEqual(tr.state.chips,("BB","TC"))
        tr=apply(rules,replace(state,gameweek=19,chips=("TC",)),players,a)
        self.assertEqual(tr.state.chips,("BB","TC"))
        tr=apply(rules,replace(state,gameweek=18,chips=("TC",)),players,replace(a,chip="TC"))
        self.assertEqual(tr.state.chips,())
        tr=apply(rules,replace(state,gameweek=20,chips=("TC",)),players,replace(a,chip="TC"))
        self.assertEqual(tr.state.chips,())
        self.assertEqual(tr.state.free_transfers,2)
    def test_deadline_equality_is_not_predeadline(self):
        from fpl_bench.replay import parse_visible
        doc=read(V);doc["evidence"][0]["observed_at"]=doc["deadline"]
        with self.assertRaisesRegex(ValueError,"deadline"):
            parse_visible(doc)

    def test_triple_captain_fallback_and_bench_boost_no_autosub(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            base=read(A)["hold"]
            actions={"tc":{**base,"chip":"TC"},"bb":{**base,"chip":"BB"}}
            (p/"a.json").write_text(json.dumps(actions))
            (p/"c.json").write_text(json.dumps(offer(V,p/"a.json")))
            o=ROOT/"fixtures/verifier/vice-fallback.json"
            reports=evaluate(V,p/"c.json",o)["results"]
            self.assertEqual(reports["tc"]["captain"],"p09")
            self.assertEqual(reports["tc"]["captain_extra"],16)
            self.assertEqual(len(reports["bb"]["scoring_lineup"]),15)
            self.assertEqual(reports["bb"]["autosub_in"],[])
            both=evaluate(V,p/"c.json",ROOT/"fixtures/verifier/both-captains-miss.json")["results"]
            self.assertIsNone(both["tc"]["captain"])
            self.assertEqual(both["tc"]["captain_extra"],0)


class HardeningValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name)

    def write(self,name,value):
        p=self.dir/name;p.write_text(json.dumps(value));return p

    def test_evaluate_receipt_rejects_malformed_candidates_with_value_error(self):
        from copy import deepcopy
        from fpl_bench.verifier import evaluate_receipt, validate_outcome
        doc=read(V);outcome=read(O);base=offer(V,A)
        # Empty candidates stays allowed (used by abstaining policies and outcome checks).
        empty={"schema":"fpl-candidates/v1","visible_sha256":digest(doc),"candidates":{}}
        self.assertEqual(evaluate_receipt(doc,empty,outcome)["results"],{})
        self.assertEqual(len(validate_outcome(doc,outcome)),17)
        bad_outcome=deepcopy(outcome);bad_outcome["resolved_at"]=doc["deadline"]
        with self.assertRaises(ValueError):validate_outcome(doc,bad_outcome)
        # Non-dict candidates map
        for bad_map in (None,[],123,"hold"):
            c=deepcopy(base);c["candidates"]=bad_map
            with self.assertRaises(ValueError):evaluate_receipt(doc,c,outcome)
        # Malformed candidate rows (missing keys, extra keys, non-dict, non-bool legal, bad reason, forged legal/next_state)
        hold_row=deepcopy(base["candidates"]["hold"])
        unaff_row=deepcopy(base["candidates"]["unaffordable"])
        bad_rows=[
            None,
            [],
            {},
            {"legal":True,"action":hold_row["action"]},
            {**hold_row,"extra":1},
            {**hold_row,"legal":1},
            {**hold_row,"next_state":{**hold_row["next_state"],"bank":999}},
            {"legal":False,"action":hold_row["action"],"reason":"forged"},
            {**unaff_row,"extra":1},
            {"legal":False,"action":unaff_row["action"]},
            {"legal":False,"action":unaff_row["action"],"reason":""},
            {"legal":False,"action":unaff_row["action"],"reason":123},
            {"legal":True,"action":unaff_row["action"],"hit":0,"next_state":hold_row["next_state"]},
        ]
        for row in bad_rows:
            c=deepcopy(base);c["candidates"]={"hold":row}
            with self.assertRaises(ValueError):evaluate_receipt(doc,c,outcome)

    def test_cli_trace_validates_visible_and_recomputes_transitions(self):
        import subprocess,sys
        from copy import deepcopy
        from fpl_bench.cli import build_trace
        good_c=self.write("good-candidates.json",offer(V,A))
        trace=build_trace(V,good_c)
        self.assertEqual(trace["schema_version"],"ATIF-v1.8")
        # Future-dated visible with matching visible_sha256 must be rejected.
        bad_v=read(V);bad_v["evidence"][0]["observed_at"]="2027-01-03T00:00:00+00:00"
        bad_v_path=self.write("bad-visible.json",bad_v)
        forged_for_bad_v=self.write("forged-bad-v.json",{"schema":"fpl-candidates/v1","visible_sha256":digest(bad_v),"candidates":offer(V,A)["candidates"]})
        with self.assertRaises(ValueError):build_trace(bad_v_path,forged_for_bad_v)
        # Arbitrary JSON merely sharing visible_sha256 must be rejected.
        arbitrary=self.write("arbitrary.json",{"visible_sha256":digest(read(V)),"anything":True})
        with self.assertRaises(ValueError):build_trace(V,arbitrary)
        # Empty candidates map must be rejected by trace.
        empty=self.write("empty.json",{"schema":"fpl-candidates/v1","visible_sha256":digest(read(V)),"candidates":{}})
        with self.assertRaises(ValueError):build_trace(V,empty)
        # Forged hit / next_state / legal must be rejected and CLI writes no output.
        for mutate in (
            lambda c:c["candidates"]["hold"].update(hit=9),
            lambda c:c["candidates"]["hold"]["next_state"].update(bank=999),
            lambda c:c["candidates"].update(hold={"legal":False,"action":c["candidates"]["hold"]["action"],"reason":"fake"}),
        ):
            forged=deepcopy(offer(V,A));mutate(forged)
            p=self.write("forged.json",forged)
            with self.assertRaises(ValueError):build_trace(V,p)
            out=self.dir/"should-not-exist.json"
            proc=subprocess.run([sys.executable,"-m","fpl_bench","trace",str(V),str(p),str(out)],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertFalse(out.exists())

    def test_cli_asof_select_and_run_policy_precheck_outputs(self):
        import subprocess,sys
        asof_manifest=ROOT/"fixtures/asof/manifest.json"
        existing_receipt=self.dir/"existing-receipt.json";existing_receipt.write_text("{}\n")
        vis_out=self.dir/"vis-out.json"
        proc=subprocess.run([sys.executable,"-m","fpl_bench","asof-select",str(asof_manifest),str(existing_receipt),"--synthetic-visible-out",str(vis_out)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertFalse(vis_out.exists())
        # Same path for receipt and visible out must fail and write nothing.
        same=self.dir/"same.json"
        proc=subprocess.run([sys.executable,"-m","fpl_bench","asof-select",str(asof_manifest),str(same),"--synthetic-visible-out",str(same)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertFalse(same.exists())
        # run-policy with existing report_out must fail before writing policy_out or executing child.
        suite_manifest=ROOT/"fixtures/suite/visible/manifest.json"
        existing_report=self.dir/"existing-report.json";existing_report.write_text("{}\n")
        policy_out=self.dir/"policy-out.json"
        marker=self.dir/"child-ran"
        code=f"from pathlib import Path;Path({str(marker)!r}).write_text('ran')"
        proc=subprocess.run([sys.executable,"-m","fpl_bench","run-policy","--trusted-local","--timeout","2",str(suite_manifest),"cand",str(policy_out),str(existing_report),"--",sys.executable,"-c",code],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertFalse(policy_out.exists())
        self.assertFalse(marker.exists())
        # Same path for policy_out and report_out must fail and write nothing.
        same_rp=self.dir/"same-rp.json"
        proc=subprocess.run([sys.executable,"-m","fpl_bench","run-policy","--trusted-local","--timeout","2",str(suite_manifest),"cand",str(same_rp),str(same_rp),"--",sys.executable,"-c",code],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertFalse(same_rp.exists())
        self.assertFalse(marker.exists())

    def test_cli_write_and_write_all_pre_serialize_and_clean_rollback(self):
        import os
        from unittest.mock import patch
        from fpl_bench.cli import write, write_all
        # NaN fails in memory before creating parent directory or file.
        nested=self.dir/"never-created"/"out.json"
        with self.assertRaises(ValueError):
            write(nested,{"bad":float("nan")})
        self.assertFalse(nested.exists())
        self.assertFalse(nested.parent.exists())
        # write_all pre-serializes all items before writing item 1.
        p1,p2=self.dir/"a.json",self.dir/"b.json"
        with self.assertRaises(ValueError):
            write_all([(p1,{"ok":1}),(p2,{"bad":float("nan")})])
        self.assertFalse(p1.exists())
        self.assertFalse(p2.exists())
        # Mid-write OSError unlinks the failing file AND rolls back earlier files.
        real_fdopen=os.fdopen
        calls={"n":0}
        class FailingFile:
            def __init__(self,f):self._f=f
            def __enter__(self):return self
            def __exit__(self,*a):return self._f.__exit__(*a)
            def write(self,data):raise OSError("simulated disk full")
        def fail_second(fd,mode,*a,**kw):
            calls["n"]+=1
            f=real_fdopen(fd,mode,*a,**kw)
            return FailingFile(f) if calls["n"]==2 else f
        with patch("fpl_bench.cli.os.fdopen",side_effect=fail_second):
            with self.assertRaises(OSError):
                write_all([(p1,{"ok":1}),(p2,{"ok":2})])
        self.assertFalse(p1.exists())
        self.assertFalse(p2.exists())
        # Dangling symlink rejected by write() without creating target.
        target=self.dir/"symlink-target.json"
        link=self.dir/"dangling.json"
        link.symlink_to(target)
        with self.assertRaises(OSError):
            write(link,{"ok":1})
        self.assertFalse(target.exists())

    def test_cli_suite_trace_symlink_and_asof_empty_visible_out(self):
        import subprocess,sys
        from fpl_bench.suite import submit
        suite_manifest=ROOT/"fixtures/suite/visible/manifest.json"
        policies=ROOT/"fixtures/suite/visible/policies.json"
        sub=self.write("sub.json",submit(suite_manifest,policies))
        # Symlink to existing dir rejected.
        real_dir=self.dir/"real-traces";real_dir.mkdir()
        link_dir=self.dir/"link-traces";link_dir.symlink_to(real_dir)
        proc=subprocess.run([sys.executable,"-m","fpl_bench","suite-trace",str(suite_manifest),str(sub),str(link_dir)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertEqual(list(real_dir.iterdir()),[])
        # Dangling symlink dir rejected.
        dangling_target=self.dir/"missing-traces"
        dangling_link=self.dir/"dangling-traces";dangling_link.symlink_to(dangling_target)
        proc=subprocess.run([sys.executable,"-m","fpl_bench","suite-trace",str(suite_manifest),str(sub),str(dangling_link)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertFalse(dangling_target.exists())
        # asof-select with --synthetic-visible-out "" must fail and not write receipt.
        asof_manifest=ROOT/"fixtures/asof/manifest.json"
        receipt=self.dir/"asof-receipt.json"
        proc=subprocess.run([sys.executable,"-m","fpl_bench","asof-select",str(asof_manifest),str(receipt),"--synthetic-visible-out",""],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertFalse(receipt.exists())

    def test_verifier_outcome_points_and_minutes_bounds(self):
        from copy import deepcopy
        from fpl_bench.verifier import validate_outcome
        doc=read(V);base=read(O)
        # Boundary values accepted.
        for pts,mins in ((1000,90),(-1000,90),(0,1000),(0,0)):
            o=deepcopy(base)
            o["scores"][0].update(points=pts,minutes=mins,appeared=mins>0 or pts!=0,carded=False)
            self.assertEqual(len(validate_outcome(doc,o)),len(base["scores"]))
        # Out-of-range or boolean values rejected.
        for bad in (
            {"points":1001,"minutes":90,"appeared":True,"carded":False},
            {"points":-1001,"minutes":90,"appeared":True,"carded":False},
            {"points":0,"minutes":1001,"appeared":True,"carded":False},
            {"points":0,"minutes":-1,"appeared":False,"carded":False},
            {"points":True,"minutes":90,"appeared":True,"carded":False},
            {"points":0,"minutes":False,"appeared":False,"carded":False},
        ):
            o=deepcopy(base);o["scores"][0].update(bad)
            with self.assertRaises(ValueError):validate_outcome(doc,o)

    def test_wave3_apply_validates_sold_price_and_strict_gameweek(self):
        _,rules,state,players=load_visible(V)
        transfer=action_from(read(A)["transfer"])
        sold_id=transfer.transfers[0][0]
        for bad_price in (True,False,0,-10,50.5):
            bad_players={**players,sold_id:replace(players[sold_id],price=bad_price)}
            with self.assertRaisesRegex(ValueError,"invalid player price"):
                apply(rules,state,bad_players,transfer)
        hold=action_from(read(A)["hold"])
        for bad_gw in (True,False,0,39,10.0,"10"):
            with self.assertRaisesRegex(ValueError,"invalid gameweek"):
                apply(rules,replace(state,gameweek=bad_gw),players,hold)

    def test_wave3_offer_candidate_names_count_cap_and_illegal_compaction(self):
        from fpl_bench.replay import MAX_OFFER_CANDIDATES
        base_action=read(A)["hold"]
        # Empty candidate name rejected.
        with self.assertRaises(ValueError):
            offer(V,self.write("empty-name.json",{"":base_action}))
        # Overlong candidate name rejected.
        with self.assertRaises(ValueError):
            offer(V,self.write("long-name.json",{"a"*101:base_action}))
        # Too many candidates rejected.
        too_many={f"c{i}":base_action for i in range(MAX_OFFER_CANDIDATES+1)}
        with self.assertRaises(ValueError):
            offer(V,self.write("many.json",too_many))
        # Oversized illegal action in offer is compacted.
        res=offer(V,self.write("huge-illegal.json",{"bad":{"junk":"x"*10000}}))
        self.assertFalse(res["candidates"]["bad"]["legal"])
        self.assertEqual(res["candidates"]["bad"]["action"]["_compacted"],"oversized_illegal_action")

    def test_wave3_cli_suite_trace_empty_and_existing_dir_and_atomic_write(self):
        import subprocess,sys
        from fpl_bench.cli import write
        from fpl_bench.suite import submit
        suite_manifest=ROOT/"fixtures/suite/visible/manifest.json"
        policies=ROOT/"fixtures/suite/visible/policies.json"
        sub=self.write("sub.json",submit(suite_manifest,policies))
        # Empty output directory rejected.
        proc=subprocess.run([sys.executable,"-m","fpl_bench","suite-trace",str(suite_manifest),str(sub),""],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        # Existing empty output directory rejected (must require fresh exist_ok=False).
        existing_dir=self.dir/"existing-empty"
        existing_dir.mkdir()
        proc=subprocess.run([sys.executable,"-m","fpl_bench","suite-trace",str(suite_manifest),str(sub),str(existing_dir)],capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertEqual(list(existing_dir.iterdir()),[])
        # Fresh output directory succeeds and leaves zero temp files.
        fresh_dir=self.dir/"fresh-traces"
        proc=subprocess.run([sys.executable,"-m","fpl_bench","suite-trace",str(suite_manifest),str(sub),str(fresh_dir)],capture_output=True,text=True,check=True)
        names=sorted(p.name for p in fresh_dir.iterdir())
        self.assertEqual(len(names),6)
        self.assertTrue(all(not n.startswith(".") for n in names))
        # Atomic write leaves zero temp files in parent directory.
        out_dir=self.dir/"atomic-check";out_dir.mkdir()
        write(out_dir/"res.json",{"ok":True})
        self.assertEqual([p.name for p in out_dir.iterdir()],["res.json"])
