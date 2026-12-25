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
