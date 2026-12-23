"""Numerical identities, information timing and trade cash-flow reconciliation."""

import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from indiaopts.account import simulate
from indiaopts.execution import Tape, make_fill, planned
from indiaopts.gate import guard
from indiaopts.market import Bar, Signal
from indiaopts.models.forecast import targets
from indiaopts.models.pricing import bsm, crr, greeks, iv, jump_mixture, parity_forward
from indiaopts.rules import charges, lot, margin_per_unit
from indiaopts.stats import holm, streaks, tailmean, underwater


@pytest.mark.parametrize("right", ["CE", "PE"])
@pytest.mark.parametrize("k", [950.0, 1000.0, 1050.0])
def test_prices(right, k):
    p = bsm(1000, k, 0.25, 0.2, 0.07, 0.01, right)
    f = 1000 * math.exp(0.06 * 0.25)
    assert iv(p, f, k, 0.25, math.exp(-0.07 * 0.25), right) == pytest.approx(0.2)
    assert crr(1000, k, 0.25, 0.2, 0.07, 0.01, right, 1200) == pytest.approx(p, abs=0.02)
    g = greeks(1000, k, 0.25, 0.2, 0.07, 0.01, right)

    def f(s):
        return bsm(s, k, 0.25, 0.2, 0.07, 0.01, right)

    assert (f(1000.1) - f(999.9)) / 0.2 == pytest.approx(g["delta"], abs=1e-6)
    assert (f(1000.1) + f(999.9) - 2 * f(1000)) / 0.01 == pytest.approx(g["gamma"], abs=1e-7)
    assert p == pytest.approx(jump_mixture(1000, k, 0.25, 0.2, 0.07, 0.01, right, 0, -0.1, 0.04))


def test_identity():
    assert math.isnan(iv(1001, 1000, 1000, 0.25))
    assert parity_forward(100, 50, 950, 1) == 1000
    assert bsm(100, 100, 0.5, 0.25) - bsm(100, 100, 0.5, 0.25, right="PE") == pytest.approx(
        100 * (math.exp(-0.015 * 0.5) - math.exp(-0.06 * 0.5))
    )


def test_synthetic_fees():
    day = "2031-05-02"
    assert charges(day, -1, 100, 10000).stt == 0.1
    assert charges(day, 1, 5, 10000, expiry=True, spot=10005).stt == 0.00625
    assert charges(day, -1, 5, 10000, expiry=True, spot=10005).stt == 0
    assert charges(day, 1, 0, 10000, expiry=True, spot=9000).variable == 0
    assert charges(day, 1, 20, 10000).stamp == pytest.approx(0.0006)
    assert margin_per_unit(day, 10000, 1, 150, expiry_day=True) == 800
    assert lot("NIFTY", "weekly", "2031-05-01", "2031-05-08") == 50
    with pytest.raises(ValueError):
        lot("NIFTY", "weekly", "2031-05-01", "2031-07-23")
    with pytest.raises(PermissionError):
        guard("test")


def test_stats():
    assert np.allclose(holm([0.01, 0.04, 0.02]), [0.03, 0.04, 0.04])
    assert underwater([100, 85, 100, 50, 60])["max_dd"] == 0.5
    assert underwater([100, 90, 85])["days_under"] == 2
    assert tailmean([-1, 0, 1], 0.5) == pytest.approx(2 / 3)
    assert np.allclose(streaks([False, True, True, False, True]), [0, 2, 1])
    r = pd.Series(np.arange(8) / 100, index=pd.date_range("2030-01-01", periods=8))
    assert targets(r, 3).iloc[2].sumret == pytest.approx(0.12)
    assert targets(r, 3).iloc[2].maturity == r.index[5]


def fixture(endspot=10000):
    days = pd.bdate_range("2032-07-01", "2032-07-29")
    last = days[-1]
    book = {}
    for k in [9500, 9700, 9800, 10000, 10200, 10300, 10500]:
        for side in ["CE", "PE"]:
            price = 200 + (10000 - k) * (1 if side == "CE" else -1) * 0.30
            book[side, float(k)] = Bar(k, side, price, price, price, price, 2000, 100000, True, 50)
    books = {t: book.copy() for t in days}
    s = Signal(
        days[0],
        "NIFTY",
        last,
        "monthly",
        10000,
        False,
        0.1,
        0.01,
        0.2,
        0.06,
        0.15,
        10000,
        0.2,
        0.03,
        0.01,
        0.54,
        0.18,
    )
    z = pd.DataFrame({"NIFTY": 10000.0, "NIFTY_open": 10000.0, "cash": 1.0}, index=days)
    z.at[last, "NIFTY"] = endspot
    chain = SimpleNamespace(symbol="NIFTY", book=lambda d, e: books.get(d, {}))
    return s, Tape(chain, z, days), books


@pytest.mark.parametrize(
    "rule",
    ["iron_fly", "bull_call", "bear_put", "condor", "put_credit", "long_straddle", "tail_put"],
)
def test_match(rule):
    s, t, books = fixture(10250)
    p = t.match(s.date, s, rule, "base")
    assert p.status == "filled"
    assert p.match.entry.date > s.date
    q = simulate(t, [p], 1000000, 0.04, rule, detailed=True)
    x = q.events[0]
    assert x["filled"] > 0 and x["planned_loss"] <= 40000
    assert q.daily.equity.iloc[-1] == pytest.approx(
        1000000 + sum(v["cashflow"] - v["fees"] for v in q.legs)
    )
    assert x["pnl"] == pytest.approx(x["pre_cost"] - x["fee"] - x["slippage"])
    assert p.match.exit.date == s.expiry
    assert q.daily.equity.iloc[0] == 1000000


def test_missing_and_retry():
    s, t, books = fixture()
    plan = planned(s.date, s, t.chain, "bull_call", "base")
    before = plan.order
    bad = t.dates[1]
    books[bad] = {}
    p = t.match(s.date, s, "bull_call", "base")
    assert p.status == "unobserved_entry" and p.order == before
    s, t, books = fixture()
    for d in t.dates[-4:-1]:
        books[d] = {}
    p = t.match(s.date, s, "bull_call", "early")
    assert p.match.exit.action == "exercise" and p.match.retries >= 1 and sum(p.match.missing) == 3
    with pytest.raises(ValueError):
        make_fill(s.date, "entry", p.order, [1.0], 10000)
    with pytest.raises(ValueError):
        make_fill(s.date, "entry", p.order, [1.0, 2.0], 10000, override=[1.0])
    assert p.order.lots(500, 0.04)[0] == 0


def test_open_information_and_no_false_shortfall():
    from dataclasses import replace

    s, t, books = fixture(9000)
    for k in list(books[t.dates[1]]):
        b = books[t.dates[1]][k]
        books[t.dates[1]][k] = replace(b, close=0, volume=1, traded=False)
    p = t.match(s.date, s, "long_call", "open")
    assert p.status == "filled"
    q = simulate(t, [p], 25000, 0.85, "long_call", "open")
    assert q.events[0]["filled"] == 1 and q.events[0]["shortfall"] == 0
    assert q.events[0]["stress_shortfall"] == 0
    assert q.events[0]["planned_loss"] < 0.85 * 25000
