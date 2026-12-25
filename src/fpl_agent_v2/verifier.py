"""Offline outcome evaluator, deliberately independent of candidate creation."""
from dataclasses import asdict
from .replay import read, digest, time, load_visible, action_from
from .environment import apply, formation, require

def evaluate(visible, candidates, oracle):
    doc,rules,state,players=load_visible(visible)
    chosen=read(candidates); outcome=read(oracle)
    require(set(chosen)=={"schema","visible_sha256","candidates"} and chosen["schema"]=="fpl-candidates/v1" and chosen["visible_sha256"]==digest(doc),"candidate ancestry mismatch")
    require(set(outcome)=={"schema","synthetic","visible_sha256","resolved_at","scores"} and outcome["schema"]=="fpl-outcome/v1" and outcome["synthetic"] is True and outcome["visible_sha256"]==digest(doc),"oracle ancestry mismatch")
    require(time(outcome["resolved_at"])>time(doc["deadline"]),"outcome not postdeadline")
    scores={}
    for r in outcome["scores"]:
        require(set(r)=={"id","points","minutes"} and r["id"] not in scores and r["id"] in players and type(r["points"]) is int and type(r["minutes"]) is int and r["minutes"]>=0,"invalid/duplicate outcome")
        scores[r["id"]]=r
    require(set(scores)==set(players),"incomplete outcome coverage")
    reports={}
    for name,row in sorted(chosen["candidates"].items()):
        try:
            tr=apply(rules,state,players,action_from(row["action"]))
        except ValueError as e:
            require(row["legal"] is False,"candidate legality mismatch")
            reports[name]={"legal":False,"reason":str(e)}
            continue
        require(row["legal"] is True and type(row["hit"]) is int and row["hit"]==tr.hit and digest(row["next_state"])==digest(asdict(tr.state)),"candidate transition mismatch")
        a=tr.action
        # Keeper replacement is position-specific; outfield substitutions in
        # declared bench order must preserve formation. This slice only admits
        # outcomes where all starters played (fail closed on unresolved autosubs).
        require(all(scores[p]["minutes"]>0 for p in a.starters),"autosub/vice fallback not implemented in milestone")
        active=a.starters+a.bench if a.chip=="BB" else a.starters
        base=sum(scores[p]["points"] for p in active)
        extra=scores[a.captain]["points"]*(2 if a.chip=="TC" else 1)
        reports[name]={"legal":True,"base":base,"captain_extra":extra,"hit":tr.hit,"net":base+extra-tr.hit}
    return {"schema":"fpl-report/v1","synthetic":True,"visible_sha256":digest(doc),"candidates_sha256":digest(chosen),"outcome_sha256":digest(outcome),"results":reports}
