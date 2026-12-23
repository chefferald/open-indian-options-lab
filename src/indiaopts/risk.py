"""Conditional five-year scenarios. Estimates describe specified models only.
Run on released cohorts, no parameter search. Progress is cached by split/model/rule.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .execution import Tape
from .gate import guard
from .market import Chain, signals
from .models.forecast import load_reference
from .rules import D
from .run import identity
from .shared import BACK, CONF, ROOT, SPLITS, audit_files, csv, rng, save_json

N = D["simulations"]
T = 60
OUT = ROOT / "risk"
MODES = ["block3", "iid", "block6", "student5", "decay", "break"]
SINGLE = [
    "put_credit",
    "iron_fly",
    "reversal",
    "trend",
    "long_straddle",
    "bull_call",
    "bear_put",
    "condor",
]


def indices(split, length, block):
    g = rng("paths", split, block)
    return (
        (
            g.integers(0, length, size=(N, math.ceil(T / block), 1), dtype=np.int32)
            + np.arange(block, dtype=np.int32)
        )
        % length
    ).reshape(N, -1)[:, :T]


def summary(wealth, benchmark, cap):
    """wealth includes time zero, standard 60 monthly closes."""
    x = wealth[:, -1]
    peak = np.maximum.accumulate(wealth, axis=1)
    draw = 1 - wealth / peak
    worst = draw.max(axis=1)
    trough = draw.argmax(axis=1)
    row = np.arange(len(x))
    target = peak[row, trough]
    after = np.arange(T + 1)[None, :] > trough[:, None]
    rec = after & (wealth >= target[:, None])
    hit = rec.any(axis=1)
    no_loss = worst < 1.0e-10
    duration = np.where(no_loss, 0, np.where(hit, rec.argmax(1) - trough, T - trough))
    ongoing = ~hit & ~no_loss
    # Longest ongoing spell, including right-censored spells.
    tracked = np.maximum.accumulate(np.where(draw < 1e-12, np.arange(T + 1), 0), axis=1)
    longest = (np.arange(T + 1) - tracked).max(axis=1)
    mi = wealth.min(1)
    qs = np.quantile(x, [0.01, 0.05, 0.5, 0.95, 0.99])
    pos = x > 0
    g = np.full(len(x), -1.0)
    g[pos] = (x[pos] / cap) ** 0.2 - 1
    p30 = (worst >= 0.30).mean()
    return dict(
        paths=len(x),
        horizon_months=T,
        q01=qs[0],
        q05=qs[1],
        median=qs[2],
        q95=qs[3],
        q99=qs[4],
        mean_end=x.mean(),
        med_compound=np.median(g),
        mean_log_growth=np.mean(np.log(x / cap)) / 5 if pos.all() else None,
        prob_end_loss=(x < cap - 0.01).mean(),
        prob_beat_cash=(x > benchmark + 0.01).mean(),
        expected_dd=worst.mean(),
        med_dd=np.median(worst),
        p95_dd=np.quantile(worst, 0.95),
        p_dd20=(worst >= 0.2).mean(),
        p_dd30=p30,
        p_dd50=(worst >= 0.5).mean(),
        p_start_loss30=(mi <= 0.70 * cap).mean(),
        p_start_loss50=(mi <= 0.5 * cap).mean(),
        p_start_loss80=(mi <= 0.2 * cap).mean(),
        p_technical_ruin=(mi <= 0).mean(),
        es05_inr=cap - np.sort(x)[: math.ceil(0.05 * len(x))].mean(),
        recovery_censored=ongoing.mean(),
        med_recovery_observed=np.median(duration[~ongoing]) if (~ongoing).any() else None,
        p95_underwater_months=np.quantile(longest, 0.95),
        mcse_pdd30=np.sqrt(p30 * (1 - p30) / len(x)),
        pdd30_first5000=(worst[:5000] >= 0.30).mean(),
        median_first5000=np.median(x[:5000]),
    )


def scalable(split):
    guard(split)
    b = BACK / split
    x = pd.read_csv(b / "monthly.csv.gz", index_col=0)
    cash = pd.read_csv(b / "benchmark_monthly.csv", index_col=0)
    for mode in MODES:
        p = OUT / f"{split}_{mode}.csv"
        block = {"block6": 6, "iid": 1}.get(mode, 3)
        ix = indices(split, len(x), block)
        h = cash.cash.to_numpy()[ix]
        goal = 1000000 * np.prod(1 + h, axis=1)
        innovation = rng("innovation", split, mode)
        if mode == "break":
            shock = innovation.random((N, T)) < 0.01
        if mode == "student5":
            shock = innovation.standard_t(5, (N, T)) * math.sqrt(0.6)
        run = []
        configs = [
            (name, l)
            for name in D["primary"]
            for l in (D["levels"] if mode == "block3" else ["balanced"])
        ]
        if mode == "block3":
            configs += [(name, "benchmark") for name in ["cash", "passive", "mix_25", "mix_60"]]
        for name, l in configs:
            r = (
                cash[name].to_numpy()
                if l == "benchmark"
                else x[identity("NIFTY", "monthly", name, 1000000, l, "base")].to_numpy()
            )
            sample = r[ix]
            if mode == "student5":
                lr = np.log1p(r)
                sample = np.expm1(lr.mean() + lr.std(ddof=1) * shock)
            elif mode == "decay":
                alpha = max(0.0, (np.log1p(r) - np.log1p(cash.cash)).mean())
                sample = np.expm1(np.log1p(sample) - alpha - 0.001 * (sample != 0))
            elif mode == "break":
                # A disruption independent of sampled history, only on active-return months.
                sample = sample - 0.15 * (shock & (sample != 0))
            levels = np.empty((N, T + 1))
            levels[:, 0] = 1000000
            levels[:, 1:] = 1000000 * np.cumprod(np.maximum(0.0, 1 + sample), axis=1)
            run.append(
                dict(
                    split=split,
                    model=mode,
                    rule=name,
                    level=l,
                    initial=1000000,
                    **summary(levels, goal, 1000000),
                )
            )
        csv(pd.DataFrame(run), p)
        print("cached", split, mode, len(run), flush=True)


def opportunities(split):
    # No selection. Reconstruct lagged packages for scaling including valid but unaffordable trades.
    z = load_reference(split)
    c = Chain(split, "NIFTY")
    ix = z.loc[slice(*SPLITS[split])].index
    t = Tape(c, z, ix)
    sigs = list(signals(c, z, split))
    for name in SINGLE:
        vals = []
        for day, s in sigs:
            f = t.match(day, s, name, "base")
            o, m = f.order, f.match
            if not o or not m:
                vals.append([0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
                continue
            longs = sum(p for p, l in zip(m.entry.prices, o.legs) if l.sign > 0)
            upfront = (longs + m.entry.variable) * o.unit
            vals.append(
                [
                    o.lump,
                    o.budget_loss * o.unit,
                    o.funding * o.unit,
                    o.capacity,
                    m.pnl[-1] * o.unit,
                    m.lump[-1],
                    upfront + m.entry_margin * o.unit,
                    m.entry.fixed,
                    upfront + m.margin.max() * o.unit,
                    upfront + 1.5 * m.margin.max() * o.unit,
                ]
            )
        yield name, np.array(vals)


def discrete(split):
    guard(split)
    file = OUT / f"{split}_integer.csv"
    cash = pd.read_csv(BACK / split / "benchmark_monthly.csv", index_col=0).cash.values
    ix = indices(split, len(cash), 3)
    gross_cash = np.prod(1 + cash[ix], axis=1)
    realised = pd.read_csv(BACK / split / "summary.csv").set_index("id")
    rows = []
    for name, tab in opportunities(split):
        if len(tab) != len(cash):
            raise ValueError("Unexpected monthly schedule")

        def step(v, t, f):
            buf, risk, prefund, cap, per, fixed, now, eticket, normal, stress = t
            q = np.maximum(
                0, np.minimum((v * f - buf) // risk, np.minimum((0.80 * v - buf) // prefund, cap))
            )
            q = np.where(q * now + eticket <= 0.80 * v + 1e-6, q, 0.0)
            active = q > 0
            one = active & (normal * q + eticket > v)
            two = active & (stress * q + eticket > v)
            return np.maximum(0.0, v + q * per - active * fixed), one, two, q

        for lev, f in D["levels"].items():
            for cap in CONF["initial_account_inr"]:
                eq = cap
                for t in tab:
                    eq = step(eq, t, f)[0]
                actual = realised.at[
                    identity("NIFTY", "monthly", name, cap, lev, "base"), "final_inr"
                ]
                if abs(actual - eq) > 0.01:
                    raise ValueError(f"Discrete reconstruction failed {name} {cap} {actual} {eq}")
                levels = np.empty((N, T + 1))
                levels[:, 0] = cap
                breaches = np.zeros((N, 2), bool)
                filled = np.zeros(N)
                for j in range(T):
                    levels[:, j + 1], m, stress, q = step(levels[:, j], tab[ix[:, j]].T, f)
                    breaches[:, 0] |= m
                    breaches[:, 1] |= stress
                    filled += q > 0
                rows.append(
                    dict(
                        split=split,
                        model="integer3",
                        rule=name,
                        level=lev,
                        initial=cap,
                        shortfall_path=breaches[:, 0].mean(),
                        stress_shortfall_path=breaches[:, 1].mean(),
                        mean_months_traded=filled.mean(),
                        p_never_trade=(filled == 0).mean(),
                        **summary(levels, cap * gross_cash, cap),
                    )
                )
        print("integer replay ok", split, name, flush=True)
    csv(pd.DataFrame(rows), file)


def run():
    """Run once into an empty folder after full daily verification."""
    OUT.mkdir(exist_ok=False)
    for split in ("validation", "test"):
        scalable(split)
        discrete(split)
    save_json(OUT / "checksums.json", audit_files(OUT.glob("*.csv")))
