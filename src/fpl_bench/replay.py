"""Evidence and candidate contract. Visible directory is the only candidate input."""
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
import math
import stat
import os
from pathlib import Path
from .environment import Rules, Player, Holding, State, Action, apply, require, validate_squad

MAX_JSON_BYTES = 2 * 1024 * 1024

def read(path):
    return read_with_sha256(path)[0]

def load_json_bytes(data):
    def unique(pairs):
        d={}
        for k,v in pairs:
            require(k not in d, "duplicate JSON key")
            d[k]=v
        return d
    def finite(s):
        v=float(s)
        require(math.isfinite(v),"nonfinite JSON")
        return v
    require(len(data)<=MAX_JSON_BYTES,"JSON exceeds byte limit")
    try:
        result=json.loads(data,object_pairs_hook=unique,parse_float=finite,parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
        stack=[(result,0)];nodes=0
        while stack:
            x,depth=stack.pop();nodes+=1
            require(depth<=64 and nodes<=100000,"JSON exceeds nesting/node limit")
            if isinstance(x,dict):stack.extend((v,depth+1) for v in x.values())
            elif isinstance(x,list):stack.extend((v,depth+1) for v in x)
        return result
    except (UnicodeError,RecursionError) as e:
        raise ValueError("unreadable, non-regular or deeply nested JSON") from e

def read_with_sha256(path):
    # Read a bounded regular file exactly once. O_NOFOLLOW closes final
    # component symlink swaps on supported POSIX filesystems.
    try:
        fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
        try:
            require(stat.S_ISREG(os.fstat(fd).st_mode),"expected regular JSON file")
        except BaseException:
            os.close(fd)
            raise
        with os.fdopen(fd,"rb") as f:
            data=f.read(MAX_JSON_BYTES+1)
        return load_json_bytes(data),sha256(data).hexdigest()
    except OSError as e:
        raise ValueError("unreadable, non-regular or deeply nested JSON") from e

def digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def time(s):
    require(isinstance(s,str),"timestamp must be a string")
    d=datetime.fromisoformat(s)
    require(d.tzinfo is not None,"timestamp must be timezone aware")
    return d

def load_visible(path):
    return parse_visible(read(path))

def parse_visible(doc):
    require(isinstance(doc,dict) and set(doc)=={"schema","synthetic","deadline","evidence","rules","state","players"}, "visible fields not allowed")
    require(doc["schema"]=="fpl-visible/v1" and doc["synthetic"] is True,"unsupported fixture")
    cutoff=time(doc["deadline"])
    ev=doc["evidence"]
    require(type(ev) is list and len(ev)==3 and all(isinstance(e,dict) and {"kind","observed_at","sha256"}<=set(e)<={"kind","observed_at","available_at","sha256"} and isinstance(e["kind"],str) for e in ev) and {e["kind"] for e in ev}=={"players","state","rules"},"missing or duplicate evidence")
    for e in ev:
        observed=time(e["observed_at"])
        available=time(e.get("available_at",e["observed_at"]))
        require(observed<=available<cutoff,"future evidence or at deadline or invalid record")
        require(e["sha256"]==digest(doc[e["kind"]]),"evidence digest mismatch")
    raw=doc["rules"]
    required={"season","quotas","minimum","maximum","max_club","starters","transfer_hit","free_transfer_cap","chips"}
    require(isinstance(raw,dict) and required<=set(raw)<=required|{"chip_reset_after"},"invalid rule fields")
    reset=raw.get("chip_reset_after")
    require(reset is None or (type(reset) is int and 1<=reset<38),"invalid chip reset boundary")
    positions={"GK","DEF","MID","FWD"}
    for k in ("quotas","minimum","maximum"):
        rows=raw[k]
        require(isinstance(rows,list) and len(rows)==4 and all(isinstance(r,list) and len(r)==2 and isinstance(r[0],str) and type(r[1]) is int and 0<=r[1]<=15 for r in rows) and {r[0] for r in rows}==positions,"invalid position rules")
    require(isinstance(raw["season"],str) and raw["season"] and all(type(raw[k]) is int for k in ("max_club","starters","transfer_hit","free_transfer_cap")) and 1<=raw["max_club"]<=15 and raw["starters"]==11 and 0<=raw["transfer_hit"]<=20 and 1<=raw["free_transfer_cap"]<=15,"invalid scalar rules")
    require(dict(raw["quotas"])=={"GK":2,"DEF":5,"MID":5,"FWD":3} and dict(raw["minimum"])=={"GK":1,"DEF":3,"MID":2,"FWD":1} and dict(raw["maximum"])=={"GK":1,"DEF":5,"MID":5,"FWD":3},"unsupported formation rules")
    require(isinstance(raw["chips"],list) and all(isinstance(c,str) and c in ("TC","BB") for c in raw["chips"]) and len(set(raw["chips"]))==len(raw["chips"]),"invalid supported chips")
    rules=Rules(**{**raw, **{k:tuple(tuple(p) for p in raw[k]) for k in ("quotas","minimum","maximum")},"chips":tuple(raw["chips"])})
    players={}
    require(isinstance(doc["players"],list) and 15<=len(doc["players"])<=1000,"invalid player list")
    for row in doc["players"]:
        require(isinstance(row,dict) and set(row)=={"id","club","pos","price"} and all(isinstance(row[k],str) and 0<len(row[k])<=100 for k in ("id","club","pos")) and row["pos"] in positions,"invalid player fields")
        p=Player(**row)
        require(p.id not in players and type(p.price) is int and 0<p.price<=10000,"duplicate or invalid player")
        players[p.id]=p
    s=doc["state"]
    require(isinstance(s,dict) and set(s)=={"gameweek","bank","free_transfers","squad","chips"},"invalid state fields")
    require(all(type(s[k]) is int for k in ("gameweek","bank","free_transfers")) and 1<=s["gameweek"]<=38 and 0<=s["bank"]<=10000 and 0<=s["free_transfers"]<=rules.free_transfer_cap,"invalid state values")
    require(isinstance(s["squad"],list) and len(s["squad"])==15 and all(isinstance(h,dict) and set(h)=={"id","purchase"} and isinstance(h["id"],str) and type(h["purchase"]) is int and 0<h["purchase"]<=10000 for h in s["squad"]),"invalid holdings")
    require(isinstance(s["chips"],list) and all(isinstance(c,str) and c in rules.chips for c in s["chips"]) and len(set(s["chips"]))==len(s["chips"]),"invalid chip inventory")
    state=State(s["gameweek"],s["bank"],s["free_transfers"],tuple(Holding(**h) for h in s["squad"]),tuple(s["chips"]))
    validate_squad(state.squad,players,rules)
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
