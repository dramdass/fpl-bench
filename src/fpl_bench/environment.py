"""Pure decision transition. No oracle, network, or strategy dependencies."""
from dataclasses import dataclass, replace
from collections import Counter
from datetime import datetime
from typing import Literal

Position = Literal["GK", "DEF", "MID", "FWD"]
Chip = Literal["TC", "BB"]

@dataclass(frozen=True)
class Rules:
    season: str
    quotas: tuple[tuple[str,int], ...]
    minimum: tuple[tuple[str,int], ...]
    maximum: tuple[tuple[str,int], ...]
    max_club: int
    starters: int
    transfer_hit: int
    free_transfer_cap: int
    chips: tuple[str, ...]
    chip_reset_after: int | None = None

@dataclass(frozen=True)
class Player:
    id: str
    club: str
    pos: Position
    price: int

@dataclass(frozen=True)
class Holding:
    id: str
    purchase: int

@dataclass(frozen=True)
class State:
    gameweek: int
    bank: int
    free_transfers: int
    squad: tuple[Holding, ...]
    chips: tuple[str, ...]

@dataclass(frozen=True)
class Action:
    transfers: tuple[tuple[str,str], ...]
    starters: tuple[str, ...]
    bench: tuple[str, ...]
    captain: str
    vice: str
    chip: Chip | None = None

@dataclass(frozen=True)
class Transition:
    state: State
    action: Action
    hit: int

def require(condition, message):
    if not condition:
        raise ValueError(message)

def formation(ids, players, rules):
    count = Counter(players[p].pos for p in ids)
    return all(n <= count[k] <= dict(rules.maximum)[k] for k,n in rules.minimum)

def validate_squad(squad, players, rules):
    ids = tuple(h.id for h in squad)
    require(len(ids)==len(set(ids))==sum(dict(rules.quotas).values()), "invalid squad size/duplicates")
    require(all(p in players for p in ids), "unknown player")
    require(Counter(players[p].pos for p in ids)==Counter(dict(rules.quotas)), "position quota")
    require(max(Counter(players[p].club for p in ids).values())<=rules.max_club, "club cap")
    require(all(type(h.purchase) is int and h.purchase>0 for h in squad), "invalid purchase value")

def sell(purchase, price):
    return price if price<=purchase else purchase+(price-purchase)//2

def apply(rules, state, players, action):
    require(type(state.gameweek) is int and 1<=state.gameweek<=38, "invalid gameweek")
    require(len(state.chips)==len(set(state.chips)) and set(state.chips)<=set(rules.chips), "invalid chip inventory")
    validate_squad(state.squad, players, rules)
    require(type(state.bank) is int and state.bank>=0, "invalid bank")
    require(type(state.free_transfers) is int and 0<=state.free_transfers<=rules.free_transfer_cap, "invalid free transfers")
    require(action.chip is None or action.chip in rules.chips and action.chip in state.chips, "chip unavailable or unsupported")
    old = {h.id:h for h in state.squad}
    outs, ins = zip(*action.transfers) if action.transfers else ((),())
    require(len(outs)==len(set(outs)) and len(ins)==len(set(ins)), "duplicate transfer")
    require(set(outs)<=old.keys() and not set(ins)&old.keys() and set(ins)<=players.keys(), "invalid transfer ownership")
    require(all(type(players[p].price) is int and players[p].price>0 for p in outs+ins), "invalid player price")
    bank = state.bank+sum(sell(old[p].purchase,players[p].price) for p in outs)-sum(players[p].price for p in ins)
    require(bank>=0, "insufficient funds")
    squad = tuple(h for h in state.squad if h.id not in outs)+tuple(Holding(p,players[p].price) for p in ins)
    validate_squad(squad,players,rules)
    ids={h.id for h in squad}
    require(len(action.starters)==rules.starters and len(action.starters)+len(action.bench)==len(ids)
            and set(action.starters+action.bench)==ids, "lineup must partition squad")
    require(formation(action.starters,players,rules), "invalid formation")
    require(action.captain in action.starters and action.vice in action.starters and action.captain!=action.vice,"invalid captain/vice")
    # Only normal, TC, BB modelled. Wildcard/free hit deliberately rejected.
    hit=max(0,len(outs)-state.free_transfers)*rules.transfer_hit
    remaining=tuple(c for c in state.chips if c!=action.chip)
    # The unused first-period chip inventory expires; the new period receives
    # a fresh supported set, not a stack of unused plus new chips.
    if rules.chip_reset_after is not None and state.gameweek==rules.chip_reset_after:
        remaining=rules.chips
    nxt=State(state.gameweek+1, bank, min(rules.free_transfer_cap,max(0,state.free_transfers-len(outs))+1),
              squad, remaining)
    return Transition(nxt, action, hit)
