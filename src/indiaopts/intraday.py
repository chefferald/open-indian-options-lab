"""Replay the same frozen daily intentions at two observed intraday clocks."""

import numpy as np
import pandas as pd

from .execution import Tape, planned
from .gate import guard
from .market import Chain, signals
from .models.forecast import load_reference
from .rules import D, label_at
from .run import identity
from .shared import BACK, ROOT, SPLITS, audit_files, csv, save_json, sha256

CLOCKS = ("15:15", "15:20")


OUT = ROOT / "minutes"
COLUMNS = "date expiry option_type strike clock open high low close volume".split()


def load_bars(directory, split):
    guard(split)
    coverage = pd.read_csv(directory / f"{split}_coverage.csv", parse_dates=["date"])
    if (
        list(coverage.columns) != ["date", "covered"]
        or not coverage.date.is_unique
        or coverage.covered.dtype != bool
        or not coverage.date.between(*SPLITS[split]).all()
    ):
        raise ValueError("Expected unique in-period coverage dates and boolean flags")
    frame = pd.read_parquet(directory / f"{split}.parquet")
    if set(frame.columns) != set(COLUMNS):
        raise ValueError("Invalid minute columns")
    for key in ("date", "expiry"):
        frame[key] = pd.to_datetime(frame[key])
    valid = (
        frame.date.isin(coverage.date)
        & frame.option_type.isin(["CE", "PE"])
        & frame.clock.isin(CLOCKS)
        & frame.strike.gt(0)
        & frame.expiry.ge(frame.date)
    )
    if (
        not valid.all()
        or frame.isnull().any().any()
        or not np.isfinite(frame[["strike", "open", "high", "low", "close", "volume"]]).all().all()
    ):
        raise ValueError("Invalid minute contract, clock or observation")
    seen = set(coverage.loc[coverage.covered, "date"])
    if not set(frame.loc[frame.volume > 0, "date"]).issubset(seen):
        raise ValueError("Contradictory session coverage")
    return set(coverage.date), seen, frame[COLUMNS].itertuples(index=False, name=None)


def replay(split, directory, legacy=False):
    guard(split)
    eligible, seen, raw = load_bars(directory, split)
    metadata = {"legacy_clock": legacy}
    z = load_reference(split)
    c = Chain(split, "NIFTY")
    days = z.loc[slice(*SPLITS[split])].index
    tape = Tape(c, z, days)
    event = pd.read_parquet(BACK / split / "events.parquet")
    # Fixed quantity from the given baseline intention, even when its close attempt failed.
    by_id = {(r.id, r.signal): r for r in event.itertuples(index=False) if r.intent > 0}
    work = []
    need = {}
    for day, s in signals(c, z, split):
        if s is None:
            continue
        d = tape.next_trade(day)
        e = label_at("NIFTY", s.expiry, d)
        if d not in eligible:
            continue
        for rule in D["primary"]:
            if rule == "blend":
                continue
            uid = identity("NIFTY", "monthly", rule, 1000000, "balanced", "base")
            row = by_id.get((uid, day))
            if row is None:
                continue
            p = planned(day, s, c, rule, "base")
            if p.order is None:
                raise ValueError("Signal mismatch")
            work.append((row, p, d, e))
            need.setdefault((e.year, e.month), (d, e, set()))[2].update(
                (l.right, l.strike) for l in p.order.legs
            )
    idx = {}
    duplicates = 0
    invalid = 0
    off_grid = 0
    for dt, e, r, k, clock, op, hi, lo, cl, vol in raw:
        if not (vol > 0 and hi >= max(op, cl) and min(op, cl) >= lo > 0):
            invalid += 1
            continue
        in_grid = all(abs(x / D["tick"] - round(x / D["tick"])) < 1e-6 for x in (op, hi, lo, cl))
        if not in_grid:
            off_grid += 1
        key = (pd.Timestamp(dt), pd.Timestamp(e), r, float(k), clock)
        if key in idx:
            duplicates += 1
            idx[key] = None
            continue
        idx[key] = (cl, vol) if in_grid or legacy else None
    records = []
    for row, p, d, e in work:
        for clock in CLOCKS:
            src = "local"
            base = dict(
                split=split,
                source=src,
                strategy=row.strategy,
                date=d,
                clock=clock,
                daily_fill=row.filled,
                daily_pnl=row.pnl,
                intent=row.intent,
                covered=d in seen,
                minute_pnl=0.0,
                minute_fill=0,
                observed=0,
            )
            records.append(base)
            if d not in seen:
                base.update(status="uncovered")
                continue
            bars = [idx.get((d, e, l.right, l.strike, clock)) for l in p.order.legs]
            if any(b is None for b in bars):
                base.update(status="no_synchronous_print")
                continue
            vals = [b[0] for b in bars]
            minvol = min(b[1] for b in bars)
            q = int(row.intent) * p.order.unit
            bk = c.book(d, e)
            if not all((l.right, l.strike) in bk for l in p.order.legs):
                base.update(status="daily_key_missing")
                continue
            daily = [bk[l.right, l.strike] for l in p.order.legs]
            bad = sum(not b.low - 0.05 <= px <= b.high + 0.05 for b, px in zip(daily, vals))
            base.update(
                observed=1,
                min_volume=minvol,
                volume_covers=minvol >= q,
                ohlc_errors=bad,
                debit_gap=sum(
                    l.sign * (px - b.close) for l, b, px in zip(p.order.legs, daily, vals)
                ),
            )
            if bad:
                base.update(status="archive_mismatch")
                continue
            m, status = tape.path(p, "base", override=vals, intraday_spot=p.s.spot)
            if status != "filled":
                base.update(status=status)
                continue
            upfront = sum(v for v, l in zip(m.entry.prices, p.order.legs) if l.sign > 0)
            if (
                upfront + m.entry.variable + m.entry_margin
            ) * q + m.entry.fixed > row.signal_nav * 0.8:
                base.update(status="entry_funding")
                continue
            base.update(minute_pnl=m.trade_pnl(q), minute_fill=row.intent, status="filled")
    if not records:
        raise ValueError(f"No eligible minute intentions for {split}")
    tab = pd.DataFrame(records)
    if "volume_covers" not in tab:
        tab["volume_covers"] = False
    csv(tab, OUT / split / "minute_pairs.csv")
    summary = []
    for (nm, clock), g in tab.loc[tab.covered].groupby(["strategy", "clock"]):
        both = g[(g.minute_fill > 0) & (g.daily_fill > 0)]
        summary.append(
            dict(
                strategy=nm,
                time=clock,
                n_intent=len(g),
                same_minute=g.observed.sum(),
                day_fills=(g.daily_fill > 0).sum(),
                minute_fills=(g.minute_fill > 0).sum(),
                both=len(both),
                median_abs_gap=both.debit_gap.abs().median() if len(both) else np.nan,
                paired_pnl_difference=(both.minute_pnl - both.daily_pnl).sum(),
                close_pnl=g.daily_pnl.sum(),
                bar_pnl=g.minute_pnl.sum(),
                volume_support=((g.minute_fill > 0) & g.volume_covers.eq(True)).sum(),
            )
        )
    csv(pd.DataFrame(summary), OUT / split / "minute_summary.csv")
    metadata.update(
        invalid=invalid,
        off_grid=off_grid,
        duplicate_keys=duplicates,
        positive_rows=len(idx),
        intent_months=len(need),
        month_match=len(set(d for d, _, _ in need.values()) & seen),
    )
    save_json(OUT / split / "minute_audit.json", metadata)
    print(
        split,
        metadata["intent_months"],
        metadata["month_match"],
        len(tab),
        tab.status.value_counts().to_dict(),
        flush=True,
    )
    return tab


def run(directory, legacy=False):
    global OUT
    OUT = ROOT / ("minutes_legacy" if legacy else "minutes")
    OUT.mkdir(mode=0o700, exist_ok=False)
    paths = [directory / f"{s}{ext}" for s in SPLITS for ext in ("_coverage.csv", ".parquet")]
    before = {p.name: sha256(p) for p in paths}
    for s in SPLITS:
        replay(s, directory, legacy)
    if before != {p.name: sha256(p) for p in paths}:
        raise ValueError("Minute inputs changed during replay")
    save_json(OUT / "checksums.json", {"inputs": before, "outputs": audit_files(OUT.glob("*/*"))})
