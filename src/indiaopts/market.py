"""Point-in-time views. Selection accepts a single snapshot, not a future chain."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .gate import guard
from .models.forecast import indicators
from .models.pricing import iv, parity_forward
from .shared import DEMO, EXP, PROCESSED, SPLITS
from .validation import check_chain


@dataclass(frozen=True, slots=True)
class Bar:
    strike: float
    right: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    oi: float
    traded: bool
    file_lot: float

    def eligible(self, unit):
        return self.traded and self.volume >= 100 and self.oi >= 50 * unit


@dataclass(frozen=True, slots=True)
class Leg:
    right: str
    strike: float
    sign: int


def closest(book, right, target):
    keys = [k for r, k in book if r == right]
    return min(keys, key=lambda k: (abs(round(k - target, 7)), k)) if keys else None


def keys_at(book, legs):
    return [book.get((l.right, l.strike)) for l in legs]


class Chain:
    def __init__(self, split, symbol):
        guard(split)
        self.symbol = symbol
        p = PROCESSED / f"{split}_{symbol}.parquet"
        df = check_chain(pd.read_parquet(p), *SPLITS[split])
        self.days = defaultdict(dict)
        # Index key ranges in a sorted columnar partition, materialize snapshots only on demand.
        self.df = df
        arr = df[["date", "expiry"]].values
        brk = np.r_[0, np.flatnonzero((arr[1:] != arr[:-1]).any(axis=1)) + 1, len(arr)]
        for i, j in zip(brk[:-1], brk[1:]):
            self.days[pd.Timestamp(arr[i, 0])][pd.Timestamp(arr[i, 1])] = (i, j)
        self.cols = [
            df[name].to_numpy()
            for name in [
                "strike",
                "option_type",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "oi",
                "traded",
                "file_lot",
            ]
        ]
        self.memo = {}

    def book(self, day, expiry):
        if (day, expiry) in self.memo:
            return self.memo[day, expiry]
        pos = self.days.get(day, {}).get(expiry)
        if pos is None:
            return {}
        i, j = pos
        bars = [Bar(*r) for r in zip(*(a[i:j] for a in self.cols))]
        book = {(b.right, b.strike): b for b in bars}
        if len(self.memo) >= 5500:
            self.memo.clear()
        self.memo[day, expiry] = book
        return book


def observed_iv(book, s, t, rate):
    """ATM parity forward and two skew anchors from lagged active quotes."""
    if not np.isfinite(rate) or t <= 0:
        return np.nan, np.nan, np.nan
    k = closest(book, "CE", s)
    atm = [book.get((r, k)) for r in ("CE", "PE")]
    if any(b is None or not b.traded or b.volume < 100 for b in atm):
        return np.nan, np.nan, np.nan
    d = math.exp(-rate * t)
    f = parity_forward(atm[0].close, atm[1].close, k, d)
    if not 0.95 < f / s < 1.05:
        return np.nan, np.nan, np.nan
    atm_iv = iv(atm[0].close, f, k, t, d)
    wing = []
    for r, z in [("PE", 0.98), ("CE", 1.02)]:
        b = book.get((r, closest(book, r, s * z)))
        wing.append(
            iv(b.close, f, b.strike, t, d, r) if b and b.traded and b.volume >= 100 else np.nan
        )
    return f, atm_iv, wing[0] - wing[1]


@dataclass(frozen=True)
class Signal:
    date: pd.Timestamp
    symbol: str
    expiry: pd.Timestamp
    cycle: str
    spot: float
    disputed: bool
    trend: float
    move5: float
    banktrend: float
    rate: float
    ewma: float
    forward: float
    iv: float
    skew: float
    term: float
    logit: float
    har: float


def signals(chain, z, split, frequency="monthly", offset=0):
    """Emit dates even when the scheduled monthly chain is absent."""
    guard(split)
    sym = chain.symbol
    ix = z.loc[slice(*SPLITS[split])].index
    regular = ix[ix.weekday < 5]
    ind = indicators(z, sym)
    btrend = np.log(z.BANKNIFTY).diff(63)
    model = pd.read_parquet(
        EXP / split / "forecast_21.parquet", columns=["date", "har", "logit"]
    ).set_index("date")
    if frequency == "monthly":
        days = [
            g.index[offset]
            for _, g in pd.Series(index=regular, dtype=float).groupby(regular.to_period("M"))
        ]
    elif frequency == "weekly":
        after = pd.Timestamp("2019-02-14" if sym == "NIFTY" else "2016-06-02")
        before = pd.Timestamp("2024-11-13" if sym == "BANKNIFTY" else "2099-01-01")
        days = [
            day
            for day in regular
            if (DEMO or after <= day <= before) and day in chain.days.get(day, {})
        ]
    else:
        raise ValueError(frequency)
    for day in days:
        exp = sorted(chain.days.get(day, {}))
        monthly = [
            e for e in exp if e.to_period("M") == day.to_period("M") and 15 <= (e - day).days <= 35
        ]
        if frequency == "monthly":
            e = max(monthly, default=None)
            cycle = "monthly"
        else:
            e = next((x for x in exp if 4 <= (x - day).days <= 10), None)
            same = [x for x in exp if e is not None and x.to_period("M") == e.to_period("M")]
            # A short maturity ending in the final week is the monthly series, including holiday changes.
            cycle = "monthly" if same and e == max(same) and e.day >= 21 else "weekly"
            if e is None or e > SPLITS[split][1]:
                continue
        if e is None:
            yield day, None
            continue
        r = ind.loc[day]
        s = float(z.at[day, sym])
        t = (e - day).days / 365
        f, vol, skew = observed_iv(chain.book(day, e), s, t, r.r_proxy)
        later = next((v for v in exp if (v - e).days >= 5), None)
        next_vol = (
            observed_iv(chain.book(day, later), s, (later - day).days / 365, r.r_proxy)[1]
            if later
            else np.nan
        )
        yield (
            day,
            Signal(
                day,
                sym,
                e,
                cycle,
                s,
                bool(z.at[day, sym + "_disputed"]),
                r.log63,
                r.log5,
                btrend.at[day],
                r.r_proxy,
                np.sqrt(r.ewma),
                f,
                vol,
                skew,
                vol - next_vol,
                model.at[day, "logit"],
                np.sqrt(model.at[day, "har"]),
            ),
        )
