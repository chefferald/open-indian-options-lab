"""Replay monthly debit verticals in an account funded with cash and fund units.

See docs/funding.md for the input contract, settlement clocks and accounting.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

import numpy as np
import pandas as pd

from .execution import Tape
from .market import Bar, Signal
from .rules import margin_per_unit

SINGLE_RULES = ("bull_call", "bear_put", "reversal")
RULES = (*SINGLE_RULES, "split_drift")
EPS = 1e-5


@dataclass(frozen=True)
class Funding:
    """Model assumptions for one run. All cash amounts are in rupees."""

    capital: float = 1_000_000
    cash_fraction: float = 0.20
    pledged: bool = True
    fresh: bool = False
    halt: bool = False
    clock: str = "scheduled"
    transfer: str = "locked"

    def __post_init__(self):
        if not math.isfinite(self.capital) or self.capital <= 0:
            raise ValueError("Capital must be finite and positive")
        if not 0 < self.cash_fraction <= 1:
            raise ValueError("Cash fraction must be in (0, 1]")
        if self.clock not in ("indexed", "scheduled", "delayed"):
            raise ValueError("Unknown settlement clock")
        if self.transfer not in ("locked", "redeem", "late_bank"):
            raise ValueError("Unknown transfer policy")


@dataclass
class Result:
    daily: pd.DataFrame
    decisions: pd.DataFrame
    transfers: pd.DataFrame
    summary: dict


def _check_equal(a, b, label):
    if not np.allclose(a, b, rtol=1e-12, atol=EPS):
        raise ArithmeticError(f"Ledger mismatch in {label}")


def _columns(frame, required):
    missing = sorted(set(required.split()) - set(frame.columns))
    if missing or not frame.columns.is_unique:
        raise ValueError(f"Require unique columns including {required}. Missing {missing}")


def _dates(column):
    parsed = pd.to_datetime(column, format="%Y-%m-%d")
    valid = parsed.dropna()
    if valid.dt.tz is not None or not valid.equals(valid.dt.normalize()):
        raise ValueError("Use local calendar dates without time or timezone")
    return parsed


def _flag(frame, name, default):
    if name not in frame:
        return np.full(len(frame), default, dtype=bool)
    if not frame[name].isin([0, 1]).all():
        raise ValueError(f"Expected 0 or 1 in {name}")
    return frame[name].to_numpy(bool)


class _Sessions:
    def __init__(self, frame):
        _columns(frame, "date warmup nav spot")
        z = frame.copy()
        z["date"] = _dates(z.date)
        z = z.set_index("date", verify_integrity=True)
        if not z.index.is_monotonic_increasing or z.index.hasnans:
            raise ValueError("Sessions must be in strictly increasing order")
        prior = _flag(z, "warmup", False)
        start = int(prior.sum())
        if not 0 < start < len(z) or not prior[:start].all():
            raise ValueError("Require a warmup prefix followed by live sessions")
        for name, default in (("divisor", 1.0), ("settlement", pd.NaT)):
            if name not in z:
                z[name] = default
        z["disputed"] = _flag(z, "disputed", False)
        z["settlement"] = _dates(z.settlement)
        if (z.settlement <= z.index).any():
            raise ValueError("Settlement must follow expiry")
        for k in ("nav", "divisor", "spot"):
            z[k] = pd.to_numeric(z[k]).astype(float)
        if (
            z.nav.isna().iloc[-1]
            or (z.nav.dropna() <= 0).any()
            or not np.isfinite(z.nav.dropna()).all()
        ):
            raise ValueError("Require positive NAV and a fresh final NAV")
        if ((z.divisor.diff().fillna(0) != 0) & z.nav.isna()).any():
            raise ValueError("Require fresh NAV on a conversion date")
        self.dates = z.index[start:]
        self.loc = {day: i for i, day in enumerate(self.dates)}
        self.reference = z
        self.spot = z.spot.to_numpy()[start:]
        self.targets = z.settlement.iloc[start:].to_numpy()
        # Element i is the mark known before live session i. Its close is i+1.
        self.fresh = z.nav.notna().to_numpy()[start - 1 :]
        self.nav = z.nav.ffill().to_numpy()[start - 1 :]
        factor = z.divisor.to_numpy()[start - 1 :]
        if any(
            not np.isfinite(x).all() or (x <= 0).any()
            for x in (self.nav, factor, z.spot.to_numpy())
        ):
            raise ValueError("Invalid NAV, conversion divisor or spot")
        self.divisor = factor / factor[0]
        months = self.dates.to_period("M")
        self.ends = np.flatnonzero(np.r_[months[:-1] != months[1:], True])
        weekdays = self.dates[self.dates.weekday < 5]
        regular = weekdays.to_period("M")
        self.signals = weekdays[~regular.duplicated()]
        expected = pd.period_range(months[0], months[-1], freq="M")
        if not self.signals.to_period("M").equals(expected):
            raise ValueError("Require at least one weekday in every month")

    def confirmation(self, expiry, clock):
        if clock == "indexed":
            return expiry + 1, "indexed"
        target = self.targets[expiry]
        if pd.isna(target):
            i, basis = expiry + 1, "indexed_fallback"
        else:
            i, basis = int(self.dates.searchsorted(target)), "scheduled"
        return i + int(clock == "delayed"), basis


class _Chain:
    """Minimal closing snapshot adapter for the shared execution engine."""

    symbol = "NIFTY"

    def __init__(self, frame, dates):
        _columns(frame, "date expiry right strike close volume oi lot")
        z = frame.copy()
        for key in ("date", "expiry"):
            z[key] = _dates(z[key])
        if not z.date.isin(dates).all() or z.expiry.isna().any() or (z.date > z.expiry).any():
            raise ValueError("Chain dates must be live sessions on or before expiry")
        if not z.right.isin(["CE", "PE"]).all():
            raise ValueError("Expected CE or PE")
        traded = _flag(z, "traded", True)
        for col in ("strike", "close", "volume", "oi", "lot"):
            z[col] = pd.to_numeric(z[col]).astype(float)
        if z.duplicated(["date", "expiry", "right", "strike"]).any():
            raise ValueError("Duplicate option bar")
        if (
            not np.isfinite(z[["strike", "volume", "oi", "lot"]]).all().all()
            or (z[["volume", "oi"]] < 0).any().any()
            or (z[["strike", "lot"]] <= 0).any().any()
            or (z[["lot", "volume"]] % 1 != 0).any().any()
            or not np.isfinite(z.close[traded]).all()
            or (z.close[traded] <= 0).any()
            or (z.volume[traded] == 0).any()
        ):
            raise ValueError("Invalid chain observations")
        self.days = {}
        for bar, active in zip(z.itertuples(index=False), traded, strict=True):
            book = self.days.setdefault(bar.date, {}).setdefault(bar.expiry, {})
            book[bar.right, bar.strike] = Bar(
                bar.strike,
                bar.right,
                np.nan,
                np.nan,
                np.nan,
                bar.close,
                int(bar.volume),
                bar.oi,
                bool(active),
                bar.lot,
            )

    def book(self, day, expiry):
        return self.days.get(day, {}).get(expiry, {})


def make_plans(sessions, chain, variant="base"):
    """Match price paths once. Reuse the return value across funding cases."""
    if variant not in ("base", "double_slip", "quad_slip"):
        raise ValueError("Unknown slippage variant")
    t = _Sessions(sessions)
    quotes = _Chain(chain, t.dates)
    z = t.reference
    tape = Tape(quotes, z.rename(columns={"spot": quotes.symbol}), t.dates)
    move = np.log(z.spot).diff(5)
    plans = {r: [] for r in SINGLE_RULES}
    for day in t.signals:
        choices = [
            e
            for e in quotes.days.get(day, {})
            if e.month == day.month and 15 <= (e - day).days <= 35
        ]
        signal = None
        if choices:
            signal = Signal(
                day,
                quotes.symbol,
                max(choices),
                "monthly",
                z.at[day, "spot"],
                bool(z.at[day, "disputed"]),
                np.nan,
                move.at[day],
                *([np.nan] * 9),
            )
        for rule in plans:
            plans[rule].append(tape.match(day, signal, rule, variant))
    return plans


def _purchase(t, amount, fresh):
    duty = amount * 0.005 / 100.005 if fresh else 0.0
    quantity = math.floor((amount - duty) * 1000 / t.nav[0]) / 1000
    remainder = amount - duty - quantity * t.nav[0]
    return quantity / t.divisor, duty, remainder


def _admit(row, plan, t, credit):
    """First size on the signal, then admit against the actual gross long cost."""
    order, match = plan.order, plan.match
    row["reason"] = plan.status
    if order is None:
        return
    wealth, cash = row["signal_equity"], row["signal_cash"]
    intended, requested, reason = order.lots(wealth, 0.04)
    row.update(
        requested=requested,
        intended=intended,
        limit=order.limit,
        long_strike=order.legs[0].strike,
        short_strike=order.legs[1].strike,
        lot_size=order.unit,
    )
    if not intended:
        row["reason"] = reason
        return
    if match is None:
        return
    entry = match.entry
    a = t.loc[entry.date]
    gross = sum(px for px, leg in zip(entry.prices, order.legs, strict=True) if leg.sign > 0)
    premium = (gross + entry.variable) * order.unit
    stress = (
        1.5
        * order.unit
        * margin_per_unit(
            entry.date,
            t.spot[a],
            order.nshort,
            order.budget_loss,
            expiry_day=True,
        )
    )
    row.update(one_lot_cost=premium + entry.fixed, attempted=entry.date, collateral=credit[a])
    reasons = set()
    for q in range(intended, 0, -1):
        paid = q * premium + entry.fixed
        if paid + 30 * len(order.legs) > 0.04 * wealth or paid + stress * q > 0.80 * wealth:
            continue
        if not row["desk"]:
            row["desk"] = q
        spare = cash - paid
        if spare <= 0:
            reasons.add("cash")
        if spare + credit[a] < stress * q:
            reasons.add("collateral")
        if spare > 0 and spare + credit[a] >= stress * q:
            row.update(filled=q, after_long=spare, admission_margin=stress * q, gross_purchase=paid)
            break
    row["constraint"] = "+".join(sorted(reasons))
    if not row["desk"]:
        row["reason"] = "desk_block"
    elif row["filled"] < row["desk"]:
        row["reason"] = "fund_reduce" if row["filled"] else "fund_block"
    else:
        row["reason"] = "desk_reduce" if row["desk"] < intended else "kept"


class _Book:
    """An independent sleeve. Cash and claims change only on dated events."""

    def __init__(self, t, config, rule):
        self.t, self.config, self.rule = t, config, rule
        initial_cash = config.capital * config.cash_fraction
        self.units, self.duty, remainder = _purchase(t, config.capital - initial_cash, config.fresh)
        self.pledge = 35.40 if config.pledged and self.units[0] > 0 else 0.0
        self.start = initial_cash + remainder - self.pledge
        if self.start < 0:
            raise ValueError("Opening cash does not cover the pledge")
        self.credit = np.floor(self.units[:-1]) * t.nav[:-1] * (0.90 if config.pledged else 0.0)
        (
            self.cash_flow,
            self.claim,
            self.transfer,
            self.open_value,
            self.reserve,
            self.increment,
            self.sales,
        ) = np.zeros((7, len(t.dates)))
        self.rows, self.requests = [], []
        self.streak = 0
        self.review = False
        self.block_until = -1

    def _schedule(self, a, b, amount, claim):
        # The signed claim is wealth until the corresponding cash arrives.
        claim[a:b] = amount
        self.block_until = b
        if b < len(self.t.dates):
            self.cash_flow[b] += amount
            return self.t.dates[b]
        return pd.NaT

    def _request(self, row, j):
        t, cfg = self.t, self.config
        cash = row["signal_cash"]
        a = t.loc[row["attempted"]]
        target = cfg.cash_fraction * cfg.capital
        requested = min(math.floor(self.units[a]), max(0, math.ceil((target - cash) / t.nav[a])))
        event = dict(
            sleeve=self.rule,
            signal=row["signal"],
            refusal=t.dates[a],
            cash=cash,
            requested=requested,
            status="locked",
            sold=0,
            proceeds=0.0,
            pricing=pd.NaT,
            receipt=pd.NaT,
        )
        self.requests.append(event)
        if cfg.transfer == "locked":
            return
        if not requested:
            event["status"] = "no_whole_units" if self.units[a] < 1 else "at_target"
            return
        k = next(
            (
                i
                for i in range(a + 2, len(t.dates) - 1)
                if t.dates[i].weekday() < 4 and (t.dates[i + 1] - t.dates[i]).days == 1
            ),
            None,
        )
        if k is None:
            event["status"] = "unpriced_horizon"
            return
        if not t.fresh[k + 1] or (t.divisor[a : k + 2] != t.divisor[a]).any():
            event["status"] = "unpriced_or_conversion"
            return
        receipt = k + 5
        if cfg.transfer == "late_bank" and j + 1 < len(t.signals):
            receipt = max(receipt, t.loc[t.signals[j + 1]] + 1)
        amount = requested * t.nav[k + 1]
        self.sales[k] = amount
        self.units[k + 1 :] -= requested * t.divisor[a] / t.divisor[k + 1 :]
        if (self.units < -EPS).any():
            raise ArithmeticError("Negative fund units")
        if cfg.pledged:
            eligible = self.units[:-1].copy()
            eligible[a + 1 : k + 1] -= requested
            self.credit[a + 1 :] = (
                np.floor(np.maximum(0, eligible[a + 1 :])) * 0.90 * t.nav[a + 1 : -1]
            )
        arrived = self._schedule(k, receipt, amount, self.transfer)
        event.update(
            status="pending_end" if pd.isna(arrived) else "received",
            pricing=t.dates[k],
            receipt=arrived,
            proceeds=amount,
            sold=requested,
        )

    def _fill(self, row, plan, j):
        t, order, path = self.t, plan.order, plan.match
        entry, exit_fill = path.entry, path.exit
        a, b = t.loc[entry.date], t.loc[exit_fill.date]
        if not (
            t.loc[plan.date] < a < b <= t.ends[j]
            and path.dates.equals(t.dates[a : b + 1])
            and exit_fill.action == "exercise"
        ):
            raise ValueError("Expected non-overlapping monthly paths held to expiry")
        size = row["filled"] * order.unit
        entry_fee = entry.variable * size + entry.fixed
        expiry_fee = exit_fill.variable * size + exit_fill.fixed
        debit = -entry.gross * size + entry_fee
        settlement = exit_fill.gross * size - expiry_fee
        if debit <= 0 or row["signal_cash"] <= debit:
            raise ArithmeticError("Expected a fully funded debit spread")
        reference = size * sum(
            leg.sign * (end - first)
            for leg, first, end in zip(order.legs, entry.refs, exit_fill.refs, strict=True)
        )
        slip = size * (entry.slippage + exit_fill.slippage)
        pnl = path.pnl * size - path.lump
        _check_equal(pnl[-1], settlement - debit, "cash flows")
        _check_equal(pnl[-1], reference - slip - entry_fee - expiry_fee, "trade costs")
        self.cash_flow[a] -= debit
        c, basis = t.confirmation(b, self.config.clock)
        arrived = self._schedule(b, c, settlement, self.claim)
        self.increment[a : b + 1] = np.diff(np.r_[0.0, pnl])
        self.open_value[a:b] = pnl[:-1] + debit
        reserve = 1.5 * path.margin * size
        self.reserve[a : b + 1] = reserve
        spare = row["signal_cash"] - debit + self.credit[a : b + 1] - reserve
        deficits = np.flatnonzero(spare < -EPS)
        self.streak = self.streak + 1 if pnl[-1] < 0 else 0
        trigger = self.streak == 3 and not self.review
        self.review |= trigger
        row.update(
            entry=entry.date,
            expiry=exit_fill.date,
            confirmation=arrived,
            basis=basis,
            debit=debit,
            settlement=settlement,
            expiry_gross=exit_fill.gross * size,
            entry_fees=entry_fee,
            expiry_fees=expiry_fee,
            slippage=slip,
            reference_pnl=reference,
            net=pnl[-1],
            loss_streak=self.streak,
            first_review=trigger,
            held_days=len(pnl),
            missing_marks=int(path.missing.sum()),
            margin_min=spare.min(),
            deficit_days=len(deficits),
            worst_day=t.dates[a + spare.argmin()],
            first_deficit=t.dates[a + deficits[0]] if len(deficits) else pd.NaT,
            confirmation_outside=c >= len(t.dates),
            warning_80=row["gross_purchase"] + reserve.max() > 0.8 * row["signal_equity"] + EPS,
        )

    def run(self, plans, omit):
        t = self.t
        plans = list(plans)
        if [p.date for p in plans] != list(t.signals):
            raise ValueError("Need one plan for each first weekday session")
        cash, cursor = self.start, 0
        for j, p in enumerate(plans):
            i = t.loc[p.date]
            if p.s is not None and (
                p.s.cycle != "monthly"
                or p.s.symbol != "NIFTY"
                or not math.isclose(p.s.spot, t.spot[i], rel_tol=1e-10)
                or (self.rule != "reversal" and p.kind != self.rule)
            ):
                raise ValueError("Plan does not match the monthly rule or signal spot")
            cash += self.cash_flow[cursor : i + 1].sum()
            cursor = i + 1
            row = dict(
                sleeve=self.rule,
                signal=p.date,
                direction=p.kind,
                signal_equity=cash + self.units[i] * t.nav[i],
                signal_cash=cash,
                requested=0,
                intended=0,
                desk=0,
                filled=0,
                reason="",
                constraint="",
                attempted=pd.NaT,
                entry=pd.NaT,
                expiry=pd.NaT,
                confirmation=pd.NaT,
                basis="",
                claim_at_signal=self.claim[i] + self.transfer[i],
                confirmation_outside=False,
                lot_size=np.nan,
                long_strike=np.nan,
                short_strike=np.nan,
                limit=np.nan,
                collateral=np.nan,
                one_lot_cost=np.nan,
                admission_margin=np.nan,
                gross_purchase=np.nan,
                after_long=np.nan,
                expiry_gross=0.0,
                margin_min=np.nan,
                worst_day=pd.NaT,
                first_deficit=pd.NaT,
                debit=0.0,
                settlement=0.0,
                entry_fees=0.0,
                expiry_fees=0.0,
                slippage=0.0,
                reference_pnl=0.0,
                net=0.0,
                loss_streak=self.streak,
                first_review=False,
                held_days=0,
                missing_marks=0,
                deficit_days=0,
                warning_80=False,
            )
            self.rows.append(row)
            if i < self.block_until:
                row["reason"] = "pending"
            elif p.date == omit:
                row["reason"] = "omitted"
            elif self.config.halt and self.review:
                row["reason"] = "halt"
            else:
                _admit(row, p, t, self.credit)
                if row["filled"]:
                    self._fill(row, p, j)
                elif row["reason"] == "fund_block" and cash <= row["one_lot_cost"]:
                    self._request(row, j)

        settled = self.start + self.cash_flow.cumsum()
        fund = self.units * t.nav
        wealth = fund[1:] + settled + self.open_value + self.claim + self.transfer
        _check_equal(
            wealth,
            fund[1:] + self.sales.cumsum() + self.start + self.increment.cumsum(),
            "daily marks versus cumulative profit",
        )
        _check_equal(
            settled[t.dates.get_indexer(t.signals)],
            [r["signal_cash"] for r in self.rows],
            "cash available at signal",
        )
        available = settled + self.credit - self.reserve
        failed = (self.reserve > 0) & (available < -EPS)
        _check_equal(failed.sum(), sum(r["deficit_days"] for r in self.rows), "daily reserves")
        self.daily = pd.DataFrame(
            dict(
                units=self.units[1:],
                fund_value=fund[1:],
                settled_cash=settled,
                option_claim=self.claim,
                transfer_claim=self.transfer,
                open_value=self.open_value,
                collateral=self.credit,
                reserve=self.reserve,
                headroom=available,
                wealth=wealth,
                margin_failures=failed.astype(int),
                cash_failures=(settled + np.minimum(self.claim, 0) < -EPS).astype(int),
            ),
            index=t.dates,
        )
        for row, end in zip(self.rows, t.ends, strict=True):
            row.update(
                month_end=wealth[end],
                settled_end=settled[end],
                claim_end=self.claim[end] + self.transfer[end],
                fund_end=fund[end],
            )
        self.income = fund[-1] + self.sales.sum() - fund[0]
        # Reconstruct the holding from the sale log in opening-date units.
        # A sold unit earns the pricing day's return and no later return.
        comparable = t.nav / t.divisor
        remaining = self.units[0]
        earned = remaining * (comparable[-1] - comparable[0])
        for event in self.requests:
            if event["sold"]:
                k = t.loc[event["pricing"]] + 1
                sold = event["sold"] * t.divisor[k]
                remaining -= sold
                earned -= sold * (comparable[-1] - comparable[k])
        _check_equal(remaining / t.divisor[-1], self.units[-1], "terminal unit balance")
        _check_equal(earned, self.income, "income after redemptions")
        return self


def run_plans(sessions, plans, rule="reversal", config=Funding(), *, omit=None):
    """Replay a mapping of rule names to monthly execution.Schedule objects.

    Use make_plans or supply the monthly plans from Tape.match for the same
    sessions. Pass a signal date as omit to remove one intention and resize
    all subsequent trades.
    """
    if rule not in RULES:
        raise ValueError(f"Expected one of {RULES}")
    t = _Sessions(sessions)
    if omit is not None:
        omit = pd.Timestamp(omit)
        if omit not in t.signals:
            raise ValueError("Omission must refer to a signal date")
    names = SINGLE_RULES[:2] if rule == "split_drift" else (rule,)
    sleeve = replace(config, capital=config.capital / len(names))
    books = [_Book(t, sleeve, name).run(plans[name], omit) for name in names]
    daily = sum(b.daily for b in books)
    decisions = pd.DataFrame([r for b in books for r in b.rows])
    transfers = pd.DataFrame(
        [r for b in books for r in b.requests],
        columns="sleeve signal refusal cash requested status sold proceeds pricing receipt".split(),
    )
    capital = config.capital
    control, duty, remainder = _purchase(t, capital, config.fresh)
    daily["control"] = control[1:] * t.nav[1:] + remainder
    daily["gap"] = daily.wealth - daily.control
    daily["carried_nav"] = ~t.fresh[1:]
    equity = np.r_[capital, daily.wealth.to_numpy()]
    if (equity <= 0).any() or not np.isfinite(equity).all():
        raise ArithmeticError("Insolvent or nonfinite account")
    underwater = 1 - equity / np.maximum.accumulate(equity)
    daily["drawdown"] = underwater[1:]
    idx = np.arange(len(equity))
    duration = idx - np.maximum.accumulate(np.where(underwater < 1e-12, idx, 0))

    income = sum(b.income for b in books)
    idle = daily.control.iloc[-1] - capital + duty - income
    pledge = sum(b.pledge for b in books)
    issue = sum(b.duty for b in books)
    net = decisions.net.sum()
    gap = daily.gap.iloc[-1]
    _check_equal(gap, net - idle - pledge + duty - issue, "terminal opportunity cost")
    m = len(t.ends)
    last = daily.iloc[-1]
    summary = dict(
        rule=rule,
        **asdict(config),
        months=m,
        signals=len(decisions),
        fills=int((decisions.filled > 0).sum()),
        lots=int(decisions.filled.sum()),
        depth_cuts=int((decisions.requested > decisions.intended).sum()),
        desk_cuts=int(((decisions.desk > 0) & (decisions.desk < decisions.intended)).sum()),
        desk_blocks=int((decisions.reason == "desk_block").sum()),
        funding_blocks=int((decisions.reason == "fund_block").sum()),
        funding_cuts=int((decisions.reason == "fund_reduce").sum()),
        pending_skips=int((decisions.reason == "pending").sum()),
        halt_skips=int((decisions.reason == "halt").sum()),
        indexed_fallbacks=int((decisions.basis == "indexed_fallback").sum()),
        claims_outside=int(decisions.confirmation_outside.sum()),
        carried_marks=int(daily.carried_nav.sum()),
        held_days=int(decisions.held_days.sum()),
        reviews=int(decisions.first_review.sum()),
        first_confirmed_review=decisions.loc[decisions.first_review, "confirmation"].min(),
        missing_marks=int(decisions.missing_marks.sum()),
        warning_80=int(decisions.warning_80.sum()),
        margin_fail_days=int(daily.margin_failures.sum()),
        cash_fail_days=int(daily.cash_failures.sum()),
        first_deficit=decisions.first_deficit.min(),
        margin_min=decisions.margin_min.min(),
        cash_min_after_long=decisions.after_long.min(),
        peak_margin=daily.reserve.max(),
        feasible=not (daily.margin_failures.any() or daily.cash_failures.any()),
        cash_rejections=len(transfers),
        redemptions=int((transfers.sold > 0).sum()),
        total_redeemed=transfers.proceeds.sum(),
        cash_start=sum(b.start for b in books),
        units_start=sum(b.units[0] for b in books),
        units_end=last.units,
        cash_end=last.settled_cash,
        unconfirmed=last.option_claim + last.transfer_claim,
        reference_pnl=decisions.reference_pnl.sum(),
        slippage=decisions.slippage.sum(),
        fees=decisions.entry_fees.sum() + decisions.expiry_fees.sum(),
        options_net=net,
        unit_income=income,
        idle_cost=idle,
        pledge=pledge,
        issue_duty=issue,
        control_duty=duty,
        wealth=last.wealth,
        control=last.control,
        gap=gap,
        cagr=(last.wealth / capital) ** (12 / m) - 1,
        control_cagr=(last.control / capital) ** (12 / m) - 1,
        max_drawdown=underwater.max(),
        longest_underwater=int(duration.max()),
        final_underwater=int(duration[-1]),
        min_equity=equity.min(),
    )
    return Result(daily, decisions, transfers, summary)


def simulate(sessions, chain, rule="reversal", config=Funding(), *, variant="base", omit=None):
    """Construct plans from session and closing bar frames, then run a single rule."""
    return run_plans(sessions, make_plans(sessions, chain, variant), rule, config, omit=omit)


def compare(sessions, chain, config=Funding(), *, variant="base"):
    """Compare three independent accounts and the equal initial split."""
    plans = make_plans(sessions, chain, variant)
    return pd.DataFrame([run_plans(sessions, plans, r, config).summary for r in RULES])


def omissions(sessions, plans, rule="reversal", config=Funding()):
    """Drop one filled intention at a time. The later decisions stay endogenous."""
    if rule not in SINGLE_RULES:
        raise ValueError("Omit from a single sleeve at a time")
    base = run_plans(sessions, plans, rule, config)
    rows = []
    for row in base.decisions.loc[base.decisions.filled > 0].itertuples():
        trial = run_plans(sessions, plans, rule, config, omit=row.signal)
        fixed = base.summary["gap"] - row.net
        after = base.decisions.signal > row.signal
        changed = (base.decisions.filled[after] != trial.decisions.filled[after]).sum()
        _check_equal(
            base.daily.wealth.loc[: row.signal],
            trial.daily.wealth.loc[: row.signal],
            "pre-omission equity",
        )
        rows.append(
            dict(
                signal=row.signal,
                missed_net=row.net,
                fixed_gap=fixed,
                adjusted_gap=trial.summary["gap"],
                later_change=trial.summary["gap"] - fixed,
                later_tickets=int(changed),
                feasible=trial.summary["feasible"],
            )
        )
    return pd.DataFrame(
        rows,
        columns=(
            "signal missed_net fixed_gap adjusted_gap later_change later_tickets feasible".split()
        ),
    )


def paired(sessions, plans, config=Funding(), *, block=3, draws=19_999, seed=1729):
    """Joint circular block bootstrap of monthly relative log wealth increments."""
    if not isinstance(block, int) or block < 1 or not isinstance(draws, int) or draws < 1:
        raise ValueError("Require positive integer block and draw counts")
    t = _Sessions(sessions)
    runs = {r: run_plans(sessions, plans, r, config) for r in RULES}
    if not all(x.summary["feasible"] for x in runs.values()):
        raise ValueError("Exclude accounts with daily funding failures from comparisons")
    alternatives = ("control", "bull_call", "bear_put", "split_drift")
    levels = np.column_stack(
        [
            runs["reversal"].daily.wealth,
            runs["reversal"].daily.control,
            *(runs[r].daily.wealth for r in alternatives[1:]),
        ]
    )[t.ends]
    months = len(levels)
    if block > months:
        raise ValueError("Block length exceeds observed months")
    log_returns = np.diff(np.log(np.vstack([np.full(5, config.capital), levels])), axis=0)
    advantage = log_returns[:, :1] - log_returns[:, 1:]
    point = advantage.mean(axis=0) * 1200
    _check_equal(point, np.log(levels[-1, 0] / levels[-1, 1:]) * 1200 / months, "compounding")
    rng = np.random.default_rng(seed)
    samples = np.empty((draws, len(alternatives)))
    for first in range(0, draws, 1000):
        chunk = samples[first : first + 1000]
        starts = rng.integers(months, size=(len(chunk), math.ceil(months / block), 1))
        indices = (starts + np.arange(block)).reshape(len(chunk), -1)[:, :months] % months
        chunk[:] = 1200 * advantage[indices].mean(axis=1)
    lower, upper = np.quantile(samples, [0.025, 0.975], axis=0)
    shift = np.quantile((samples - point).max(axis=1), 0.95)
    return pd.DataFrame(
        dict(
            comparison=alternatives,
            months=months,
            block=block,
            draws=draws,
            annual_log_pp=point,
            marginal_p025=lower,
            marginal_p975=upper,
            simultaneous_lower=point - shift,
            monthly_better=(advantage > 1e-12).sum(axis=0),
            fraction_positive=(samples > 0).mean(axis=0),
            fraction_all_positive=(samples.min(axis=1) > 0).mean(),
        )
    )


def synthetic_inputs():
    """Invent all observations, including the calendar. No external files."""
    dates = pd.bdate_range("2030-12-23", "2031-12-31")
    i = np.arange(len(dates))
    warmup = dates.year == 2030
    spot = 10_000 + 370 * np.sin(i / 9) + 90 * np.sin(i / 4) + 0.35 * i
    sessions = pd.DataFrame(
        dict(
            date=dates,
            warmup=warmup.astype(int),
            spot=spot,
            nav=103.0 * 1.00016**i,
            settlement=pd.NaT,
        )
    )
    bars = []
    for month in range(1, 13):
        indices = np.flatnonzero(~warmup & (dates.month == month))
        expiry = dates[indices[-1]]
        # Two late transfers illustrate why a signed terminal claim cannot be spent.
        lag = 2 if month in (2, 7) else 1
        sessions.at[indices[-1], "settlement"] = expiry + pd.offsets.BDay(lag)
        atm = round(spot[indices[0]] / 100) * 100
        for pos in indices[:-1]:
            scale = 380 * math.sqrt((expiry - dates[pos]).days / 30)
            for strike in range(atm - 400, atm + 401, 100):
                distance = spot[pos] - strike
                for right, sign in (("CE", 1), ("PE", -1)):
                    price = (math.hypot(distance, scale) + sign * distance) / 2
                    bars.append(
                        (
                            dates[pos],
                            expiry,
                            right,
                            strike,
                            round(price, 2),
                            250 if month == 4 else 1_200,
                            40_000,
                            50,
                        )
                    )
    chain = pd.DataFrame(bars, columns="date expiry right strike close volume oi lot".split())
    return sessions, chain
