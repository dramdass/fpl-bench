import json, tempfile, unittest, shutil
from pathlib import Path
from dataclasses import replace
from fpl_agent_v2.replay import load_visible,offer,digest,read,action_from
from fpl_agent_v2.environment import apply,sell
from fpl_agent_v2.verifier import evaluate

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
    def test_chip_point_accounting_and_unimplemented_absence(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            a=read(A)["hold"]
            (p/"actions.json").write_text(json.dumps({"normal":a,"tc":{**a,"chip":"TC"},"bb":{**a,"chip":"BB"}}))
            (p/"c.json").write_text(json.dumps(offer(V,p/"actions.json")))
            r=evaluate(V,p/"c.json",O)["results"]
            self.assertEqual(r["tc"]["net"]-r["normal"]["net"],3)
            self.assertEqual(r["bb"]["net"]-r["normal"]["net"],8)
            o=read(O);o["scores"][0]["minutes"]=0
            (p/"o.json").write_text(json.dumps(o))
            with self.assertRaisesRegex(ValueError,"autosub"):evaluate(V,p/"c.json",p/"o.json")
