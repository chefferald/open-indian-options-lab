"""Replay a fixed cash ledger under forecast withdrawals and one posting disruption."""

from collections import defaultdict
from collections.abc import Sequence
from csv import DictReader
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor
from typing import Literal, Self, TextIO

from ._amounts import Credit, ceil_div, integer


@dataclass(frozen=True)
class Session:
    """Unswept close cash and limits on cash outside the broker, all in paise."""

    settled: int
    check_cap: int
    close_cap: int
    sweep_floor: int = 0
    wait: int = 1

    def __post_init__(self) -> None:
        integer("settled", self.settled)
        integer("check_cap", self.check_cap, None)
        integer("close_cap", self.close_cap, None)
        integer("sweep_floor", self.sweep_floor)
        integer("wait", self.wait, 1)
        if not self.check_cap <= self.close_cap <= self.settled:
            raise ValueError("require check_cap <= close_cap <= settled")
        if self.sweep_floor > self.settled:
            raise ValueError("sweep_floor exceeds total cash")

    @classmethod
    def from_balances(
        cls,
        settled: int,
        margin: int,
        pledged_assets: int,
        *,
        intraday_cap: int | None = None,
        sweep: bool = False,
        wait: int = 1,
        assessment_bp: int = 9_000,
        usable_bp: int = 9_000,
    ) -> Self:
        """Apply an illustrative retention formula and 1.5 times overnight margin.

        Supply the whole-unit asset value before haircut. Changing usable
        credit need not affect the assessment used for cash retention.
        """
        integer("settled", settled)
        integer("margin", margin)
        integer("pledged_assets", pledged_assets)
        integer("assessment_bp", assessment_bp)
        integer("usable_bp", usable_bp)
        if max(assessment_bp, usable_bp) > 10_000 or type(sweep) is not bool:
            raise ValueError("invalid haircut assumptions or sweep flag")
        if intraday_cap is not None:
            integer("intraday_cap", intraday_cap, None)
        assessed = Fraction(pledged_assets * assessment_bp, 10_000)
        usable = Fraction(pledged_assets * usable_bp, 10_000)
        hold_cash = max(0, ceil(Fraction(3 * margin, 2) - usable))
        close_cap = settled - hold_cash
        check_cap = close_cap if intraday_cap is None else min(intraday_cap, close_cap)
        retention = Fraction(margin, 2) + max(0, Fraction(7 * margin, 4) - assessed)
        sweep_floor = max(0, settled - floor(retention)) if sweep else 0
        return cls(settled, check_cap, close_cap, sweep_floor, wait)


def read_sessions(source: TextIO) -> list[Session]:
    """Adapt an ordered per-book CSV with no calendar gaps in the session index."""
    reader = DictReader(source)
    if reader.fieldnames != ["session", "settled", "check_cap", "close_cap", "sweep_floor", "wait"]:
        raise ValueError("unexpected ledger header")
    sessions = []
    for record in reader:
        if None in record or None in record.values():
            raise ValueError("wrong column count")
        if int(record.pop("session")) != len(sessions):
            raise ValueError("missing, duplicate or out-of-order session")
        sessions.append(Session(**{key: int(value) for key, value in record.items()}))
    if not sessions:
        raise ValueError("empty ledger")
    return sessions


@dataclass(frozen=True)
class Notice:
    """Information known at the signal, including a possibly incorrect forecast."""

    signal: int
    entry: int
    prior_assets: int
    pledge: int = 0
    expect_sweep: bool = False
    pending: bool = False

    def __post_init__(self) -> None:
        for key in ("signal", "entry", "prior_assets", "pledge"):
            integer(key, getattr(self, key))
        if self.pledge > self.prior_assets or self.entry <= self.signal:
            raise ValueError("invalid pledge or entry session")
        if type(self.expect_sweep) is not bool or type(self.pending) is not bool:
            raise ValueError("expect_sweep and pending must be booleans")

    def target(self, settled: int, policy: str) -> int:
        """Budget at the signal, rounded up once and limited by owned cash."""
        integer("settled", settled)
        wealth = settled + self.prior_assets
        purchase = ceil_div(wealth, 25)
        if policy == "commitment":
            purchase = max(purchase, ceil_div(4 * wealth, 5) - self.pledge)
        elif policy != "purchase":
            raise ValueError("unknown policy")
        return 0 if self.pending else min(settled, purchase)


@dataclass(frozen=True)
class PostingShock:
    entry: int
    mode: Literal["after_checks", "next_session", "cancel"]

    def __post_init__(self) -> None:
        integer("entry", self.entry)
        if self.mode not in ("after_checks", "next_session", "cancel"):
            raise ValueError("unknown posting disruption")


@dataclass(frozen=True)
class FundingDay:
    """Balances after the last completed event, including a failing check if any."""

    session: int
    target: int | None
    committed: int
    scheduled: Credit | None
    posted_before: int
    posted_after: int
    withdrawn: int
    outside: int
    eligible: int
    locked: int
    in_flight: int

    @property
    def outside_at_check(self) -> int:
        """Deduct this close's sweep and restore any credit that arrived too late."""
        return self.outside - self.withdrawn + self.posted_after


@dataclass(frozen=True)
class Failure:
    session: int
    stage: Literal["check", "close"]
    gap: int


@dataclass(frozen=True)
class FundingRun:
    days: tuple[FundingDay, ...]
    failure: Failure | None


def simulate_funding(
    sessions: Sequence[Session],
    notices: Sequence[Notice],
    *,
    policy: Literal["purchase", "commitment"] = "purchase",
    shock: PostingShock | None = None,
) -> FundingRun:
    """Begin fully at the broker. Stop at the first unmet fixed obligation.

    Indices count supplied sessions. The forecast is explicit and independent
    of the actual withdrawal floors. No decision uses the future check caps.
    """
    if not sessions or policy not in ("purchase", "commitment"):
        raise ValueError("need a ledger and a known policy")
    previous = -1
    for plan in notices:
        if plan.signal <= previous or plan.entry >= len(sessions):
            raise ValueError("notices must be ordered, disjoint and in range")
        previous = plan.entry
    signals = {n.signal: n for n in notices}
    entries = {n.entry for n in notices}
    if shock is not None and shock.entry not in entries:
        raise ValueError("disruption must refer to a planned entry")

    days = []
    due: dict[int, int] = defaultdict(int)
    outside = eligible = locked = in_flight = 0
    failure = None
    for i, row in enumerate(sessions):
        matured = due.pop(i, 0)
        eligible += matured
        locked -= matured
        posted_before = posted_after = withdrawn = committed = 0
        target = scheduled = None

        # A delayed posting remains unavailable for any other instruction.
        if shock and i == shock.entry + 1 and shock.mode == "next_session":
            posted_before = in_flight
            outside -= posted_before
            in_flight = 0

        if i in entries:
            scheduled = Credit(max(0, outside - row.check_cap), in_flight)
            mode = shock.mode if shock and i == shock.entry else None
            if mode == "cancel":
                eligible += in_flight
                in_flight = 0
            elif mode is None:
                posted_before = in_flight
                outside -= posted_before
                in_flight = 0

        if outside > row.check_cap:
            failure = Failure(i, "check", outside - row.check_cap)
        else:
            if shock and i == shock.entry and shock.mode == "after_checks":
                posted_after = in_flight
                outside -= posted_after
                in_flight = 0

            # At a flat signal a forecast sweep removes all broker cash.
            # The money from that sweep cannot fund this same instruction.
            if i in signals:
                plan = signals[i]
                target = plan.target(row.settled, policy)
                retained = 0 if plan.expect_sweep else row.settled - outside
                committed = min(eligible, max(0, target - retained))
                eligible -= committed
                in_flight += committed

            withdrawn = max(0, row.sweep_floor - outside)
            if withdrawn:
                due[i + row.wait] += withdrawn
                outside += withdrawn
                locked += withdrawn
            if outside > row.close_cap:
                failure = Failure(i, "close", outside - row.close_cap)

        if outside != eligible + locked + in_flight or min(eligible, locked, in_flight) < 0:
            raise ArithmeticError("unreconciled bank balance")
        days.append(
            FundingDay(
                i,
                target,
                committed,
                scheduled,
                posted_before,
                posted_after,
                withdrawn,
                outside,
                eligible,
                locked,
                in_flight,
            )
        )
        if failure:
            break

    return FundingRun(tuple(days), failure)
