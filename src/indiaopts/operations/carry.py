"""Conditional overnight costs on fixed holdings, with no feedback into balances."""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from typing import Literal

from ._amounts import integer


@dataclass(frozen=True)
class Overnight:
    """One close followed by an open position overnight in one segregated book."""

    session: int
    nights: int
    margin: int
    pledge: int
    cash: int

    def __post_init__(self) -> None:
        integer("session", self.session)
        integer("nights", self.nights, 1)
        integer("margin", self.margin, 1)
        integer("pledge", self.pledge)
        integer("cash", self.cash)


@dataclass(frozen=True)
class Exposure:
    """Exact aggregate balances. Fractions preserve half-paise under scaled margin."""

    days: int
    charged_days: int
    peak_paise: Fraction
    paise_days: Fraction

    def charge(self, daily_rate: Fraction) -> int:
        """Simple interest. Round the combined positive fee once, half up."""
        if not isinstance(daily_rate, Fraction) or daily_rate < 0:
            raise ValueError("daily_rate must be a nonnegative Fraction")
        return int(self.paise_days * daily_rate + Fraction(1, 2))

    def break_even_bp(self, gap: int) -> int | None:
        """Whole annual bp needed for an unrounded charge to reach gap paise."""
        integer("gap", gap, None)
        if gap <= 0:
            return 0
        if not self.paise_days:
            return None
        return ceil(gap * 365 * 10_000 / self.paise_days)


def exposure(
    *books: Sequence[Overnight],
    basis: Literal["indexed", "calendar"],
    usage: Literal["cash_first", "pledge_first", "ceiling"],
    scale_bp: int = 10_000,
) -> Exposure:
    """Compute usage per book, then combine simultaneous balances on a common index."""
    integer("scale_bp", scale_bp)
    if scale_bp not in (10_000, 15_000):
        raise ValueError("scale margin at 1 or 1.5")
    if basis not in ("indexed", "calendar") or usage not in (
        "cash_first",
        "pledge_first",
        "ceiling",
    ):
        raise ValueError("unknown day count or utilization rule")
    if not books:
        raise ValueError("supply at least one book, even if empty")

    nights: dict[int, int] = {}
    amounts: dict[int, Fraction] = {}
    for book in books:
        last = -1
        for row in book:
            if row.session <= last:
                raise ValueError("a book needs strictly increasing sessions")
            last = row.session
            if nights.setdefault(last, row.nights) != row.nights:
                raise ValueError("books disagree on the interval length")
            reserve = Fraction(row.margin * scale_bp, 10_000)
            if reserve > row.cash + row.pledge:
                raise ValueError("unfunded reserve in an individual book")
            if usage == "cash_first":
                used = max(Fraction(0), reserve - row.cash)
            elif usage == "pledge_first":
                used = min(reserve, Fraction(row.pledge))
            else:
                used = Fraction(row.pledge)
            amounts[last] = amounts.get(last, Fraction(0)) + used

    days = charged_days = 0
    total = Fraction(0)
    for session, amount in amounts.items():
        count = nights[session] if basis == "calendar" else 1
        days += count
        if amount:
            charged_days += count
        total += count * amount
    return Exposure(days, charged_days, max(amounts.values(), default=Fraction(0)), total)
