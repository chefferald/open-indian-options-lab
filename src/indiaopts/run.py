"""One partition per invocation. Save ledgers, row-level controls and inference."""

from __future__ import annotations

from itertools import product

import pandas as pd

from .account import benchmark, combine, monthly_bench, monthly_returns, simulate
from .execution import Tape
from .gate import guard, locked_paths
from .market import Chain, signals
from .models import forecast
from .rules import D
from .shared import (
    BACK,
    CONF,
    EXP,
    SPLITS,
    SYMS,
    audit_files,
    csv,
    parquet,
    save_json,
)
from .stats import describe, inference


def primary(t):
    return t[
        (t.symbol == "NIFTY")
        & (t.frequency == "monthly")
        & (t.initial == 1000000)
        & (t.level == "balanced")
        & (t.variant == "base")
        & t.rule.isin(D["primary"])
    ].copy()


def identity(sym, freq, rule, cap, level, variant):
    return f"{sym}.{freq}.{rule}.{int(cap)}.{level}.{variant}"


def experiments(sym, freq):
    lead = sym == "NIFTY" and freq == "monthly"
    roster = D["primary"] if lead else (D["bank"] if freq == "monthly" else D["weekly"])
    caps = CONF["initial_account_inr"]
    for rule, cap, lev in product(roster, caps, D["levels"]):
        yield rule, cap, lev, "base"
    if lead:
        for name in D["controls"]:
            yield name, 1000000, "balanced", "base"
        for v in D["variants"][1:] + ["margin_call"]:
            for name in roster:
                yield name, 1000000, "balanced", v


def one(split, full=False):
    guard(split)
    dest = BACK / split
    dest.mkdir(parents=True, exist_ok=True)
    versions = dict(frozen=locked_paths(), full=full)
    save_json(dest / "inputs.json", versions)
    print("Computing forecasts", split, flush=True)
    z = forecast.run(split)
    days = z.loc[slice(*SPLITS[split])].index
    b = benchmark(z, days)
    bm = monthly_bench(b)
    csv(b.reset_index(), dest / "benchmark_daily.csv.gz", float_format="%.16g")
    csv(bm.rename_axis("month").reset_index(), dest / "benchmark_monthly.csv", float_format="%.16g")
    summary = []
    rets = {}
    daily = []
    events = []
    legs = []
    surface = []
    for sym in SYMS if full else ["NIFTY"]:
        chain = Chain(split, sym)
        for freq in ("monthly", "weekly") if full else ("monthly",):
            tape = Tape(chain, z, days)
            schedules = {0: list(signals(chain, z, split, freq))}
            if full and freq == "monthly" and sym == "NIFTY":
                schedules[1] = list(signals(chain, z, split, freq, 1))
            for day, sg in schedules[0]:
                if sg:
                    surface.append(dict(frequency=freq, **vars(sg)))
            print(sym, freq, len(schedules[0]), "decision dates", flush=True)
            if not schedules[0]:
                continue
            plans = {}

            def get(rule, v):
                if (rule, v) not in plans:
                    plans[rule, v] = [
                        tape.match(day, s, rule, v) for day, s in schedules[int(v == "signal_late")]
                    ]
                return plans[rule, v]

            roster = (
                experiments(sym, freq)
                if full
                else ((r, 1000000, "balanced", "base") for r in D["primary"])
            )
            for rule, cap, lev, v in roster:
                name = identity(sym, freq, rule, cap, lev, v)
                if name in rets:
                    raise ValueError("Duplicate run id")
                detail = cap == 1000000 and lev == "balanced" and v == "base"

                def run_part(r, amount):
                    return simulate(
                        tape, get(r, v), amount, D["levels"][lev], r, v, detailed=detail
                    )

                rep = (
                    combine(run_part("trend", cap / 2), run_part("rich_fly", cap / 2))
                    if rule == "blend"
                    else run_part(rule, cap)
                )
                r = monthly_returns(rep.daily, cap)
                rets[name] = r
                x = describe(rep, r, bm)
                summary.append(
                    dict(
                        id=name,
                        symbol=sym,
                        frequency=freq,
                        rule=rule,
                        initial=cap,
                        level=lev,
                        variant=v,
                        split=split,
                        **x,
                    )
                )
                if detail or (sym == "NIFTY" and freq == "monthly" and v == "base"):
                    daily.append(rep.daily.reset_index().assign(id=name))
                # All attempted orders including rejects. Full leg and fee audit for the reference tier.
                events.extend(dict(id=name, **q) for q in rep.events)
                legs.extend(dict(id=name, **q) for q in rep.legs)
            tape.cache.clear()
        del chain
    ss = pd.DataFrame(summary)
    panel = pd.DataFrame(rets)
    if panel.isna().any().any() or not panel.index.equals(bm.index):
        raise ValueError("Incomplete or misaligned month panel")
    csv(ss, dest / "summary.csv")
    csv(panel.rename_axis("month").reset_index(), dest / "monthly.csv.gz", float_format="%.16g")
    parquet(pd.concat(daily, ignore_index=True), dest / "daily.parquet")
    parquet(pd.DataFrame(events), dest / "events.parquet")
    parquet(pd.DataFrame(legs), dest / "legs.parquet")
    csv(pd.DataFrame(surface), dest / "signal_features.csv.gz")
    prim = primary(ss).rename(columns={"rule": "strategy"})
    if len(prim) != 12:
        raise ValueError("Incomplete primary family")
    m = panel[prim.id].rename(columns=dict(zip(prim.id, prim.strategy)))
    csv(inference(m, bm, prim, split), dest / "inference.csv")
    csv(m.rename_axis("month").reset_index(), dest / "primary_monthly.csv", float_format="%.16g")
    outs = [p for f in [dest, EXP / split] for p in f.iterdir() if p.name != "checksums.json"]
    save_json(dest / "checksums.json", audit_files(outs))
    print("Complete", split, len(summary), "configurations", len(events), "events", flush=True)
