"""Ex ante order specification independent of the next prices."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..market import keys_at
from ..models.pricing import intrinsic
from ..rules import ELM, D, lot, margin_per_unit
from .catalog import choose


def value(legs, spot):
    return sum(l.sign * intrinsic(spot, l.strike, l.right) for l in legs)


def bounds(legs):
    if not legs:
        raise ValueError("No position")
    knots = {0.0, *(l.strike for l in legs)}
    slope = sum(l.sign for l in legs if l.right == "CE")
    vals = [value(legs, s) for s in knots]
    return (min(vals) if slope >= 0 else -np.inf, max(vals) if slope <= 0 else np.inf)


def adverse(p, spot, sign, mult=1.0):
    if sign not in (-1, 1) or p <= 0 or spot <= 0:
        raise ValueError("Unusable bar")
    tick = D["tick"]
    wedge = max(D["slip_minimum_points"], D["slip_fraction"] * p + D["slip_spot"] * spot)
    # Rounded away from the trader. No negative sells.
    return round(float(p) + sign * tick * math.ceil(mult * wedge / tick - 1e-9), 8)


@dataclass(frozen=True, slots=True)
class Order:
    unit: int
    legs: tuple
    worst: float
    best: float
    lag_debit: float
    limit: float
    capacity: int
    nshort: int
    budget_loss: float
    long_cap: float
    funding: float
    lump: float
    prior_volume: int
    prior_oi_lots: float

    def lots(self, nav, frac):
        risk_lots = max(0, math.floor((nav * frac - self.lump) / (self.budget_loss * self.unit)))
        cash_lots = max(
            0, math.floor((nav * D["capacity_fraction"] - self.lump) / (self.funding * self.unit))
        )
        requested = min(risk_lots, cash_lots, D["max_lots"])
        qty = min(requested, self.capacity)
        status = (
            "sized"
            if qty
            else ("budget" if risk_lots == 0 else ("funding" if cash_lots == 0 else "liquidity"))
        )
        return qty, requested, status


def design_order(s, book, kind, variant="base"):
    if s.disputed:
        return None, "spot_disputed"
    wing = {"wide": 0.035, "narrow": 0.025}.get(variant, 0.03)
    legs = choose(book, s.spot, kind, wing)
    if not legs:
        return None, "broken_wing"
    unit = lot(s.symbol, s.cycle, s.date, s.expiry)
    bars = keys_at(book, legs)
    if any(b is None or not b.eligible(unit) for b in bars):
        return None, "lag_liquidity"
    if any(np.isfinite(b.file_lot) and b.file_lot != unit for b in bars):
        raise ValueError(f"Listing lot disagrees with rules for {s.symbol} {s.date} {s.expiry}")
    least_vol = int(min(b.volume for b in bars))
    oi_lots = min(b.oi for b in bars) / unit
    frac = 0.25 if variant == "tight_capacity" else 1.0
    cap = int(min(D["max_volume"] * least_vol * frac, D["max_oi"] * oi_lots * frac, D["max_lots"]))
    if cap < 1:
        return None, "lag_capacity"
    worst, best = bounds(legs)
    debit = sum(l.sign * b.close for l, b in zip(legs, bars))
    gross = sum(b.close for b in bars)
    if not np.isfinite(worst) or not worst < debit < best:
        return None, "lag_bounds"
    max_debit = debit + max(0.20 * gross, 0.0015 * s.spot)
    # Never accept a price worse than the maximum gross payoff.
    limit = min(best, max_debit)
    nshort = sum(l.sign < 0 for l in legs)
    nlong = len(legs) - nshort
    base_risk = max(0.05, limit - worst)
    ticket = D["per_leg_broker"] * (2 if variant == "double_fee" else 1)
    # Allow a price excursion and gross-leg levy. Approximation, not a guarantee.
    cost_buffer = 0.004 * gross + 0.00025 * s.spot * len(legs)
    ex_tax = (
        0.0016
        if s.date < pd.Timestamp("2019-09-01") and s.date >= pd.Timestamp("2008-06-01")
        else 0.00055
    )
    loss = base_risk + cost_buffer + ex_tax * s.spot * nlong
    if s.date < pd.Timestamp("2008-06-01"):
        loss += 0.0002 * s.spot * nshort
    long_cap = 1.5 * sum(b.close for b, l in zip(bars, legs) if l.sign > 0) + 0.005 * s.spot * nlong
    m = margin_per_unit(s.date, s.spot, nshort, loss, strict=variant == "strict_margin")
    # Assume an additional expiry buffer for affected contracts. Costs are monitored again daily.
    if s.expiry >= ELM:
        m += 0.02 * s.spot * nshort
    return Order(
        unit,
        legs,
        worst,
        best,
        debit,
        limit,
        cap,
        nshort,
        loss,
        long_cap,
        long_cap + m + cost_buffer,
        len(legs) * ticket * 2.4,
        least_vol,
        float(oi_lots),
    ), "ready"
