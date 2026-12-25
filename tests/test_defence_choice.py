import importlib.util
from datetime import date,timedelta
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location("defence_choice",Path(__file__).resolve().parents[1]/"examples/defence-choice/evaluate.py")
proxy=importlib.util.module_from_spec(spec);spec.loader.exec_module(proxy)

class DefenceProxyTests(unittest.TestCase):
    def test_same_day_results_do_not_change_choices(self):
        start=date(2025,2,1);rows=[]
        patterns={"A":[0,0,0,0,0],"B":[1,0,1,0,0],"C":[1,0,1,0,0]}
        for team,clean in patterns.items():
            for i,x in enumerate(clean):
                rows.append((start+timedelta(days=i),i+1,team,team+"-opponent-"+str(i),0,0 if x else 1))
        day=date(2025,3,1)
        # B plays twice in this deliberately adversarial toy fixture. Its
        # first same-day outcome cannot affect its second decision.
        low=rows+[(day,6,"A","B",1,0),(day,6,"B","C",0,0)]
        high=rows+[(day,6,"A","B",0,1),(day,6,"B","C",0,0)]
        a,b=proxy.evaluate(low),proxy.evaluate(high)
        self.assertEqual(a["held_out"]["matches"],2)
        self.assertEqual(a["held_out"]["policy_disagreements"],1)
        self.assertEqual(a["held_out"]["policy_disagreements"],b["held_out"]["policy_disagreements"])
    def test_missing_score_or_duplicate_fixture_rejects(self):
        m={"round":"Matchday 1","date":"2025-02-01","team1":"A","team2":"B","score":{"ft":[0,0]}}
        with self.assertRaisesRegex(ValueError,"duplicate"):
            proxy.parse({"matches":[m,m]})
        with self.assertRaisesRegex(ValueError,"missing/nonfinal"):
            proxy.parse({"matches":[{**m,"score":{}}]})
    def test_unmatched_cold_start_excluded_for_both(self):
        day=date(2025,3,1);rows=[]
        for team in ("A","B"):
            for i in range(5):
                rows.append((day-timedelta(days=10-i),i+1,team,team+"-opp-"+str(i),1,0))
        rows += [(day,6,"A","B",0,0),(day,6,"C","D",0,0)]
        report=proxy.evaluate(rows)
        self.assertEqual(report["matched_coverage"]["held_out"],{"total":2,"eligible":1,"missing":1})
        self.assertEqual(report["held_out"]["home_points"],4)
        self.assertEqual(report["held_out"]["prior_rate_points"],4)
    def test_local_candidate_trace_contains_no_target_outcome(self):
        import tempfile,json
        day=date(2025,3,1);rows=[]
        for team in ("A","B"):
            for i in range(5):
                rows.append((day-timedelta(days=10-i),i+1,team,team+"-opp-"+str(i),1,0))
        rows.append((day,6,"A","B",3,0))
        records=[];r=proxy.evaluate(rows,local_records=records)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"local"
            summary=proxy.write_local_evidence(path,records)
            self.assertEqual(summary["candidate_traces"],2)
            outcomes=json.loads((path/"verifier-outcomes.json").read_text())["outcomes"]
            traces=[json.loads(p.read_text()) for p in (path/"traces").glob("*.json")]
            self.assertEqual({proxy.canonical_digest(t) for t in traces},{o["trace_sha256"] for o in outcomes})
            self.assertTrue(all("target_goals" not in json.dumps(t) and "proxy_reward" not in json.dumps(t) for t in traces))
            self.assertTrue(all(o["target_goals"]==[3,0] for o in outcomes))
