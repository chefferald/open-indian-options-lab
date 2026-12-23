"""Fixed specifications. The signal clock is independent of fills."""

from __future__ import annotations

from math import isfinite

from ..market import Leg, closest
from ..rules import D


def shape(name, s):
    """No data fitting. None means abstain."""
    rich = s.iv > D["premium_ratio"] * s.ewma
    cheap = s.iv * D["premium_ratio"] < s.ewma
    if name in ("trend", "cross_trend"):
        if not isfinite(s.trend) or (name == "cross_trend" and not s.trend * s.banktrend > 0):
            return None
        return "bull_call" if s.trend > 0 else "bear_put"
    if name == "reversal":
        return ("bull_call" if s.move5 < 0 else "bear_put") if isfinite(s.move5) else None
    if name == "iv_switch":
        return "iron_fly" if rich else ("long_straddle" if cheap else None)
    if name == "logic_debit":
        return ("bull_call" if s.logit > 0.5 else "bear_put") if isfinite(s.logit) else None
    conditions = {
        "rich_fly": (rich, "iron_fly"),
        "vrp_put": (rich, "put_credit"),
        "cheap_straddle": (cheap, "long_straddle"),
        "term_fly": (s.term > D["term_gap"], "iron_fly"),
        "skew_put": (s.skew > D["skew_gap"], "put_credit"),
        "har_fly": (s.iv > D["premium_ratio"] * s.har, "iron_fly"),
        "crash_rebound": (s.move5 < -0.04, "bull_call"),
        "event_straddle": (s.date.month == 2, "long_straddle"),
    }
    if name in conditions:
        trade, pos = conditions[name]
        return pos if trade else None
    return name


def spec(name, wing=0.03, otm=0.02):
    put = [("PE", -otm, -1), ("PE", -otm - wing, 1)]
    call = [("CE", otm, -1), ("CE", otm + wing, 1)]
    atm = [("CE", 0, 1), ("PE", 0, 1)]
    fly = [("PE", -wing, 1), ("CE", wing, 1), ("PE", 0, -1), ("CE", 0, -1)]
    return {
        "put_credit": put,
        "call_credit": call,
        "iron_fly": fly,
        "condor": put + call,
        "bull_call": [("CE", 0, 1), ("CE", wing, -1)],
        "bear_put": [("PE", 0, 1), ("PE", -wing, -1)],
        "long_call": [atm[0]],
        "long_put": [atm[1]],
        "tail_put": [("PE", -0.05, 1)],
        "long_straddle": atm,
        "reverse_condor": [(r, o, -w) for r, o, w in put + call],
        "put_spread_hedge": [(r, o, -w) for r, o, w in put],
    }[name]


def choose(book, spot, name, wing=0.03):
    legs = []
    for r, o, w in spec(name, wing, D["otm"]):
        k = closest(book, r, spot * (1 + o))
        if k is None:
            return ()
        legs.append(Leg(r, float(k), w))
    if len({(l.right, l.strike) for l in legs}) < len(legs):
        return ()
    if name in ["iron_fly", "long_straddle"]:
        p = next(l for l in legs if l.right == "PE" and (name == "long_straddle" or l.sign < 0))
        c = next(l for l in legs if l.right == "CE" and (name == "long_straddle" or l.sign < 0))
        if p.strike != c.strike:
            return ()
    if name in ["condor", "reverse_condor"]:
        if max(l.strike for l in legs if l.right == "PE") >= min(
            l.strike for l in legs if l.right == "CE"
        ):
            return ()
    # Always record long wings first for cash feasibility.
    return tuple(sorted(legs, key=lambda l: (-l.sign, l.right, l.strike)))
