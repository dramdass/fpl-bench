"""Evaluate only archive metadata; this command never resolves source blobs."""
import json
from pathlib import Path
from fpl_bench.replay import read, time

def audit(manifest):
    if not isinstance(manifest,dict) or manifest.get("schema")!="fpl-historical-metadata-audit/v1":
        raise ValueError("unsupported manifest")
    rows=[]
    for c in manifest["cases"]:
        limit=time(c["deadline"])
        snap=time(c["snapshot"]["last_commit_at"])
        outcome=time(c["outcome"]["last_commit_at"])
        rows.append({"gameweek":c["gameweek"],"nominal_snapshot_before_deadline":snap<limit,
                     "nominal_lead_seconds":(limit-snap).total_seconds(),
                     "outcome_commit_after_deadline":outcome>limit,
                     "authenticated_availability":False,"verified_outcome_finality":False,"scoring_eligible":False})
    return {"schema":"fpl-historical-metadata-audit-report/v1","cases":len(rows),
            "nominal_predeadline_snapshots":sum(r["nominal_snapshot_before_deadline"] for r in rows),
            "nominal_postdeadline_outcome_files":sum(r["outcome_commit_after_deadline"] for r in rows),
            "rights_cleared":manifest["rights_cleared"],"scoring_eligible":0,"scores":None,"rows":rows}

if __name__=="__main__":
    p=Path(__file__).parent
    print(json.dumps(audit(read(p/"manifest.json")),indent=2,sort_keys=True,allow_nan=False))
