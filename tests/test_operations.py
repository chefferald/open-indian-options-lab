"""Synthetic arithmetic and chronology checks. No market data or external services."""

from dataclasses import replace
from fractions import Fraction
from io import StringIO

import pytest

from indiaopts.operations import (
    Cancel,
    Credit,
    Failure,
    Fill,
    Notice,
    Overnight,
    Position,
    PostingShock,
    Quote,
    Session,
    Tariff,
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


def test_credit_boundary_matches_enumeration_and_separate_rounding():
    for source in range(10):
        for need in range(12):
            expected = next((bp for bp in range(10_001) if source * bp // 10_000 >= need), None)
            assert Credit(need, source).minimum_bp == expected
    assert Credit(1, 2).gap(5_000) == 0
    assert sum(Credit(1, 1).gap(5_000) for _ in range(2)) == 2
    with pytest.raises(ValueError):
        Credit(1, 1).gap(10_001)


def test_notice_uses_forecast_and_only_earlier_withdrawals():
    rows = read_sessions(StringIO(SYNTHETIC_LEDGER))
    plan = Notice(1, 3, 26_500_000, pledge=10_000_000, expect_sweep=True)
    run = simulate_funding(rows, [plan])
    assert run.failure is None
    assert run.days[1].committed == 1_180_000
    assert run.days[2].locked == 1_500_000
    assert run.days[2].in_flight == 1_180_000
    assert run.days[3].scheduled == Credit(1_004_641, 1_180_000)
    assert run.days[3].scheduled.minimum_bp == 8_514
    balance = 0
    for day in run.days:
        balance -= day.posted_before
        assert balance == day.outside_at_check
        balance += day.withdrawn - day.posted_after
        assert balance == day.outside == day.locked + day.in_flight + day.eligible

    for mode in ("after_checks", "next_session", "cancel"):
        delayed = simulate_funding(rows, [plan], shock=PostingShock(3, mode))
        assert delayed.failure == Failure(3, "check", 1_004_641)
        assert len(delayed.days) == 4
        assert delayed.days[-1].posted_after == 0

    for changed in (replace(plan, expect_sweep=False), replace(plan, pending=True)):
        result = simulate_funding(rows, [changed])
        assert result.days[1].committed == 0
        assert result.failure == Failure(3, "check", 1_004_641)

    # The forecast was wrong. No actual sweep occurs, yet the commitment stands.
    rows[2] = replace(rows[2], sweep_floor=0)
    excess = simulate_funding(rows, [plan])
    assert excess.days[3].posted_before == 1_180_000
    assert excess.days[3].scheduled.minimum_bp == 0


def test_notice_maturity_at_signal_and_pending_claim():
    plan = Notice(1, 2, prior_assets=901, pledge=730)
    assert plan.target(100, "purchase") == 41
    assert plan.target(100, "commitment") == 71
    assert replace(plan, pending=True).target(100, "commitment") == 0
    assert replace(plan, pledge=0).target(100, "commitment") == 100
    day = Session(100, 100, 100)
    rows = [replace(day, sweep_floor=100), day, replace(day, check_cap=59)]
    assert simulate_funding(rows, [plan]).failure is None
    rows[0] = replace(rows[0], wait=2)
    # Mature by entry, too late for the signal.
    run = simulate_funding(rows, [plan])
    assert run.failure == Failure(2, "check", 41)
    assert run.days[2].eligible == 100
    assert run.days[2].scheduled.minimum_bp is None


def test_shock_can_change_a_later_obligation_or_sweep():
    day = Session(100, 100, 100)
    rows = [replace(day, sweep_floor=80), day, day, replace(day, check_cap=60)]
    plan = [Notice(1, 2, 900)]  # Commit 20, since 20 is already at the broker.
    assert simulate_funding(rows, plan).failure is None
    cancelled = simulate_funding(rows, plan, shock=PostingShock(2, "cancel"))
    assert cancelled.days[2].scheduled == Credit(0, 20)
    assert cancelled.days[2].eligible == 80
    assert cancelled.failure == Failure(3, "check", 20)

    rows[2] = replace(day, sweep_floor=70)
    rows[3] = day
    after = simulate_funding(rows, plan, shock=PostingShock(2, "after_checks"))
    assert after.days[2].outside_at_check == 80
    assert after.days[2].posted_after == 20
    assert after.days[2].withdrawn == 10
    later = simulate_funding(rows, plan, shock=PostingShock(2, "next_session"))
    assert later.days[2].withdrawn == 0
    assert later.days[2].in_flight == later.days[3].posted_before == 20
    assert later.days[3].outside == 60


def test_ledger_rejects_invalid_clocks_and_preserves_unswept_failures():
    with pytest.raises(ValueError):
        read_sessions(StringIO(SYNTHETIC_LEDGER.replace("\n1,", "\n2,")))
    with pytest.raises(ValueError):
        Session(1, 1, 1, wait=0)
    with pytest.raises(ValueError):
        Session(1, True, 1)
    with pytest.raises(ValueError):
        simulate_funding([Session(1, 1, 1)] * 3, [Notice(0, 1, 1), Notice(1, 2, 1)])
    assert simulate_funding([Session(5, -2, 5)], []).failure == Failure(0, "check", 2)
    assert simulate_funding([Session(5, 2, 2, 4)], []).failure == Failure(0, "close", 2)


def test_derive_outside_limits_from_opening_and_margin_inputs():
    rows = read_sessions(StringIO(SYNTHETIC_LEDGER))
    assert Session.from_balances(3_000_000, 3_000_000, 10_000_000, sweep=True) == rows[0]
    assert Session.from_balances(3_000_000, 0, 0, sweep=True) == rows[2]
    ticket = synthetic_ticket(3_000_000)
    assert ticket.opening_gross == Fraction("1004640.40")
    assert ticket.opening_required == 1_004_641
    assert (
        Session.from_balances(
            2_603_359,
            6_000_000,
            11_111_112,
            intraday_cap=ticket.cash - ticket.opening_required,
        )
        == rows[3]
    )

    # M = 101, assessed pledge = 90. Retain floor(137.25). For the
    # holding test 151.5 - 90 requires 62 paise. Only usable credit changes.
    normal = Session.from_balances(300, 101, 100, sweep=True)
    reduced = Session.from_balances(300, 101, 100, sweep=True, usable_bp=5_000)
    assert normal == Session(300, 238, 238, 163)
    assert reduced == Session(300, 198, 198, 163)


def test_carry_counts_calendar_days_once_and_aggregates_before_rounding():
    first = [Overnight(1, 3, 101, 180, 100)]
    second = [Overnight(1, 3, 10, 10, 15), Overnight(2, 1, 10, 10, 10)]
    result = exposure(first, second, basis="calendar", usage="cash_first", scale_bp=15_000)
    assert result.days == result.charged_days == 4
    assert result.paise_days == 3 * Fraction(103, 2) + 5
    assert result.peak_paise == Fraction(103, 2)
    for rule, expected in (("cash_first", 1), ("pledge_first", 121), ("ceiling", 200)):
        assert exposure(first, second, basis="indexed", usage=rule).paise_days == expected

    tiny = [Overnight(1, 1, 50, 50, 0)]
    one = exposure(tiny, basis="indexed", usage="pledge_first")
    two = exposure(tiny, tiny, basis="indexed", usage="pledge_first")
    assert one.charge(Fraction(1, 100)) == two.charge(Fraction(1, 100)) == 1
    assert one.charge(Fraction(1, 101)) == 0


def test_carry_break_even_uses_unrounded_fee_and_each_books_own_resources():
    hold = [Overnight(0, 3, 2_000_000, 1_800_000, 500_000)]
    result = exposure(hold, basis="calendar", usage="cash_first")
    bp = result.break_even_bp(1_000)
    assert (bp - 1) * result.paise_days < 1_000 * 365 * 10_000 <= bp * result.paise_days
    empty = exposure([], basis="indexed", usage="ceiling")
    assert empty.break_even_bp(1) is None
    assert empty.break_even_bp(-1) == 0
    with pytest.raises(ValueError, match="unfunded"):
        exposure(
            hold,
            [Overnight(0, 3, 9, 0, 9_000_000)],
            basis="calendar",
            usage="cash_first",
            scale_bp=15_000,
        )
    with pytest.raises(ValueError, match="interval"):
        exposure(hold, [replace(hold[0], nights=2)], basis="calendar", usage="ceiling")
    with pytest.raises(ValueError):
        exposure(hold * 2, basis="indexed", usage="cash_first")


def test_cover_pays_three_orders_and_retains_all_protection():
    ticket = synthetic_ticket(1_180_000)
    result = cover(ticket, 2, 7_625)
    assert result.principal == 80 * 12_500 + 40 * 7_625
    assert result.sale_premium == 40 * 7_600
    assert result.fees == Fraction("6082.45")
    assert result.required == 1_311_083
    assert result.credit == Credit(131_083, 304_000)
    assert result.credit.gap(4_311) > 0
    assert result.credit.gap(4_312) == 0
    assert cover(ticket, 2, 7_625, convention="principal").required == 1_305_001
    assert cover(ticket, 2, 7_400).credit.source == 40 * 7_400
    for ticks in (0, 1, 5, 20):
        cases = [cover(ticket, j, 7_600 + ticks * 5) for j in range(1, 5)]
        for bp in (0, 10_000):
            gaps = [r.credit.gap(bp) for r in cases]
            assert gaps == sorted(gaps)


def test_buyback_threshold_against_exhaustive_integer_authorizations():
    # Express every fee in millionths of a paisa and try whole bp in order.
    for cash in (1_035_000, 1_180_000, 1_400_000, 2_000_000):
        ticket = synthetic_ticket(cash)
        for price in (5, 7_400, 7_600, 7_625, 11_500, 16_500):
            for lots in range(1, 5):
                premium = 7_600 * 20 * lots
                buyback = price * 20 * lots
                bought = 1_000_000 + buyback
                for mode in ("principal", "reserved"):
                    charges = 0
                    if mode == "reserved":
                        charges = 5_100 * 1_000_000 + 450 * bought + 1_300 * premium
                    # Usable pledge already exceeds the reserve in this fixture.
                    expected = None
                    for bp in range(10_001):
                        credited = min(premium, buyback) * bp // 10_000
                        if (cash + credited - bought) * 1_000_000 > charges:
                            expected = bp
                            break
                    result = cover(ticket, lots, price, convention=mode)
                    assert result.credit.minimum_bp == expected


def test_opening_admission_and_strict_vs_weak_cover_equality():
    free = replace(synthetic_ticket(1_180_000), tariff=Tariff(0, 0, 0))
    exact = replace(free, cash=1_000_000 + 20 * 7_600)
    assert cover(exact, 1, 7_600).credit.needed == 1
    held = replace(free, reserve=free.pledge + 180_000)
    result = cover(held, 1, 7_600)
    assert result.required == 1_332_000
    assert result.credit.minimum_bp == 10_000
    expensive = cover(held, 1, 7_605)
    assert expensive.credit.minimum_bp is None
    assert expensive.credit.gap(10_000) == 100
    with pytest.raises(ValueError, match="opening cash"):
        replace(free, cash=1_000_000)
    with pytest.raises(ValueError, match="budget"):
        replace(free, wealth=20_000_000)
    with pytest.raises(ValueError, match="width"):
        replace(free, width=4_900)
    for written, price in ((0, 7_600), (5, 7_600), (True, 7_600), (1, 7_601)):
        with pytest.raises(ValueError):
            cover(free, written, price)


def test_cancel_in_flight_and_reuse_boundary():
    ticket = synthetic_ticket(1_180_000)
    stream = synthetic_reports(ticket)
    for n in range(len(stream)):
        assert not reconcile(ticket, stream[:n]).complete
    waiting = reconcile(ticket, stream[:6])
    assert not waiting.cancellation_confirmed
    assert (waiting.last_long, waiting.last_short, waiting.late_lots) == (4, 2, 1)
    complete = reconcile(ticket, stream)
    assert complete.complete and complete.cancellation_confirmed
    assert complete.last_long == complete.last_short == complete.credit_gap == 0
    for amount in (0, 131_082, 131_083, 304_000):
        stream[9] = replace(stream[9], data=replace(stream[9].data, premium_credit=amount))
        result = reconcile(ticket, stream)
        assert result.credit_gap == max(0, 131_083 - amount)
        assert result.complete == (amount >= 131_083)


def test_two_lots_already_filled_before_cancel():
    ticket = synthetic_ticket(1_180_000)
    stream = synthetic_reports(ticket)
    stream[3] = replace(stream[3], data=Fill("write", "combined", 2, 7_600))
    del stream[5]
    stream = [replace(report, seq=i) for i, report in enumerate(stream, 1)]
    result = reconcile(ticket, stream)
    assert result.complete and result.late_lots == 0


@pytest.mark.parametrize(
    ("index", "payload", "remaining"),
    [
        (1, Fill("protect", "long", 2, 12_500), (2, 0)),
        (5, Fill("write", "first", 1, 7_600), (4, 1)),
        (5, Fill("write", "late", 3, 7_600), (4, 4)),
        (6, Cancel(3), (4, 2)),
        (7, Position(4, 2, 1), (4, 2)),
        (8, Quote("cover", 7_605, 7_625, 1), (4, 2)),
        (10, Fill("cover", "buyback", 1, 7_625), (4, 1)),
        (11, Fill("release", "early", 4, 12_455), (4, 0)),
        (13, Fill("release", "exit", 3, 12_455), (1, 0)),
    ],
)
def test_interrupted_record_keeps_last_observations(index, payload, remaining):
    ticket = synthetic_ticket(1_180_000)
    stream = synthetic_reports(ticket)
    stream[index] = replace(stream[index], data=payload)
    result = reconcile(ticket, stream)
    assert not result.complete
    assert (result.last_long, result.last_short) == remaining


def test_missing_stale_or_unconfirmed_evidence():
    ticket = synthetic_ticket(1_180_000)
    stream = synthetic_reports(ticket)
    assert not reconcile(ticket, stream, max_age_ms=100).complete
    assert not reconcile(ticket, stream + stream[:1]).complete
    for patch in ({"received_ms": 490}, {"seq": 12}):
        alternative = stream.copy()
        alternative[9] = replace(stream[9], **patch)
        assert not reconcile(ticket, alternative).complete
    for patch in ({"same_segment": False}, {"confirmed": 1}, {"premium_credit": 304_001}):
        alternative = stream.copy()
        alternative[9] = replace(stream[9], data=replace(stream[9].data, **patch))
        assert not reconcile(ticket, alternative).complete
