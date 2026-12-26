"""Local provenance receipt and synthetic-only visible materialization.

Availability timestamps are asserted by the caller, not authenticated by hashes.
No network fetch, real data redistribution or outcome scoring.
"""
from collections import Counter,defaultdict
import os
from pathlib import Path
import re
from .environment import require
from .replay import (
    digest,
    parse_visible,
    read_with_sha256,
    time,
    validate_players,
    validate_rules,
    validate_state,
)
from .suite import asset

KINDS={"players","state","rules"}

def select(manifest_path,*,materialize=False):
    path=Path(manifest_path)
    require(bool(path.name) and path.name not in (".",".."),"invalid manifest path")
    try:
        dir_fd=os.open(path.parent,os.O_RDONLY|getattr(os,"O_DIRECTORY",0))
    except OSError as e:
        raise ValueError("unreadable or non-directory manifest parent") from e
    try:
        m,_=read_with_sha256(path.name,dir_fd=dir_fd)
        require(isinstance(m,dict) and set(m)=={"schema","synthetic","season","gameweek","deadline","records"} and m["schema"]=="fpl-asof/v1" and type(m["synthetic"]) is bool,"invalid as-of manifest")
        require(isinstance(m["season"],str) and m["season"] and type(m["gameweek"]) is int and 1<=m["gameweek"]<=38,"invalid season/gameweek")
        require(not materialize or m["synthetic"],"real data audit-only; scoring not certified")
        cutoff=time(m["deadline"])
        require(isinstance(m["records"],list) and 1<=len(m["records"])<=512,"invalid record count")
        ids=set(); eligible=defaultdict(list); skipped=Counter()
        for r in m["records"]:
            fields={"id","kind","season","gameweek","observed_at","available_at","source_revision","file","sha256"}
            require(isinstance(r,dict) and set(r)==fields and all(isinstance(r[k],str) and 0<len(r[k])<=256 for k in fields-{"gameweek"}) and type(r["gameweek"]) is int,"invalid evidence record")
            require(r["id"] not in ids and r["kind"] in KINDS and re.fullmatch(r"[a-f0-9]{64}",r["sha256"]),"duplicate or invalid evidence record")
            ids.add(r["id"])
            observed,available=time(r["observed_at"]),time(r["available_at"])
            require(observed<=available,"availability precedes observation")
            # Reject cross-season/GW and out-of-cutoff metadata before touching
            # payload bytes (even if paths are missing or invalid).
            if (r["season"],r["gameweek"])!=(m["season"],m["gameweek"]):
                skipped["wrong_context"]+=1;continue
            if available>=cutoff:
                skipped["not_predeadline"]+=1;continue
            eligible[r["kind"]].append((observed,available,r))
        chosen={};values={};parsed={}
        for kind in sorted(KINDS):
            candidates=eligible[kind]
            if not candidates:continue
            rank=max((obs,avail) for obs,avail,_ in candidates)
            winners=[r for obs,avail,r in candidates if (obs,avail)==rank]
            require(len({r["sha256"] for r in winners})==1,"conflicting evidence at same observation/availability")
            r=min(winners,key=lambda r:r["id"])
            target=asset(path.parent,r["file"])
            value,raw_hash=read_with_sha256(target.name,dir_fd=dir_fd)
            require(raw_hash==r["sha256"],"selected evidence bytes changed")
            # Validate core structural schemas and reject forbidden/extra fields
            # (e.g. post-deadline outcomes/scores) even in audit-only mode.
            if kind=="rules":
                require(isinstance(value,dict) and type(value.get("season")) is str and value["season"]==m["season"],"rules season mismatch")
                parsed["rules"]=validate_rules(value)
            elif kind=="players":
                parsed["players"]=validate_players(value)
                value=sorted(value,key=lambda p:p["id"])
            elif kind=="state":
                require(isinstance(value,dict) and type(value.get("gameweek")) is int and value["gameweek"]==m["gameweek"],"state gameweek mismatch")
                parsed["state"]=validate_state(value,rules=parsed.get("rules"),players=parsed.get("players"))
                value={**value,"squad":sorted(value["squad"],key=lambda h:h["id"]),"chips":sorted(value["chips"])}
            chosen[kind]={"id":r["id"],"observed_at":r["observed_at"],"available_at":r["available_at"],"source_revision":r["source_revision"],
                          "raw_sha256":raw_hash,"normalized_sha256":digest(value)}
            values[kind]=value
    finally:
        os.close(dir_fd)
    missing=sorted(KINDS-set(chosen))
    receipt={"schema":"fpl-asof-receipt/v1","synthetic":m["synthetic"],"manifest_sha256":digest(m),"season":m["season"],"gameweek":m["gameweek"],"deadline":m["deadline"],
             "status":"missing_evidence" if missing else "selected","missing":missing,"skipped":dict(sorted(skipped.items())),"eligible_records":sum(len(v) for v in eligible.values()),"selected":chosen}
    visible=None
    if materialize:
        require(not missing,"cannot materialize missing evidence")
        visible={"schema":"fpl-visible/v1","synthetic":True,"deadline":m["deadline"],**values,
                 "evidence":[{"kind":k,"observed_at":r["observed_at"],"available_at":r["available_at"],"sha256":r["normalized_sha256"]} for k,r in chosen.items()]}
        parse_visible(visible)
        receipt["visible_sha256"]=digest(visible)
    return receipt,visible
