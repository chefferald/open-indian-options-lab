"""Simulated lifecycle of an order. Underlying, contract and bar records are observed.
Fill side, synchrony, liquidity and fees are models. No historical bid/ask inference.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .market import Signal, keys_at
from .models.pricing import intrinsic
from .rules import D, charges, label_at, lot, margin_per_unit, realized_expiry
from .strategies.catalog import shape
from .strategies.orders import Order, adverse, design_order


@dataclass(slots=True)
class Schedule:
    date: pd.Timestamp
    s: Signal | None
    kind: str
    status: str
    order: Order | None = None
    match: object = None


@dataclass(slots=True)
class Fill:
    date: pd.Timestamp
    action: str
    prices: tuple
    refs: tuple
    fees: tuple
    gross: float
    slippage: float
    variable: float
    fixed: float
    stt: float
    dne_bound: float = 0.0


@dataclass(slots=True)
class Path:
    entry: Fill
    exit: Fill
    dates: pd.DatetimeIndex
    # Incremental cumulative value since before entry, per index unit except lump.
    pnl: np.ndarray
    lump: np.ndarray
    margin: np.ndarray
    missing: np.ndarray
    raw_mark: np.ndarray
    retries: int
    held_extreme: int
    realised_expiry: pd.Timestamp
    entry_volume: float
    prices_open: tuple
    entry_margin: float

    def trade_pnl(self, units):
        return self.pnl[-1] * units - self.lump[-1]


def planned(day, s, chain, strategy, variant):
    if s is None:
        return Schedule(day, s, "", "no_chain")
    kind = shape(strategy, s)
    if kind is None:
        return Schedule(day, s, "", "gate_off")
    o, status = design_order(s, chain.book(day, s.expiry), kind, variant)
    return Schedule(day, s, kind, status, o)


def make_fill(date, action, order, ref, spot, variant="base", override=None):
    """Model a contemporaneous basket from references observed on this session."""
    if action not in ("entry", "exercise", "liquidate") or not order.legs:
        raise ValueError("Bad fill action")
    if len(ref) != len(order.legs) or (override is not None and len(override) != len(order.legs)):
        raise ValueError("Missing leg price")
    if not np.isfinite(ref).all() or min(ref) < 0 or (action != "exercise" and min(ref) <= 0):
        raise ValueError("Invalid reference")
    inside = action == "entry"
    expires = action == "exercise"
    signs = [l.sign * (1 if inside else -1) for l in order.legs]
    mult = {"zero_slip": 0.0, "double_slip": 2.0, "quad_slip": 4.0}.get(variant, 1.0)
    if variant == "stressed_exit" and not inside:
        mult = 4.0
    px = (
        tuple(override)
        if override is not None
        else tuple(ref)
        if expires
        else tuple(adverse(p, spot, w, mult) for p, w in zip(ref, signs))
    )
    if not all(math.isfinite(p) and (p >= 0 if expires else p > 0) for p in px):
        return None
    ticket = D["per_leg_broker"] * (2 if variant == "double_fee" else 1)
    fees = tuple(
        charges(
            date,
            (-w if expires else w),
            p,
            l.strike,
            expiry=expires,
            spot=spot,
            ticket=ticket,
            modern=variant == "current_tax",
        )
        for p, w, l in zip(px, signs, order.legs)
    )
    slip = sum(w * (p - r) for w, p, r in zip(signs, px, ref))
    gross = -sum(w * p for w, p in zip(signs, px))
    dne = 0.0
    if expires and pd.Timestamp("2017-08-31") <= date <= pd.Timestamp("2019-08-31"):
        dne = sum(max(0.0, f.stt - p) for l, p, f in zip(order.legs, px, fees) if l.sign > 0)
    return Fill(
        date,
        action,
        px,
        tuple(ref),
        fees,
        gross,
        slip,
        sum(f.variable for f in fees),
        sum(f.fixed for f in fees),
        sum(f.stt for f in fees),
        dne,
    )


def entry_ok(o, fill):
    if fill is None:
        return "nonpositive_fill"
    debit = -fill.gross
    raw = sum(l.sign * p for l, p in zip(o.legs, fill.refs))
    if not o.worst < raw < o.best:
        return "entry_bounds"
    if not o.worst < debit < o.best or debit > o.limit + 1e-8:
        return "limit"
    if sum(p for p, l in zip(fill.prices, o.legs) if l.sign > 0) > o.long_cap:
        return "prefund_limit"
    return "filled"


class Tape:
    """Holds only one partition. Ledger operations do not see other accounts."""

    def __init__(self, chain, z, dates):
        self.chain = chain
        self.sym = chain.symbol
        self.z = z
        self.dates = dates
        self.week = dates[dates.weekday < 5]
        self.spot = z[self.sym].to_dict()
        self.cache = {}
        self.index = {d: i for i, d in enumerate(dates)}

    def next_trade(self, d, delay=1):
        i = self.week.searchsorted(d, side="right") + delay - 1
        return self.week[i] if i < len(self.week) else None

    def path(self, p, variant, *, forced=None, override=None, intraday_spot=None):
        """Evaluate a preselected single basket. Sizing never uses this result."""
        v = variant
        s, o = p.s, p.order
        j = self.next_trade(p.date, 2 if v == "delay" else 1)
        if j is None or j >= s.expiry:
            return None, "horizon"
        label = label_at(self.sym, s.expiry, j)
        if lot(self.sym, s.cycle, j, label) != o.unit:
            return None, "lot_changed"
        bars = keys_at(self.chain.book(j, label), o.legs)
        if override is None:
            if any(
                b is None
                or (
                    not (np.isfinite(b.open) and b.open > 0 and b.volume > 0)
                    if v == "open"
                    else not b.traded
                )
                for b in bars
            ):
                return None, "unobserved_entry"
        elif any(b is None for b in bars):
            return None, "missing_key"
        if any(np.isfinite(b.file_lot) and b.file_lot != o.unit for b in bars):
            raise ValueError("File/lot mismatch")
        prices = tuple(float(b.open if v == "open" else b.close) for b in bars)
        st = self.z.at[j, self.sym + "_open"] if v == "open" else self.spot[j]
        if override is not None:
            if intraday_spot is None or len(override) != len(o.legs):
                raise ValueError("Need clock-aligned inputs")
            st = intraday_spot
            prices = tuple(override)
        if not np.isfinite(st) or st <= 0:
            return None, "no_reference"
        fill = make_fill(j, "entry", o, prices, st, v)
        status = entry_ok(o, fill)
        if status != "filled":
            return None, status
        exp = realized_expiry(self.sym, s.expiry)
        if exp not in self.index or exp <= j:
            raise ValueError(
                f"Unresolved settlement after entry {self.sym} {j} {s.expiry} {exp}. Stop, do not drop."
            )
        if v == "week_hold":
            target = self.next_trade(j, 5) or exp
        elif v == "early":
            target = s.expiry - pd.Timedelta(days=3)
        elif v == "stressed_exit":
            target = s.expiry - pd.Timedelta(days=2)
        elif forced is not None:
            target = forced
        else:
            target = exp
        exit_fill = None
        i0 = self.index[j]
        i1 = self.index[exp]
        dates = self.dates[i0 : i1 + 1]
        pnl = []
        fixed = []
        margins = []
        missing = []
        marks = []
        attempts = 0
        for date in dates:
            spot = self.spot[date]
            if not np.isfinite(spot):
                raise ValueError("No close for live position")
            is_exp = date == exp
            # Margin computed on last available close for the expiry add-on.
            mspot = self.spot[self.dates[self.index[date] - 1]] if is_exp else spot
            m = margin_per_unit(
                date, mspot, o.nshort, o.budget_loss, expiry_day=is_exp, strict=v == "strict_margin"
            )
            margins.append(m)
            if is_exp:
                refs = tuple(intrinsic(spot, l.strike, l.right) for l in o.legs)
                exit_fill = make_fill(date, "exercise", o, refs, spot, v)
                gross = exit_fill.gross
                miss = False
            else:
                bk = self.chain.book(date, label_at(self.sym, s.expiry, date))
                cur = keys_at(bk, o.legs)
                miss = any(bar is None or not bar.traded for bar in cur)
                gross = np.nan
                if not miss:
                    ref = tuple(float(b.close) for b in cur)
                    gross = sum(l.sign * x for l, x in zip(o.legs, ref))
                    # Discounting can put negative composites slightly above zero.
                    miss = not (o.worst - 0.05 <= gross <= o.best + 0.05)
                if date >= target and date > j and date.weekday() < 5:
                    if not miss:
                        exit_fill = make_fill(date, "liquidate", o, ref, spot, v)
                    if exit_fill is None:
                        attempts += 1
            marks.append(gross if not miss else np.nan)
            missing.append(miss)
            if exit_fill is not None:
                pnl.append(fill.gross - fill.variable + exit_fill.gross - exit_fill.variable)
                fixed.append(fill.fixed + exit_fill.fixed)
                break
            # An explicitly conservative valuation flag, never an executable replacement price.
            pnl.append(fill.gross - fill.variable + (o.worst if miss else gross))
            fixed.append(fill.fixed)
        if exit_fill is None:
            raise RuntimeError("Position unresolved")
        held_extreme = int(exp != s.expiry)
        return Path(
            fill,
            exit_fill,
            dates[: len(pnl)],
            np.array(pnl),
            np.array(fixed),
            np.array(margins),
            np.array(missing),
            np.array(marks),
            attempts,
            held_extreme,
            exp,
            min(b.volume for b in bars),
            tuple(float(b.open) for b in bars),
            margin_per_unit(j, st, o.nshort, o.budget_loss, strict=v == "strict_margin"),
        ), "filled"

    def match(self, day, s, strategy, variant):
        p = planned(day, s, self.chain, strategy, variant)
        if p.order is None:
            return p
        v = (
            "base"
            if variant
            in (
                "loss_brake",
                "full_carry",
                "half_carry",
                "reduced_fills",
                "signal_late",
                "margin_call",
            )
            else variant
        )
        key = (day, s.expiry, p.kind, v, p.order)
        if key not in self.cache:
            self.cache[key] = self.path(p, v)
        p.match, p.status = self.cache[key]
        return p
