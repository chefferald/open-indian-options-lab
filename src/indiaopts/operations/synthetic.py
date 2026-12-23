"""Invented ledger, ticket and event stream for reproducible examples and tests."""

from .buyback import Tariff, Ticket
from .replay import Cancel, Fill, Position, Quote, Report, Resources

# Amounts in paise. An indexed session can occur between a signal and its entry.
SYNTHETIC_LEDGER = """session,settled,check_cap,close_cap,sweep_floor,wait
0,3000000,3000000,3000000,1500000,1
1,3000000,3000000,3000000,0,1
2,3000000,3000000,3000000,3000000,1
3,2603359,1995359,2603359,0,1
4,2603359,2603359,2603359,0,1
"""


def synthetic_ticket(cash: int) -> Ticket:
    return Ticket(
        lots=4,
        lot_size=20,
        long_price=12_500,
        short_price=7_600,
        width=10_000,
        long_limit=13_000,
        debit_limit=6_000,
        cash=cash,
        wealth=29_500_000,
        reserve=9_000_000,
        pledge=10_000_000,
        tariff=Tariff(per_order=1_700, buy_ppm=450, sell_ppm=1_300),
    )


def synthetic_reports(ticket: Ticket) -> list[Report]:
    """One write receives an additional fill while cancellation is pending."""
    items = [
        Quote("protect", 12_480, 12_500, 6),
        Fill("protect", "long", 4, 12_500),
        Quote("write", 7_600, 7_610, 4),
        Fill("write", "first", 1, 7_600),
        Cancel(),
        Fill("write", "late", 1, 7_600),
        Cancel(cancelled_lots=2),
        Position(4, 2, 0),
        Quote("cover", 7_605, 7_625, 3),
        Resources(ticket.cash, ticket.reserve, ticket.pledge, 304_000, True, True),
        Fill("cover", "buyback", 2, 7_625),
        Position(4, 0, 0),
        Quote("release", 12_455, 12_490, 5),
        Fill("release", "exit", 4, 12_455),
    ]
    return [Report(i, 50 * i, 50 * i + 5, event) for i, event in enumerate(items, 1)]
