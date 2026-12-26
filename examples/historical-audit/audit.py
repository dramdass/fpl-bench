"""Evaluate only archive metadata; this command never resolves source blobs."""
import json
from pathlib import Path
from fpl_bench.replay import read, time

def audit(manifest):
    if not isinstance(manifest,dict) or manifest.get("schema")!="fpl-historical-metadata-audit/v1":
        raise ValueError("unsupported manifest")
    if type(manifest.get("rights_cleared")) is not bool:
        raise ValueError("rights_cleared must be a boolean")
    cases=manifest.get("cases")
    if not isinstance(cases,list) or not (1<=len(cases)<=38):
        raise ValueError("invalid cases list")
    rows=[];seen_gws=set()
    for c in cases:
        if not isinstance(c,dict):
            raise ValueError("invalid case entry")
        gw=c.get("gameweek")
        if type(gw) is not int or not (1<=gw<=38) or gw in seen_gws:
            raise ValueError("invalid or duplicate gameweek")
        seen_gws.add(gw)
        snapshot=c.get("snapshot")
        outcome_meta=c.get("outcome")
        if not isinstance(snapshot,dict) or not isinstance(outcome_meta,dict):
            raise ValueError("invalid case metadata")
        limit=time(c.get("deadline"))
        snap=time(snapshot.get("last_commit_at"))
        outcome=time(outcome_meta.get("last_commit_at"))
        rows.append({"gameweek":gw,"nominal_snapshot_before_deadline":snap<limit,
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
