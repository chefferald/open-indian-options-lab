"""Whole-lot cash accounts. No use of future fills in target sizing."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .rules import D
from .shared import rng_id


@dataclass
class Replay:
    daily: pd.DataFrame
    events: list
    legs: list
    start: float
    label: str


def leg_audit(sch, m, qty, rule):
    o = sch.order
    s = sch.s
    legs = []
    for fill in (m.entry, m.exit):
        for l, p, r, cost in zip(o.legs, fill.prices, fill.refs, fill.fees):
            n = qty * o.unit
            sign = l.sign * (1 if fill.action == "entry" else -1)
            legs.append(
                dict(
                    strategy=rule,
                    signal=sch.date,
                    symbol=s.symbol,
                    listed=s.expiry,
                    expiry=m.realised_expiry,
                    date=fill.date,
                    action=fill.action,
                    unit=o.unit,
                    side=sign,
                    qty=qty,
                    strike=l.strike,
                    right=l.right,
                    ref_price=r,
                    price=p,
                    cashflow=-n * sign * p,
                    fees=cost.amount(n),
                    **cost.breakdown(n),
                )
            )
    return legs


def simulate(tape, plans, initial, frac, strategy, variant="base", *, detailed=False):
    dates = tape.dates
    n = len(dates)
    loc = tape.index
    cash_ret = tape.z.cash.pct_change().reindex(dates).to_numpy()
    e = np.full(n, float(initial))
    pnl = np.zeros(n)
    reserve = np.zeros(n)
    margin = np.zeros(n)
    notional = np.zeros(n)
    fills = np.zeros(n, dtype=int)
    stale = np.zeros(n, dtype=int)
    mask = np.zeros(n, dtype=bool)
    trade_log = []
    legs = []
    # Only broker cash earns zero in the primary. Sensitivities use contemporaneous
    # growth of positive unreserved NAV. Full collateral not assumed eligible.
    carry_mult = {"full_carry": 1.0, "half_carry": 0.5}.get(variant, 0.0)
    top = nav = float(initial)
    cursor = 0

    def roll_to(end):
        nonlocal cursor, nav, top
        if end < cursor:
            return
        if not carry_mult:
            vals = nav + np.cumsum(pnl[cursor : end + 1])
            e[cursor : end + 1] = vals
            top = max(top, float(vals.max()))
            nav = float(vals[-1])
        else:
            for i in range(cursor, end + 1):
                nav += pnl[i] + max(0.0, nav - reserve[i]) * cash_ret[i] * carry_mult
                e[i] = nav
                top = max(top, nav)
        cursor = end + 1

    prev_end = -1
    for sch in plans:
        s = sch.s
        o = sch.order
        sig = loc[sch.date]
        if sig < prev_end:
            trade_log.append(
                dict(
                    signal=sch.date,
                    symbol=tape.sym,
                    strategy=strategy,
                    kind=sch.kind,
                    signal_nav=e[sig],
                    risk_fraction=0.0,
                    status="occupied",
                    filled=0,
                    requested=0,
                    intent=0,
                    pnl=0.0,
                    fee=0.0,
                    slippage=0.0,
                    stt=0.0,
                    pre_cost=0.0,
                    shortfall=0.0,
                    stress_shortfall=0.0,
                )
            )
            continue
        roll_to(sig)
        pct = frac * 0.5 if variant == "loss_brake" and nav / top < 0.90 else frac
        row = dict(
            signal=sch.date,
            symbol=tape.sym,
            strategy=strategy,
            kind=sch.kind,
            signal_nav=nav,
            risk_fraction=pct,
            status=sch.status,
            filled=0,
            requested=0,
            intent=0,
            pnl=0.0,
            fee=0.0,
            slippage=0.0,
            stt=0.0,
            pre_cost=0.0,
            shortfall=0,
            stress_shortfall=0,
        )
        if s is not None:
            row.update(
                listed=s.expiry,
                cycle=s.cycle,
                spot=s.spot,
                atm_iv=s.iv,
                ewma=s.ewma,
                skew=s.skew,
                term=s.term,
                forward=s.forward,
                trend=s.trend,
                move5=s.move5,
                har=s.har,
                logit=s.logit,
            )
        trade_log.append(row)
        if o is None:
            continue
        # Intention known before a same-instrument future volume or print is used.
        qty, req, status = o.lots(nav, pct)
        row.update(
            requested=req,
            intent=qty,
            unit=o.unit,
            prior_volume=o.prior_volume,
            prior_oi_lots=o.prior_oi_lots,
            capacity=o.capacity,
            limit=o.limit,
            loss_per_unit=o.budget_loss,
            funding_per_unit=o.funding,
            ticket_buffer=o.lump,
            lag_debit=o.lag_debit,
            minimum_payoff=o.worst,
            maximum_payoff=o.best if np.isfinite(o.best) else None,
            structure="|".join(f"{l.sign:+d}{l.right}{l.strike:g}" for l in o.legs),
        )
        if qty == 0:
            row["status"] = status
            continue
        m = sch.match
        if m is None:
            continue
        if variant == "reduced_fills":
            # Deterministic missing-order experiment. No return information used.
            k = rng_id("fill", tape.sym, sch.date.isoformat()) % 4
            if k == 0:
                row["status"] = "missed"
                continue
            if k == 1:
                qty = (qty + 1) // 2
        units = o.unit * qty
        entry = loc[m.entry.date]
        if entry <= max(sig, prev_end):
            raise RuntimeError("Noncausal or overlapping entry")
        longs = sum(p for l, p in zip(o.legs, m.entry.prices) if l.sign > 0)
        prefunded = longs * units + m.entry.variable * units + m.entry.fixed
        # Hold back all short credits. Compare the reserve with pretrade capital,
        # not NAV after an option loss or the expiry cash movement.
        committed_cash = nav - prefunded
        required = prefunded + m.entry_margin * units
        if required > nav * D["capacity_fraction"] + 1e-6:
            row.update(status="entry_funding", required=required)
            continue
        # Flag the impact of 1.5x margin and no immediate first-day cash rescue.
        if variant == "margin_call" and o.nshort:
            hits = np.flatnonzero(D["margin_stress"] * m.margin * units > committed_cash)
            if len(hits) and hits[0] < len(m.dates) - 1:
                when = tape.next_trade(m.dates[hits[0]])
                if when is not None and when < m.exit.date:
                    alt, state = tape.path(sch, "base", forced=when)
                    if state != "filled":
                        raise ValueError("Missing forced unwind")
                    m = alt
                    row.update(forced=True)
        idx = slice(entry, entry + len(m.dates))
        if not dates[idx].equals(m.dates):
            raise RuntimeError("Misaligned path")
        if mask[idx].any():
            raise RuntimeError("Overlap")
        mask[idx] = True
        path = m.pnl * units - m.lump
        pnl[idx] = np.diff(np.r_[0.0, path])
        margin[idx] = m.margin * units
        reserve[idx] = longs * units + margin[idx] + m.entry.variable * units + m.entry.fixed
        stale[idx] = m.missing
        notional[idx] = s.spot * units * len(o.legs)
        fills[entry] = 1
        prev_end = loc[m.exit.date]
        roll_to(prev_end)
        gross_ref = (
            sum(l.sign * (x - a) for l, x, a in zip(o.legs, m.exit.refs, m.entry.refs)) * units
        )
        costs = (m.entry.variable + m.exit.variable) * units + m.entry.fixed + m.exit.fixed
        slips = (m.entry.slippage + m.exit.slippage) * units
        if abs(path[-1] - (gross_ref - costs - slips)) > 1e-5:
            raise ValueError("Unreconciled fill cash flows")
        short = margin[idx] - committed_cash
        stressed = D["margin_stress"] * margin[idx] - committed_cash
        row.update(
            status="partial" if qty < req else "filled",
            filled=qty,
            entry=m.entry.date,
            exit=m.exit.date,
            settles=m.realised_expiry,
            exit_type=m.exit.action,
            expiry_revised=m.held_extreme,
            retries=m.retries,
            entry_volume=m.entry_volume,
            days_held=(m.exit.date - m.entry.date).days,
            mark_faults=int(m.missing.sum()),
            net_debit=-m.entry.gross,
            exit_value=m.exit.gross,
            planned_loss=o.budget_loss * units + o.lump,
            trade_nav=nav,
            fee=costs,
            entry_fee=m.entry.variable * units + m.entry.fixed,
            stt=(m.entry.stt + m.exit.stt) * units,
            exercise_stt=m.exit.stt * units if m.exit.action == "exercise" else 0.0,
            dne_bound=m.exit.dne_bound * units,
            slippage=slips,
            pre_cost=gross_ref,
            pnl=path[-1],
            worst_mark=path.min(),
            peak_reserve=reserve[idx].max(),
            gross_notional=notional[entry],
            cash_after_longs=committed_cash,
            peak_margin=margin[idx].max(),
            shortfall=max(0.0, short.max()),
            stress_shortfall=max(0.0, stressed.max()),
            payoff_loss=(-o.worst - m.entry.gross) * units,
            participation=qty / m.entry_volume if m.entry_volume > 0 else np.nan,
            contract_units=units * len(o.legs),
            economic_break_even=path[-1] / (units * len(o.legs)),
        )
        if detailed:
            legs += leg_audit(sch, m, qty, strategy)
    roll_to(n - 1)
    if not carry_mult and abs(sum(x["pnl"] for x in trade_log) - (nav - initial)) > 1e-4:
        raise ValueError("Account reconciliation")
    daily = pd.DataFrame(
        dict(
            equity=e,
            option_change=pnl,
            reserve=reserve,
            margin=margin,
            notional=notional,
            entries=fills,
            stale=stale,
            exposed=mask,
        ),
        index=dates,
    )
    return Replay(daily, trade_log, legs, initial, strategy)


def combine(a, b, label="blend"):
    d = a.daily.copy()
    if not d.index.equals(b.daily.index):
        raise ValueError("Misaligned sleeves")
    for k in d.columns:
        d[k] = (d[k] | b.daily[k]) if k == "exposed" else d[k] + b.daily[k]
    return Replay(d, a.events + b.events, a.legs + b.legs, a.start + b.start, label)


def benchmark(z, ix):
    out = pd.DataFrame(index=ix)
    for k in ["cash", "passive", "direct", "NIFTY", "BANKNIFTY", "NIFTYBEES", "GOLDBEES", "SENSEX"]:
        # No future observation. Fund and ETF benchmark last marks have short staleness limits.
        v = z[k].ffill(limit=4).pct_change(fill_method=None).reindex(ix)
        out[k] = v
    if out[["cash", "passive", "NIFTY"]].isna().any().any():
        raise ValueError("Missing control")
    # Daily constant-weight comparison at no rebalance cost. Marked as a theoretical control.
    out["mix_60"] = 0.6 * out.passive + 0.4 * out.cash
    out["mix_25"] = 0.25 * out.passive + 0.75 * out.cash
    return out


def periods(d):
    return d.index.to_period("M")


def monthly_returns(d, initial):
    levels = d.equity.groupby(periods(d)).last()
    prev = levels.shift()
    prev.iloc[0] = initial
    return levels / prev - 1


def monthly_bench(b):
    return (1 + b).groupby(periods(b)).agg(lambda x: x.prod(skipna=False) - 1)
