"""Compare two minute labels on fixed option intents. See docs/paired.md.

Input amounts are integer paise per unit. Output medians are in points.
The acceptance flags belong to the caller's frozen model. No orders are simulated.
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TextIO

CLOCKS = ("15:15", "15:20")
SCREENS = ("close", "bar", "terms")
FIELDS = (
    "strategy",
    "stamp",
    "expiry",
    "right",
    "strike",
    "side",
    "units",
    "tick",
    "daily_close",
    "daily_ok",
    "minute_ok",
    "preopen",
    "open",
    "high",
    "low",
    "close",
    "volume",
)
_ZERO = Decimal(0)
_INF = Decimal("Infinity")


def _positive(*values: int) -> bool:
    return all(type(v) is int and v > 0 for v in values)


@dataclass(frozen=True)
class Bar:
    open: int
    high: int
    low: int
    close: int
    volume: int

    def __post_init__(self):
        if not _positive(self.open, self.high, self.low, self.close) or not (
            self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high
        ):
            raise ValueError("Expected positive coherent OHLC")
        if type(self.volume) is not int or self.volume < 0:
            raise ValueError("Volume must be a nonnegative integer in units")


@dataclass(frozen=True)
class Leg:
    """One intended contract at one clock. Side is +1 for long and -1 for short."""

    strategy: str
    stamp: datetime
    expiry: date
    right: str
    strike: int
    side: int
    units: int
    tick: int
    daily_close: int | None
    daily_ok: bool
    minute_ok: bool
    preopen: bool
    bar: Bar | None

    def __post_init__(self):
        if not self.strategy or self.strategy.strip() != self.strategy:
            raise ValueError("Provide a nonempty strategy without surrounding whitespace")
        if (
            self.stamp.utcoffset() != timedelta(hours=5, minutes=30)
            or self.stamp.second
            or self.stamp.microsecond
            or self.clock not in CLOCKS
        ):
            raise ValueError("Expected 15:15 or 15:20 at +05:30, on the minute")
        if self.expiry < self.stamp.date() or self.right not in ("C", "P"):
            raise ValueError("Expired contract or unknown option right")
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("Side must be 1 or -1")
        if not _positive(self.strike, self.units, self.tick):
            raise ValueError("Strike, units and tick must be positive integers")
        if not all(type(v) is bool for v in (self.daily_ok, self.minute_ok, self.preopen)):
            raise ValueError("Expected boolean flags")
        if self.daily_close is not None and not _positive(self.daily_close):
            raise ValueError("Daily close must be positive when supplied")
        if self.daily_ok and self.daily_close is None:
            raise ValueError("Accepted daily reference requires a close")
        if self.minute_ok and (self.bar is None or self.bar.volume == 0):
            raise ValueError("Accepted minute requires a positive-volume bar")

    @property
    def clock(self) -> str:
        return self.stamp.strftime("%H:%M")


def _parse(row: list[str]) -> Leg:
    if len(row) != len(FIELDS):
        raise ValueError("Unexpected field count")
    strategy, stamp, expiry, right, strike, side, units, tick, daily, *rest = row
    flags, prices = rest[:3], rest[3:]
    if any(v not in ("0", "1") for v in flags):
        raise ValueError("Flags must be 0 or 1")
    when = datetime.fromisoformat(stamp)
    end = date.fromisoformat(expiry)
    if when.isoformat() != stamp or end.isoformat() != expiry:
        raise ValueError("Use ISO dates and a timestamp with seconds and offset")

    def integer(value: str) -> int:
        if not re.fullmatch(r"-?[0-9]+", value):
            raise ValueError("Expected an integer")
        return int(value)

    return Leg(
        strategy,
        when,
        end,
        right,
        integer(strike),
        integer(side),
        integer(units),
        integer(tick),
        integer(daily) if daily else None,
        *(v == "1" for v in flags),
        Bar(*map(integer, prices)) if any(prices) else None,
    )


def read_legs(source: str | Path | TextIO) -> list[Leg]:
    """Read a normalized local CSV or text stream. See FIELDS for column order."""
    if isinstance(source, (str, Path)):
        with Path(source).open(encoding="utf-8-sig", newline="") as stream:
            return read_legs(stream)
    reader = csv.reader(source, strict=True)
    if tuple(next(reader, [])) != FIELDS:
        raise ValueError("Expected header " + ",".join(FIELDS))
    result = []
    for row in reader:
        try:
            result.append(_parse(row))
        except ValueError as exc:
            raise ValueError(f"Line {reader.line_num} — {exc}") from exc
    return result


@dataclass(frozen=True)
class Estimate:
    """Sign counts and median use trusted observations. Bounds use all members."""

    members: int
    negative: int
    zero: int
    positive: int
    median: Decimal | None
    lower: Decimal | None
    upper: Decimal | None

    @property
    def trusted(self) -> int:
        return self.negative + self.zero + self.positive

    @property
    def sign(self) -> str:
        if self.lower is None or self.upper is None:
            return "empty"
        if self.upper < 0:
            return "negative"
        return "positive" if self.lower > 0 else "ambiguous"


@dataclass(frozen=True)
class Support:
    """Containment of the daily reference in fully screened minute ranges."""

    assessed: int
    net_inside: int
    legs_inside: int


@dataclass(frozen=True)
class Report:
    strategy: str | None  # None pools all strategies, keeping repeated uses.
    cohort: str
    screen: str
    intents: int
    early: Estimate
    late: Estimate
    paired: Estimate
    early_support: Support
    late_support: Support
    deletions: dict[date, Estimate]

    @property
    def only_early(self) -> int:
        return self.early.members - self.paired.members

    @property
    def only_late(self) -> int:
        return self.late.members - self.paired.members

    @property
    def neither(self) -> int:
        return self.intents - self.paired.members - self.only_early - self.only_late


@dataclass(frozen=True)
class _Reference:
    gap: Decimal
    size: bool
    screens: frozenset[str]
    net_inside: bool
    legs_inside: bool

    def bounds(self, screen: str) -> tuple[Decimal, Decimal]:
        return (self.gap, self.gap) if screen in self.screens else (_ZERO, _INF)


def _reference(legs: list[Leg]) -> _Reference | None:
    if not (legs[0].daily_ok and legs[0].minute_ok):
        return None
    daily = minute = lower = upper = 0
    size = close = full = inside = True
    for leg in legs:
        bar, price = leg.bar, leg.daily_close
        if bar is None or price is None:
            raise ValueError("Incomplete accepted reference")
        daily += leg.side * price
        minute += leg.side * bar.close
        lower += bar.low if leg.side > 0 else -bar.high
        upper += bar.high if leg.side > 0 else -bar.low
        inside &= bar.low <= price <= bar.high
        size &= bar.volume >= leg.units
        close &= bar.close % leg.tick == 0
        full &= all(x % leg.tick == 0 for x in (bar.open, bar.high, bar.low, bar.close))
    screens = set()
    if close:
        screens.add("close")
    if full:
        screens.add("bar")
        if all(leg.preopen for leg in legs):
            screens.add("terms")
    gap = Decimal(abs(minute - daily)) / 100
    return _Reference(gap, size, frozenset(screens), lower <= daily <= upper, inside)


type _Pair = tuple[date, _Reference | None, _Reference | None]


def _match(legs: Iterable[Leg]) -> dict[str, list[_Pair]]:
    # A shared contract must have a single history, even across strategies.
    daily, bars, intents, accepted = {}, {}, {}, {}
    book = defaultdict(dict)
    for leg in legs:
        day = leg.stamp.date()
        contract = (leg.expiry, leg.right, leg.strike)
        key = (leg.strategy, day)
        label = (*key, leg.clock)
        metadata = (leg.daily_close, leg.tick, leg.preopen)
        if daily.setdefault((day, contract), metadata) != metadata:
            raise ValueError("Inconsistent daily reference or terms for a shared contract")
        if bars.setdefault((leg.stamp, contract), leg.bar) != leg.bar:
            raise ValueError("Conflicting minute bars for a shared contract")
        intent = (leg.units, leg.daily_ok)
        if intents.setdefault(key, intent) != intent:
            raise ValueError("Inconsistent units or daily acceptance within an intent")
        if accepted.setdefault(label, leg.minute_ok) != leg.minute_ok:
            raise ValueError("Inconsistent minute acceptance across legs")
        if contract in book[label]:
            raise ValueError("Duplicate contract in an intent at one clock")
        book[label][contract] = leg
    if not intents:
        raise ValueError("Expected at least one intent")

    result = defaultdict(list)
    for strategy, day in sorted(intents):
        early, late = (book[strategy, day, clock] for clock in CLOCKS)
        if early.keys() != late.keys() or any(early[k].side != late[k].side for k in early):
            raise ValueError("Both clocks must list identical contracts and sides")
        result[strategy].append(
            (day, _reference(list(early.values())), _reference(list(late.values())))
        )
    return dict(result)


class _Ordered:
    """Sort once, then skip all rows for a day when finding either middle rank."""

    def __init__(self, entries: Iterable[tuple[Decimal, date]]):
        self.values = []
        self.positions = defaultdict(list)
        for value, day in sorted(entries):
            self.positions[day].append(len(self.values))
            self.values.append(value)

    def median(self, omit: date | None) -> Decimal | None:
        skipped = self.positions.get(omit, ())
        n = len(self.values) - len(skipped)
        if not n:
            return None

        def retained(rank: int) -> Decimal:
            for pos in skipped:
                if pos > rank:
                    break
                rank += 1
            return self.values[rank]

        return (retained((n - 1) // 2) + retained(n // 2)) / 2


def _estimates(
    intervals: list[tuple[date, Decimal, Decimal]], *, by_day: bool = False
) -> tuple[Estimate, dict[date, Estimate]]:
    lower = _Ordered((lo, day) for day, lo, hi in intervals)
    upper = _Ordered((hi, day) for day, lo, hi in intervals)
    exact = _Ordered((lo, day) for day, lo, hi in intervals if lo == hi)
    counts = Counter()
    for day, lo, hi in intervals:
        if lo == hi:
            sign = (lo > 0) - (lo < 0)
            counts[day, sign] += 1
            counts[None, sign] += 1

    def estimate(omit: date | None = None) -> Estimate:
        signs = [counts[None, i] - (counts[omit, i] if omit else 0) for i in (-1, 0, 1)]
        return Estimate(
            len(intervals) - len(lower.positions.get(omit, ())),
            *signs,
            exact.median(omit),
            lower.median(omit),
            upper.median(omit),
        )

    days = sorted(lower.positions) if by_day else ()
    return estimate(), {day: estimate(day) for day in days}


def _clock(rows: list[tuple[date, _Reference]], screen: str) -> tuple[Estimate, Support]:
    estimate, _ = _estimates([(day, *r.bounds(screen)) for day, r in rows])
    valid = [r for _, r in rows if "bar" in r.screens and screen in r.screens]
    return estimate, Support(
        len(valid), sum(r.net_inside for r in valid), sum(r.legs_inside for r in valid)
    )


def compare(legs: Iterable[Leg]) -> list[Report]:
    """Audit each strategy, then pool. Each strategy-date gets one vote."""
    groups = _match(legs)
    reports = []
    pooled = [row for rows in groups.values() for row in rows]
    for strategy, rows in [*groups.items(), (None, pooled)]:
        for cohort in ("ordinary", "size"):
            early, late, common = [], [], []
            for day, a, b in rows:
                left = a is not None and (cohort == "ordinary" or a.size)
                right = b is not None and (cohort == "ordinary" or b.size)
                if left:
                    early.append((day, a))
                if right:
                    late.append((day, b))
                if left and right:
                    common.append((day, a, b))
            for screen in SCREENS:
                first, first_support = _clock(early, screen)
                second, second_support = _clock(late, screen)
                differences = []
                for day, a, b in common:
                    low_a, high_a = a.bounds(screen)
                    low_b, high_b = b.bounds(screen)
                    differences.append((day, low_b - high_a, high_b - low_a))
                paired, deletions = _estimates(differences, by_day=True)
                reports.append(
                    Report(
                        strategy,
                        cohort,
                        screen,
                        len(rows),
                        first,
                        second,
                        paired,
                        first_support,
                        second_support,
                        deletions,
                    )
                )
    return reports
