"""Generate a deterministic fictitious market. No files or prices are fetched."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtr

from .schedules import teaching_tables
from .validation import SPOT


def levels():
    """Two correlated random walks and invented comparator levels in index points."""
    days = pd.bdate_range("2029-01-01", "2036-12-31", name="date")
    g = np.random.default_rng(88213)
    n = len(days)
    noise = g.standard_normal(n)
    z = pd.DataFrame(index=days)
    for name, base, ret in [
        ("NIFTY", 11000, noise * 0.009),
        ("BANKNIFTY", 26000, noise * 0.008 + g.normal(0, 0.008, n)),
    ]:
        z[name] = base * np.exp(np.cumsum(0.00012 + ret))
        z[name + "_open"] = z[name] * np.exp(-ret * 0.7)
        z[name + "_disputed"] = False
    z.loc["2035-04-02", "NIFTY_disputed"] = True
    z["cash"] = 100 * np.exp(np.cumsum(g.normal(0.00018, 0.00003, n)))
    z["passive"] = z.NIFTY / 110 * np.exp(0.00004 * np.arange(n))
    z["direct"] = z.passive * np.exp(0.000005 * np.arange(n))
    for fund in ("cash", "passive", "direct"):
        z[fund + "_age"] = 0
    z["INDIA_VIX"] = 17 + 3 * np.sin(np.arange(n) / 80)
    z["GOLDBEES"] = 50 * np.exp(np.cumsum(g.normal(0.0001, 0.008, n)))
    z["NIFTYBEES"] = z.NIFTY / 100
    z["USDINR"] = 80 * np.exp(np.cumsum(g.normal(0, 0.002, n)))
    z["SENSEX"] = 3 * z.NIFTY
    return z.reset_index()[SPOT]


def surface(z, symbol):
    """Artificial Thursday listings. Prices are rounded synthetic Black premiums."""
    days = pd.DatetimeIndex(z.date)
    thursdays = pd.date_range(days[0], days[-1] + pd.Timedelta(days=42), freq="W-THU")
    months = thursdays.to_period("M")
    monthly = thursdays[~months.duplicated(keep="last")]
    listings = []
    for i, day in enumerate(days):
        # Both near weeks for expiry-day decisions, plus the front monthly series.
        j = thursdays.searchsorted(day)
        front = monthly[monthly.searchsorted(day)]
        for expiry in sorted({*thursdays[j : j + 2], front}):
            listings.append((i, (expiry - day).days))
    ix, dte = np.array(listings).T
    grid = np.arange(-9, 10)
    width = len(grid) * 2
    ix = np.repeat(ix, width)
    dte = np.repeat(dte, width)
    unit = 100 if symbol == "NIFTY" else 250
    spot = z[symbol].to_numpy()[ix]
    strike = unit * (np.round(spot / unit) + np.tile(np.repeat(grid, 2), len(listings)))
    sign = np.tile([1, -1], len(ix) // 2)
    t = np.maximum(1e-6, dte / 365)
    vol = 0.18 + 0.04 * np.sin(ix / 34) + 0.9 * (1 - strike / spot)
    h = np.clip(vol, 0.08, 0.55) * np.sqrt(t)

    def premiums(s):
        f = s * np.exp(0.035 * t)
        d1 = np.log(f / strike) / h + h / 2
        theory = np.exp(-0.05 * t) * sign * (f * ndtr(sign * d1) - strike * ndtr(sign * (d1 - h)))
        return np.maximum(0.05, np.round(theory * 20) / 20)

    op = premiums(z[symbol + "_open"].to_numpy()[ix])
    close = premiums(spot)
    vol_lots = np.where(ix % 83 == 9, 0, np.where(ix % 13 == 1, 215, 2400))
    return pd.DataFrame(
        {
            "date": days[ix],
            "expiry": days[ix] + pd.to_timedelta(dte, unit="D"),
            "strike": strike,
            "option_type": np.where(sign == 1, "CE", "PE"),
            "open": op,
            "low": np.maximum(0.05, np.minimum(op, close) - 0.25),
            "high": np.maximum(op, close) + 0.25,
            "close": close,
            "volume": vol_lots,
            "oi": 50000,
            "traded": vol_lots > 0,
            "file_lot": 50.0,
        }
    ).sort_values(["date", "expiry", "strike", "option_type"])


def generate(directory: Path):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    (directory / "profile.json").write_text(json.dumps({"profile": "synthetic"}) + "\n")
    for name, frame in teaching_tables().items():
        frame.to_csv(directory / f"{name}.csv", index=False)
    z = levels()
    z.to_parquet(directory / "spot.parquet", index=False)
    for i, split in enumerate(("development", "validation", "test")):
        first = 2031 + i * 2
        live = z.loc[z.date.dt.year.between(first, first + 1)].reset_index(drop=True)
        funds = directory / "funds"
        funds.mkdir(exist_ok=True)
        ref = z.loc[z.date.dt.year.between(first, first + 1)]
        ref = z.loc[ref.index[0] - 1 : ref.index[-1]]
        for label in ["regular"] if i == 0 else ["regular", "direct"]:
            growth = 1 if label == "regular" else np.exp(0.000005 * np.arange(len(ref)))
            marks = pd.DataFrame(
                {
                    "date": ref.date,
                    "nav": ref.cash * growth,
                    "divisor": 1.0,
                    "settlement": ref.date + pd.offsets.BDay(1),
                }
            )
            marks.to_csv(funds / f"{split}_{label}.csv", index=False)
        for sym in ("NIFTY", "BANKNIFTY"):
            bars = surface(live, sym)
            bars.to_parquet(directory / f"{split}_{sym}.parquet", index=False)
            if sym == "NIFTY":
                clocks = directory / "minutes"
                clocks.mkdir(exist_ok=True)
                dates = live.groupby(live.date.dt.to_period("M")).nth(1).date
                pd.DataFrame({"date": dates, "covered": True}).to_csv(
                    clocks / f"{split}_coverage.csv", index=False
                )
                x = bars.loc[
                    bars.date.isin(dates),
                    [
                        "date",
                        "expiry",
                        "strike",
                        "option_type",
                        "open",
                        "high",
                        "low",
                        "close",
                        "volume",
                    ],
                ].copy()
                x["volume"] = x.volume * 50
                later = x.assign(close=(x.close + 0.05).round(2), clock="15:20")
                pd.concat([x.assign(clock="15:15"), later]).to_parquet(
                    clocks / f"{split}.parquet", index=False
                )
    print("Created synthetic inputs with invented prices, calendars and charges.")
