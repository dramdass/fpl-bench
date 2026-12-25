"""Evidence and candidate contract. Visible directory is the only candidate input."""
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from .environment import Rules, Player, Holding, State, Action, apply, require

def read(path):
    def unique(pairs):
        d={}
        for k,v in pairs:
            require(k not in d, "duplicate JSON key")
            d[k]=v
        return d
    return json.loads(Path(path).read_text(),object_pairs_hook=unique,parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite JSON")))

def digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def time(s):
    d=datetime.fromisoformat(s)
    require(d.tzinfo is not None,"timestamp must be timezone aware")
    return d

def load_visible(path):
    doc=read(path)
    require(set(doc)=={"schema","synthetic","deadline","evidence","rules","state","players"}, "visible fields not allowed")
    require(doc["schema"]=="fpl-visible/v1" and doc["synthetic"] is True,"unsupported fixture")
    cutoff=time(doc["deadline"])
    ev=doc["evidence"]
    require(type(ev) is list and len(ev)==3 and {e["kind"] for e in ev}=={"players","state","rules"},"missing or duplicate evidence")
    for e in ev:
        require(set(e)=={"kind","observed_at","sha256"} and time(e["observed_at"])<=cutoff,"future evidence or invalid record")
        require(e["sha256"]==digest(doc[e["kind"]]),"evidence digest mismatch")
    rules=Rules(**{**doc["rules"], **{k:tuple(tuple(p) for p in doc["rules"][k]) for k in ("quotas","minimum","maximum")},"chips":tuple(doc["rules"]["chips"])})
    players={}
    for row in doc["players"]:
        p=Player(**row)
        require(p.id not in players and type(p.price) is int and p.price>0,"duplicate or invalid player")
        players[p.id]=p
    s=doc["state"]
    require(set(s)=={"gameweek","bank","free_transfers","squad","chips"},"invalid state fields")
    state=State(s["gameweek"],s["bank"],s["free_transfers"],tuple(Holding(**h) for h in s["squad"]),tuple(s["chips"]))
    return doc,rules,state,players

def action_from(doc):
    require(isinstance(doc,dict) and set(doc)=={"transfers","starters","bench","captain","vice","chip"},"invalid action fields")
    identifier=lambda x:isinstance(x,str) and bool(x)
    require(isinstance(doc["transfers"],list) and all(isinstance(t,list) and len(t)==2 and all(identifier(x) for x in t) for t in doc["transfers"]),"invalid transfer shape")
    require(all(isinstance(doc[k],list) and all(identifier(x) for x in doc[k]) for k in ("starters","bench")),"invalid lineup shape")
    require(identifier(doc["captain"]) and identifier(doc["vice"]) and (doc["chip"] is None or identifier(doc["chip"])),"invalid captain/chip shape")
    return Action(tuple(tuple(t) for t in doc["transfers"]),tuple(doc["starters"]),tuple(doc["bench"]),doc["captain"],doc["vice"],doc["chip"])

def offer(visible_path, actions_path):
    doc,rules,state,players=load_visible(visible_path)
    candidates=read(actions_path)
    require(isinstance(candidates,dict) and candidates,"candidate actions required")
    rows={}
    for name,data in sorted(candidates.items()):
        try:
            tr=apply(rules,state,players,action_from(data))
            rows[name]={"legal":True,"action":data,"hit":tr.hit,"next_state":asdict(tr.state)}
        except ValueError as e:
            rows[name]={"legal":False,"action":data,"reason":str(e)}
    return {"schema":"fpl-candidates/v1","visible_sha256":digest(doc),"candidates":rows}
