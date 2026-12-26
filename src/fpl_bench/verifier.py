"""Offline outcome evaluator, deliberately independent of candidate creation."""
from dataclasses import asdict
from itertools import combinations
from .replay import read, digest, time, load_visible, parse_visible, action_from
from .environment import apply, formation, require

def participated(score):
    # FPL substitutes even zero-minute players with a card into the
    # participation definition; captaincy instead depends on minutes.
    return score["minutes"]>0 or score["carded"] or score["appeared"]

def select_lineup(action, players, rules, scores):
    """Choose the largest legal substitution set, then bench-priority order.

    Missing starters remain as zero-point slots if no legal replacement exists.
    GK replacement is independent of the outfield bench.
    """
    starters=list(action.starters)
    keeper=next(p for p in starters if players[p].pos=="GK")
    reserve=next(p for p in action.bench if players[p].pos=="GK")
    if not participated(scores[keeper]) and participated(scores[reserve]):
        starters[starters.index(keeper)]=reserve
    missing=[p for p in starters if players[p].pos!="GK" and not participated(scores[p])]
    bench=[p for p in action.bench if players[p].pos!="GK" and participated(scores[p])]
    # Enumerate at most three bench substitutions, not outcome points.
    for count in range(min(len(missing),len(bench)),-1,-1):
        for incoming in combinations(bench,count):
            for outgoing in combinations(missing,count):
                candidate=[p for p in starters if p not in outgoing]+list(incoming)
                if formation(candidate,players,rules):
                    return tuple(candidate)
    raise ValueError("no legal lineup")

def validate_candidate_row(rules, state, players, row):
    require(
        isinstance(row,dict)
        and type(row.get("legal")) is bool
        and set(row)==({"legal","action","hit","next_state"} if row["legal"] else {"legal","action","reason"}),
        "invalid candidate row",
    )
    try:
        tr=apply(rules,state,players,action_from(row["action"]))
    except ValueError as e:
        require(row["legal"] is False,"candidate legality mismatch")
        require(isinstance(row["reason"],str) and bool(row["reason"]),"invalid candidate reason")
        return None,str(e)
    require(row["legal"] is True,"candidate legality mismatch")
    try:
        state_match=isinstance(row["next_state"],dict) and digest(row["next_state"])==digest(asdict(tr.state))
    except (TypeError,ValueError):
        state_match=False
    require(type(row["hit"]) is int and row["hit"]==tr.hit and state_match,"candidate transition mismatch")
    return tr,None

def _validate_candidates_header(doc, chosen, *, allow_empty=True):
    require(isinstance(chosen,dict) and set(chosen)=={"schema","visible_sha256","candidates"} and chosen["schema"]=="fpl-candidates/v1" and chosen["visible_sha256"]==digest(doc),"candidate ancestry mismatch")
    candidates=chosen["candidates"]
    require(isinstance(candidates,dict) and (allow_empty or bool(candidates)),"invalid candidate map")
    require(all(isinstance(name,str) and bool(name) for name in candidates),"invalid candidate name")
    return candidates

def validate_candidates(visible, chosen, *, allow_empty=False):
    doc,rules,state,players=parse_visible(visible) if isinstance(visible,dict) else load_visible(visible)
    candidates=_validate_candidates_header(doc,chosen,allow_empty=allow_empty)
    for _,row in sorted(candidates.items()):
        validate_candidate_row(rules,state,players,row)
    return doc,chosen

def _validate_outcome_for(doc, players, outcome):
    require(isinstance(outcome,dict) and set(outcome)=={"schema","synthetic","visible_sha256","resolved_at","scores"} and outcome["schema"]=="fpl-outcome/v1" and outcome["synthetic"] is True and outcome["visible_sha256"]==digest(doc),"oracle ancestry mismatch")
    require(time(outcome["resolved_at"])>time(doc["deadline"]),"outcome not postdeadline")
    scores={}
    require(isinstance(outcome["scores"],list) and len(outcome["scores"])==len(players),"incomplete outcome coverage")
    for r in outcome["scores"]:
        require(isinstance(r,dict) and set(r)=={"id","points","minutes","appeared","carded"} and isinstance(r["id"],str) and r["id"] not in scores and r["id"] in players and type(r["points"]) is int and -1000<=r["points"]<=1000 and type(r["minutes"]) is int and 0<=r["minutes"]<=1000 and type(r["appeared"]) is bool and type(r["carded"]) is bool and (r["minutes"]==0 or r["appeared"]) and (r["points"]==0 or participated(r)),"invalid/duplicate outcome")
        scores[r["id"]]=r
    require(set(scores)==set(players),"incomplete outcome coverage")
    return scores

def validate_outcome(visible, outcome):
    doc,_,_,players=parse_visible(visible) if isinstance(visible,dict) else load_visible(visible)
    return _validate_outcome_for(doc,players,outcome)

def evaluate(visible, candidates, oracle):
    return evaluate_receipt(visible,read(candidates),read(oracle))

def evaluate_receipt(visible, chosen, outcome):
    doc,rules,state,players=parse_visible(visible) if isinstance(visible,dict) else load_visible(visible)
    candidates=_validate_candidates_header(doc,chosen,allow_empty=True)
    scores=_validate_outcome_for(doc,players,outcome)
    reports={}
    for name,row in sorted(candidates.items()):
        tr,reason=validate_candidate_row(rules,state,players,row)
        if tr is None:
            reports[name]={"legal":False,"reason":reason}
            continue
        a=tr.action
        active=a.starters+a.bench if a.chip=="BB" else select_lineup(a,players,rules,scores)
        base=sum(scores[p]["points"] for p in active)
        captain=a.captain if scores[a.captain]["minutes"]>0 else a.vice if scores[a.vice]["minutes"]>0 else None
        extra=scores[captain]["points"]*(2 if a.chip=="TC" else 1) if captain else 0
        reports[name]={"legal":True,"base":base,"captain_extra":extra,"captain":captain,
                       "scoring_lineup":list(active),"autosub_in":[p for p in active if p not in a.starters] if a.chip!="BB" else [],
                       "hit":tr.hit,"net":base+extra-tr.hit}
    return {"schema":"fpl-report/v1","synthetic":True,"visible_sha256":digest(doc),"candidates_sha256":digest(chosen),"outcome_sha256":digest(outcome),"results":reports}
