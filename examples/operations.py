"""Synthetic only. Every balance, ticket, fee and event below is invented."""

from fractions import Fraction
from io import StringIO

from indiaopts.operations import (
    Notice,
    Overnight,
    PostingShock,
    cover,
    exposure,
    read_sessions,
    reconcile,
    simulate_funding,
)
from indiaopts.operations.synthetic import (
    SYNTHETIC_LEDGER,
    synthetic_reports,
    synthetic_ticket,
)


def main() -> None:
    print("Synthetic operations example | monetary amounts in paise")
    sessions = read_sessions(StringIO(SYNTHETIC_LEDGER))
    plan = Notice(1, 3, prior_assets=26_500_000, pledge=10_000_000, expect_sweep=True)
    run = simulate_funding(sessions, [plan])
    if run.failure:
        raise RuntimeError(run.failure)
    entry = run.days[plan.entry]
    print("Planned deposit", entry.posted_before, "minimum bp", entry.scheduled.minimum_bp)
    delayed = simulate_funding(sessions, [plan], shock=PostingShock(3, "next_session"))
    print("Delayed deposit", delayed.failure)

    # This balance is before paying the protective premium. Use the unswept
    # cash at that instant, which can differ from the ledger's closing cash.
    ticket = synthetic_ticket(sessions[plan.signal].settled - entry.outside_at_check)
    print("Written lots | added ticks | gap without reuse | gap with full reuse | minimum bp")
    for written in range(1, ticket.lots + 1):
        for ticks in (0, 1, 5, 20):
            result = cover(ticket, written, ticket.short_price + ticks * ticket.tick)
            credit = result.credit
            print(written, ticks, credit.gap(0), credit.gap(10_000), credit.minimum_bp, sep=" | ")

    reports = synthetic_reports(ticket)
    print("Missing terminal reply", reconcile(ticket, reports[:6]))
    print("All evidence", reconcile(ticket, reports))

    # Independent held-position scenario. The failed-entry reversal above
    # does not generate this overnight exposure.
    held = [Overnight(3, 3, margin=6_000_000, pledge=ticket.pledge, cash=sessions[3].settled)]
    invented_rate = Fraction(1_125, 10_000 * 365)
    for basis in ("indexed", "calendar"):
        cost = exposure(held, basis=basis, usage="cash_first", scale_bp=15_000)
        print(basis, cost.paise_days, "paisa-days, fee", cost.charge(invented_rate))


if __name__ == "__main__":
    main()
