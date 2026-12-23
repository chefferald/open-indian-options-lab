"""Versioned contract and cash charge rules. All fractions are dimensionless.

Standalone imports use fictitious teaching schedules. For historical studies
start a new process using the CLI and supply the complete local input bundle.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from functools import lru_cache

import numpy as np
import pandas as pd

from .schedules import read_tables
from .shared import DATA, END, PACKAGE

D = json.loads((PACKAGE / "design.json").read_text())
TABLES = read_tables(DATA)
LOT = TABLES["lots"]
COST = TABLES["fees"]
CHANGES = TABLES["expiry_relabels"]
HOL = TABLES["legacy_adjustments"]
ELM = pd.Timestamp("2024-11-20")
SPAN_CHANGE = pd.Timestamp("2020-06-01")


@lru_cache(None)
def lot(symbol, cycle, trade, expiry):
    """Resolve the supplied schedule. The standalone teaching lot is always 50."""
    trade = pd.Timestamp(trade)
    expiry = pd.Timestamp(expiry)
    if not 0 <= (expiry - trade).days <= 45:
        raise ValueError("Unsupported contract maturity")
    rs = LOT[
        (LOT.symbol == symbol)
        & (LOT.cycle == cycle)
        & (LOT.trade_from <= trade)
        & (trade <= LOT.trade_to)
        & (LOT.expiry_from <= expiry)
        & (expiry <= LOT.expiry_to)
    ]
    if len(rs) != 1:
        raise ValueError(f"Unresolved lot {symbol} {cycle} {trade} {expiry}")
    return int(rs.units.iloc[0])


@lru_cache(None)
def label_at(symbol, expiry, asof):
    """Update already selected labels only after new listings apply."""
    label = pd.Timestamp(expiry)
    asof = pd.Timestamp(asof)
    for r in CHANGES.itertuples(index=False):
        if symbol == r.symbol and r.old_expiry == label and asof >= r.first_trade_date:
            label = r.revised_expiry
    return label


@lru_cache(None)
def realized_expiry(symbol, nominal):
    """For settlement only. Never use this to choose a signal, IV or intended lots."""
    label = label_at(symbol, pd.Timestamp(nominal), pd.Timestamp(nominal))
    for h in HOL.itertuples(index=False):
        if h.symbol == symbol and label == h.nominal_expiry:
            return h.actual_expiry
    return label


@lru_cache(None)
def tariff(day):
    """Look up a dated local fee row. Standalone examples use invented rates."""
    day = pd.Timestamp(day)
    r = COST[(COST.from_date <= day) & (COST.to_date >= day)]
    if len(r) != 1:
        raise ValueError(f"No verified fee interval {day}")
    return next(r.itertuples(index=False))


@dataclass(frozen=True, slots=True)
class Fees:
    # Per unit variable costs and per-order fixed costs, separated for whole-lot replay.
    stt: float
    exchange: float
    ipft: float
    clearing: float
    sebi: float
    stamp: float
    taxes: float
    brokerage: float
    broker_tax: float

    @property
    def variable(self):
        return (
            self.stt
            + self.exchange
            + self.ipft
            + self.clearing
            + self.sebi
            + self.stamp
            + self.taxes
        )

    @property
    def fixed(self):
        return self.brokerage + self.broker_tax

    def amount(self, units):
        return self.variable * units + self.fixed

    def breakdown(self, units):
        return {
            k: (v if k in ("brokerage", "broker_tax") else units * v)
            for k, v in asdict(self).items()
        }


def charges(day, side, price, strike, *, expiry=False, spot=None, ticket=20.0, modern=False):
    """side is signed trade direction or position sign at exercise, never lot count."""
    if (
        side not in (-1, 1)
        or price < 0
        or strike <= 0
        or ticket < 0
        or not np.isfinite([price, strike, ticket]).all()
    ):
        raise ValueError("Bad charge input")
    r = tariff(END if modern else day)
    if expiry:
        if spot is None or not np.isfinite(spot) or spot <= 0:
            raise ValueError("Invalid final settlement")
        tax_base = {"none": 0.0, "underlying_close": spot, "intrinsic": price}[r.exercise_base]
        stt = r.stt_exercise * tax_base if price > 0 and side > 0 else 0.0
        # Approximation to the SEBI exercise/assignment turnover base.
        sebi = r.sebi * strike if price > 0 else 0.0
        exchange = ipft = clearing = stamp = 0.0
    else:
        if price <= 0:
            raise ValueError("Non-positive trade")
        stt = (
            (price + (strike if r.sale_base == "strike_plus_premium" else 0.0)) * r.stt_sale
            if side < 0
            else 0.0
        )
        exchange = r.exchange * price
        ipft = r.ipft * price
        clearing = r.clearing * price
        stamp = price * (r.stamp_buy if side > 0 else r.stamp_sell)
        sebi = price * r.sebi
    return Fees(
        stt,
        exchange,
        ipft,
        clearing,
        sebi,
        stamp,
        (exchange + ipft + clearing) * r.tax_service + sebi * r.tax_sebi,
        ticket,
        ticket * r.tax_service,
    )


def margin_per_unit(day, spot, nshort, loss, *, expiry_day=False, strict=False):
    """Scenario reserve. This is intentionally not an exchange SPAN calculation."""
    if not nshort:
        return 0.0
    f = 0.18 if strict or pd.Timestamp(day) < SPAN_CHANGE else 0.06
    top = 0.02 if expiry_day and pd.Timestamp(day) >= ELM else 0.0
    return max(loss, spot * nshort * f) + spot * nshort * top
