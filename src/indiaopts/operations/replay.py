"""Offline reconciliation of one partially written, fully protected ticket."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from ._amounts import integer
from .buyback import Ticket, cover

Leg = Literal["protect", "write", "cover", "release"]


@dataclass(frozen=True)
class Quote:
    leg: Leg
    bid: int
    ask: int
    depth_lots: int  # on the side used by this leg


@dataclass(frozen=True)
class Fill:
    leg: Leg
    ref: str  # unique execution reference in this stream
    lots: int
    price: int


@dataclass(frozen=True)
class Cancel:
    """None requests cancellation. A positive balance is the terminal response."""

    cancelled_lots: int | None = None


@dataclass(frozen=True)
class Position:
    long_lots: int
    short_lots: int
    working_lots: int


@dataclass(frozen=True)
class Resources:
    opening_cash: int
    reserve: int
    pledge: int
    premium_credit: int
    confirmed: bool
    same_segment: bool


@dataclass(frozen=True)
class Report:
    seq: int
    event_ms: int
    received_ms: int
    data: Quote | Fill | Cancel | Position | Resources


@dataclass(frozen=True)
class Reconciliation:
    """Last accepted observations. Neither final cash nor live positions are known."""

    reason: str | None
    consumed: int
    last_long: int | None
    last_short: int | None
    late_lots: int
    cancellation_confirmed: bool
    credit_gap: int | None

    @property
    def complete(self) -> bool:
        return self.reason is None


def reconcile(
    ticket: Ticket,
    reports: Sequence[Report],
    *,
    max_age_ms: int = 2_000,
) -> Reconciliation:
    """Audit a strict sequence and stop on incomplete, contradictory or stale evidence.

    There is one order per leg. The short can fill again while cancellation is
    pending. An interrupted stream never establishes a flat position.
    """
    integer("max_age_ms", max_age_ms, 1)
    consumed = late = 0
    last_receipt = -1
    long = short = gap = None
    confirmed = False
    executions: set[str] = set()

    def read[T](kind: type[T]) -> T:
        nonlocal consumed, last_receipt
        if consumed >= len(reports):
            raise ValueError(f"missing {kind.__name__}")
        report = reports[consumed]
        if not isinstance(report, Report) or not isinstance(report.data, kind):
            raise ValueError(f"expected {kind.__name__}")
        integer("sequence", report.seq, 1)
        integer("event time", report.event_ms)
        integer("receipt time", report.received_ms)
        if report.seq != consumed + 1:
            raise ValueError("sequence break")
        if not last_receipt < report.event_ms <= report.received_ms:
            raise ValueError("ambiguous chronology")
        if report.received_ms - report.event_ms > max_age_ms:
            raise ValueError("stale report")
        last_receipt = report.received_ms
        consumed += 1
        return report.data

    def book(leg: Leg, size: int) -> tuple[int, int]:
        quote = read(Quote)
        ticket.check_price(quote.bid)
        ticket.check_price(quote.ask)
        integer("depth_lots", quote.depth_lots, 1)
        if quote.leg != leg or quote.bid > quote.ask or quote.depth_lots < size:
            raise ValueError("wrong leg, crossed quote or insufficient depth")
        price = quote.ask if leg in ("protect", "cover") else quote.bid
        return price, reports[consumed - 1].event_ms

    def fill(leg: Leg, limit: int, price: int, since: int) -> int:
        trade = read(Fill)
        if type(trade.ref) is not str or not trade.ref.strip() or trade.ref in executions:
            raise ValueError("missing or duplicate execution")
        executions.add(trade.ref)
        ticket.check_price(trade.price)
        integer("fill lots", trade.lots, 1)
        if trade.leg != leg or trade.price != price or trade.lots > limit:
            raise ValueError("unexpected fill")
        if last_receipt - since > max_age_ms:
            raise ValueError("stale quote or position")
        return trade.lots

    def position(written: int) -> int:
        observation = read(Position)
        integer("long lots", observation.long_lots)
        integer("short lots", observation.short_lots)
        integer("working lots", observation.working_lots)
        if observation != Position(ticket.lots, written, 0):
            raise ValueError("position mismatch")
        return reports[consumed - 1].event_ms

    reason = None
    try:
        price, start = book("protect", ticket.lots)
        if price != ticket.long_price:
            raise ValueError("protection price differs from ticket")
        long = fill("protect", ticket.lots, price, start)
        short = 0
        if long != ticket.lots:
            raise ValueError("incomplete protection")

        price, start = book("write", long)
        if price != ticket.short_price:
            raise ValueError("write price differs from ticket")
        short = fill("write", long, price, start)
        if short == long or read(Cancel).cancelled_lots is not None:
            raise ValueError("expected partial write and cancellation request")

        # A request leaves the remainder live until a terminal report arrives.
        while consumed < len(reports) and isinstance(reports[consumed], Report):
            if not isinstance(reports[consumed].data, Fill):
                break
            extra = fill("write", long - short, price, start)
            late += extra
            short += extra
            if short == long:
                raise ValueError("late fill completed the entire write")
        cancelled = read(Cancel).cancelled_lots
        integer("cancelled lots", cancelled, 1)
        if short + cancelled != long:
            raise ValueError("cancelled balance mismatch")
        confirmed = True

        observed = position(short)
        offer, _ = book("cover", short)
        funds = read(Resources)
        for key in ("opening_cash", "reserve", "pledge", "premium_credit"):
            integer(key, getattr(funds, key))
        if funds.confirmed is not True or funds.same_segment is not True:
            raise ValueError("unconfirmed or out-of-scope credit")
        expected = (ticket.cash, ticket.reserve, ticket.pledge)
        if (funds.opening_cash, funds.reserve, funds.pledge) != expected:
            raise ValueError("changed resources")
        if last_receipt - observed > max_age_ms:
            raise ValueError("stale position")
        cost = cover(ticket, short, offer)
        if funds.premium_credit > cost.sale_premium:
            raise ValueError("credit exceeds the sale premium")
        usable = min(funds.premium_credit, cost.credit.source)
        gap = max(0, cost.credit.needed - usable)
        if gap:
            raise ValueError("insufficient cover cash")
        short -= fill("cover", short, offer, observed)
        if short:
            raise ValueError("partial cover")

        observed = position(0)
        bid, _ = book("release", long)
        long -= fill("release", long, bid, observed)
        if long:
            raise ValueError("partial protective sale")
        if consumed != len(reports):
            raise ValueError("unexpected trailing report")
    except ValueError as error:
        reason = str(error)

    return Reconciliation(reason, consumed, long, short, late, confirmed, gap)
