"""Opening and short repurchase cash checks for a protected debit spread."""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor
from typing import Literal

from ._amounts import Credit, integer


@dataclass(frozen=True)
class Tariff:
    """Invent or supply all-in rates. Fixed paise per executed order plus turnover ppm."""

    per_order: int
    buy_ppm: int
    sell_ppm: int

    def __post_init__(self) -> None:
        for key in ("per_order", "buy_ppm", "sell_ppm"):
            integer(key, getattr(self, key))

    def fees(self, orders: int, bought: int, sold: int) -> Fraction:
        integer("orders", orders, 1)
        integer("bought", bought)
        integer("sold", sold)
        variable = bought * self.buy_ppm + sold * self.sell_ppm
        return self.per_order * orders + Fraction(variable, 1_000_000)


@dataclass(frozen=True, kw_only=True)
class Ticket:
    """Full intended order. Prices and width are per unit, resources cover all lots."""

    lots: int
    lot_size: int
    long_price: int
    short_price: int
    width: int
    long_limit: int
    debit_limit: int
    cash: int
    wealth: int
    reserve: int
    pledge: int
    tariff: Tariff
    tick: int = 5
    cushion: int = 6_000

    def __post_init__(self) -> None:
        for key in ("lots", "lot_size", "tick", "width", "long_limit", "debit_limit"):
            integer(key, getattr(self, key), 1)
        for key in ("cash", "wealth", "reserve", "pledge", "cushion"):
            integer(key, getattr(self, key))
        self.check_price(self.long_price)
        self.check_price(self.short_price)
        debit = self.long_price - self.short_price
        if (
            not 0 < debit < self.width
            or debit > self.debit_limit
            or self.long_price > self.long_limit
        ):
            raise ValueError("opening prices violate the debit, width or long limit")
        if self.cash + self.pledge > self.wealth:
            raise ValueError("cash and usable pledged assets exceed wealth")
        if not isinstance(self.tariff, Tariff):
            raise ValueError("a tariff is required")

        # The opening must work at full size without reusing the sale proceeds.
        if self.cash < self.opening_required:
            raise ValueError("insufficient opening cash or collateral")
        gross = self.opening_gross
        if (
            25 * (gross + self.cushion) > self.wealth
            or 5 * (gross + self.reserve) > 4 * self.wealth
        ):
            raise ValueError("full opening exceeds the purchase or commitment budget")

    @property
    def opening_gross(self) -> Fraction:
        units = self.lots * self.lot_size
        bought = self.long_price * units
        return bought + self.tariff.fees(2, bought, self.short_price * units)

    @property
    def opening_required(self) -> int:
        """Minimum whole paise required on the broker ledger before opening."""
        gross = self.opening_gross
        return max(floor(gross) + 1, ceil(gross + self.reserve - self.pledge))

    def check_price(self, price: int) -> None:
        integer("price", price, 1)
        if price % self.tick:
            raise ValueError("price is off the tick grid")


@dataclass(frozen=True)
class Cover:
    """Intermediate requirements, before selling any protective lots."""

    principal: int
    sale_premium: int
    fees: Fraction
    strict_cash: int
    reserve_cash: int
    credit: Credit

    @property
    def required(self) -> int:
        return max(self.strict_cash, self.reserve_cash)


def cover(
    ticket: Ticket,
    written_lots: int,
    repurchase_price: int,
    *,
    convention: Literal["principal", "reserved"] = "reserved",
) -> Cover:
    """Check one independent repurchase after the unfilled balance is terminal.

    Candidate prices below the sale are allowed. Reuse can pay at most the
    repurchase principal, even when the premium received exceeds that amount.
    """
    integer("written_lots", written_lots, 1)
    if written_lots > ticket.lots:
        raise ValueError("written lots exceed protection")
    ticket.check_price(repurchase_price)
    long_cost = ticket.long_price * ticket.lots * ticket.lot_size
    units = written_lots * ticket.lot_size
    premium = ticket.short_price * units
    buyback = repurchase_price * units
    principal = long_cost + buyback
    if convention == "reserved":
        fees = ticket.tariff.fees(3, principal, premium)
        reserve_cash = max(0, ceil(principal + fees + ticket.reserve - ticket.pledge))
    elif convention == "principal":
        fees = Fraction(0)
        reserve_cash = 0
    else:
        raise ValueError("unknown cover convention")

    # One millionth of a paisa is 10^-8 rupees. The ppm tariff is exact on
    # this grid, so no intermediate rounding is needed before either test.
    strict_cash = floor(principal + fees) + 1
    needed = max(0, strict_cash - ticket.cash, reserve_cash - ticket.cash)
    return Cover(
        principal,
        premium,
        fees,
        strict_cash,
        reserve_cash,
        Credit(needed, min(premium, buyback)),
    )
