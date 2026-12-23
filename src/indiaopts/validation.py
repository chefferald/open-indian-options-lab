"""Reject ambiguous normalized observations before they can change an order."""

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_numeric_dtype

SPOT = "date NIFTY NIFTY_open NIFTY_disputed BANKNIFTY BANKNIFTY_open BANKNIFTY_disputed cash_age cash passive_age passive direct_age direct INDIA_VIX GOLDBEES NIFTYBEES USDINR SENSEX".split()
CHAIN = "date expiry strike option_type open high low close volume oi traded file_lot".split()


def schema(df, columns, flags):
    if df.empty or not df.columns.is_unique or set(df.columns) != set(columns):
        raise ValueError("Expected nonempty table with columns " + ", ".join(columns))
    for col in flags:
        if not is_bool_dtype(df[col]) or df[col].isna().any():
            raise ValueError(f"Expected booleans in {col}")
    for col in set(columns) - set(flags) - {"date", "expiry", "option_type"}:
        if not is_numeric_dtype(df[col]) or is_bool_dtype(df[col]) or np.isinf(df[col]).any():
            raise ValueError(f"Expected numbers or nulls in {col}")


def require_dates(series):
    if (
        series.isna().any()
        or series.dt.tz is not None
        or not series.eq(series.dt.normalize()).all()
    ):
        raise ValueError("Expected complete local dates with no time component")


def check_spot(frame, start, end):
    schema(frame, SPOT, ["NIFTY_disputed", "BANKNIFTY_disputed"])
    require_dates(frame.date)
    if not frame.date.is_monotonic_increasing or not frame.date.is_unique:
        raise ValueError("Spot sessions must be sorted and unique")
    z = frame.set_index("date")
    live = z.loc[start:end]
    if live.empty or not (z.index < start).any():
        raise ValueError("Include historical warm-up and evaluation sessions")
    months = live.index.to_period("M").unique()
    if not months.equals(pd.period_range(start, end, freq="M")):
        raise ValueError("Missing evaluation months")
    for col in ("cash", "passive"):
        ages = live[col + "_age"]
        if not ages.between(0, 7).all() or (ages % 1 != 0).any():
            raise ValueError("Stale or missing control")
    for name in ["NIFTY", "BANKNIFTY", "cash", "passive"]:
        if not (live[name] > 0).all() or live[name].isna().any():
            raise ValueError(f"Incomplete positive series required for {name}")
    for name in (
        "NIFTY",
        "BANKNIFTY",
        "NIFTY_open",
        "BANKNIFTY_open",
        "cash",
        "passive",
        "direct",
        "GOLDBEES",
        "NIFTYBEES",
        "INDIA_VIX",
        "USDINR",
        "SENSEX",
    ):
        if (z[name].dropna() <= 0).any():
            raise ValueError(f"Invalid levels for {name}")
    return z


def check_chain(frame, start, end):
    schema(frame, CHAIN, ["traded"])
    for key in ("date", "expiry"):
        frame[key] = pd.to_datetime(frame[key])
        require_dates(frame[key])
    if (
        not frame.date.between(start, end).all()
        or not (frame.expiry - frame.date).dt.days.between(0, 70).all()
    ):
        raise ValueError("Wrong partition or time to expiry")
    keys = ["date", "expiry", "strike", "option_type"]
    if frame.duplicated(keys).any():
        raise ValueError("Duplicate contract observation")
    if (
        frame[["strike", "volume", "oi"]].isna().any().any()
        or not (frame.strike > 0).all()
        or not frame.option_type.isin(["CE", "PE"]).all()
        or (frame.volume < 0).any()
        or (frame.volume % 1 != 0).any()
        or (frame.oi < 0).any()
    ):
        raise ValueError("Invalid contract, volume or open interest")
    units = frame.file_lot.dropna()
    if (units <= 0).any() or (units % 1 != 0).any():
        raise ValueError("Invalid file lot")
    valid = (
        frame.volume.gt(0)
        & frame.low.gt(0)
        & frame.low.le(frame.open)
        & frame.low.le(frame.close)
        & frame.high.ge(frame.open)
        & frame.high.ge(frame.close)
    ).fillna(False)
    if not (frame.traded == valid).all():
        raise ValueError("Inconsistent traded flag or OHLC")
    for column in ("open", "high", "low", "close"):
        ticks = frame.loc[valid, column] * 20
        if ((ticks - ticks.round()).abs() > 1e-6).any():
            raise ValueError("Off-grid active daily price")
    return frame.sort_values(keys, ignore_index=True)
