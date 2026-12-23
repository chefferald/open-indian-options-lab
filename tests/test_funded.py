"""Financial identities and deliberately small, invented edge cases."""

from dataclasses import replace
from io import StringIO

import numpy as np
import pandas as pd
import pytest

from indiaopts.funded import (
    Funding,
    compare,
    make_plans,
    omissions,
    paired,
    run_plans,
    simulate,
    synthetic_inputs,
)


@pytest.fixture(scope="module")
def sample():
    sessions, chain = synthetic_inputs()
    return sessions, chain, make_plans(sessions, chain)


def one_spread():
    dates = pd.bdate_range("2030-12-23", "2031-01-31")
    warmup = dates.year == 2030
    sessions = pd.DataFrame(
        dict(
            date=dates,
            warmup=warmup,
            spot=10_000.0,
            nav=100.0,
        )
    )
    sessions.loc[sessions.index[-1], "spot"] = 10_400
    chain = pd.DataFrame(
        [
            (d, dates[-1], "CE", strike, px, 1000, 100_000, 50)
            for d in dates[~warmup][:-1]
            for strike, px in [(10_000, 180.0), (10_300, 70.0)]
        ],
        columns="date expiry right strike close volume oi lot".split(),
    )
    return sessions, chain


def test_hand_calculated_fees_units_cash_and_claim():
    sessions, chain = one_spread()
    book = simulate(sessions, chain, "bull_call")
    ticket = book.decisions.iloc[0]
    assert ticket.filled == ticket.intended == ticket.requested == 4
    units = 200
    # The teaching tariff and two adverse 0.05 tick roundings.
    buy, sell = 181.15, 69.40
    entry_fee = 47.2 + units * (sell * 0.001 + (buy + sell) * 0.000411 * 1.18 + buy * 0.00003)
    exercise_fee = 47.2 + units * (400 * 0.00125 + 20_300 * 0.000001 * 1.18)
    debit = (buy - sell) * units + entry_fee
    proceeds = 300 * units - exercise_fee
    assert ticket.debit == pytest.approx(debit)
    assert ticket.settlement == pytest.approx(proceeds)
    assert ticket.gross_purchase == pytest.approx(buy * units + entry_fee)
    assert ticket.admission_margin == pytest.approx(1.5 * 0.08 * 10_000 * units)
    assert ticket.slippage == pytest.approx(1.75 * units)
    assert ticket.reference_pnl == pytest.approx((300 - 110) * units)
    assert ticket.basis == "indexed_fallback"
    assert pd.isna(ticket.confirmation)
    entry = book.daily.loc[ticket.entry]
    assert entry.settled_cash == pytest.approx(200_000 - 35.40 - debit)
    assert entry.open_value == pytest.approx(110 * units)
    assert entry.collateral == pytest.approx(720_000)
    assert entry.reserve == pytest.approx(1.5 * 0.06 * 10_000 * units)
    last = book.daily.iloc[-1]
    assert last.reserve == pytest.approx(ticket.admission_margin)
    assert last.option_claim == pytest.approx(proceeds)
    assert last.open_value == 0
    assert last.settled_cash == pytest.approx(entry.settled_cash)
    assert last.control == 1_000_000
    assert last.gap == pytest.approx(proceeds - debit - 35.40)


def test_gross_cash_gate_cannot_spend_short_leg_or_collateral():
    sessions, chain = one_spread()
    # One net debit fits. The long alone costs more than available cash.
    config = Funding(cash_fraction=0.007)
    book = simulate(sessions, chain, "bull_call", config)
    row = book.decisions.iloc[0]
    assert row.desk == 4 and row.filled == 0
    assert row.one_lot_cost > row.signal_cash > 6_000
    assert row.reason == "fund_block" and row.constraint == "cash"
    assert book.transfers.status.tolist() == ["locked"]
    assert book.daily.option_claim.eq(0).all()
    reduced = simulate(sessions, chain, "bull_call", replace(config, cash_fraction=0.02))
    assert reduced.decisions.filled.tolist() == [2]
    unpledged = simulate(sessions, chain, "bull_call", Funding(cash_fraction=0.02, pledged=False))
    assert unpledged.decisions.filled.tolist() == [0]
    assert unpledged.transfers.empty


def test_missing_mark_is_flagged_and_never_an_execution_price():
    sessions, chain = one_spread()
    dates = chain.date.unique()
    missing = chain[chain.date != dates[3]]
    book = simulate(sessions, missing, "bull_call")
    assert book.summary["missing_marks"] == 1
    assert book.daily.loc[dates[3], "open_value"] == pytest.approx(0)
    no_entry = simulate(sessions, chain[chain.date != dates[1]], "bull_call")
    assert no_entry.decisions.reason.tolist() == ["unobserved_entry"]
    assert no_entry.summary["fills"] == 0
    assert no_entry.daily.open_value.eq(0).all()


def test_reversal_uses_prior_five_session_move_and_previous_nav(sample):
    sessions, chain, plans = sample
    book = run_plans(sessions, plans)
    log5 = np.log(sessions.set_index("date").spot).diff(5)
    expected = np.where(log5.loc[book.decisions.signal] < 0, "bull_call", "bear_put")
    np.testing.assert_array_equal(book.decisions.direction, expected)
    changed = sessions.copy()
    changed.loc[changed.date == book.decisions.signal.iloc[0], "nav"] *= 2
    other = run_plans(changed, plans)
    row, old = other.decisions.iloc[0], book.decisions.iloc[0]
    assert row.signal_equity == old.signal_equity
    assert row.requested == old.requested
    assert row.collateral == pytest.approx(old.collateral * 2)
    assert book.daily.index[1] == old.entry


def test_settlement_clocks_and_negative_claim(sample):
    sessions, _, plans = sample
    scheduled = run_plans(sessions, plans)
    indexed = run_plans(sessions, plans, config=Funding(clock="indexed"))
    delayed = run_plans(sessions, plans, config=Funding(clock="delayed"))
    assert scheduled.summary["pending_skips"] == 2
    assert indexed.summary["pending_skips"] == 0
    assert delayed.summary["pending_skips"] > 2
    loss = scheduled.decisions.iloc[1]
    following = scheduled.decisions.iloc[2]
    assert following.reason == "pending"
    assert loss.settlement < 0 and loss.confirmation > following.signal
    carry = scheduled.daily.loc[loss.expiry : loss.confirmation]
    assert carry.option_claim.iloc[:-1].eq(loss.settlement).all()
    assert carry.option_claim.iloc[-1] == 0
    assert carry.settled_cash.iloc[-1] - carry.settled_cash.iloc[0] == pytest.approx(
        loss.settlement
    )
    assert scheduled.summary["unconfirmed"] < 0


def test_split_cannot_pool_cash_or_net_failures(sample):
    sessions, _, plans = sample
    split = run_plans(sessions, plans, "split_drift")
    a, b = [
        run_plans(sessions, plans, r, Funding(capital=500_000)) for r in ("bull_call", "bear_put")
    ]
    np.testing.assert_allclose(split.daily.wealth, a.daily.wealth + b.daily.wealth)
    assert split.summary["pledge"] == pytest.approx(70.8)
    assert split.summary["signals"] == 24
    assert split.summary["lots"] == a.summary["lots"] + b.summary["lots"]
    np.testing.assert_allclose(split.daily.control, run_plans(sessions, plans).daily.control)


def test_unit_consolidation_rounding_and_fresh_duty(sample):
    sessions, _, plans = sample
    config = Funding(fresh=True)
    original = run_plans(sessions, plans, config=config)
    assert original.summary["control_duty"] == pytest.approx(1_000_000 * 0.005 / 100.005)
    assert original.summary["issue_duty"] == pytest.approx(0.8 * original.summary["control_duty"])
    converted = sessions.copy()
    converted["divisor"] = np.where(converted.date.dt.year > 2030, 100.0, 1.0)
    converted["nav"] *= converted.divisor
    new = run_plans(converted, plans, config=config)
    np.testing.assert_allclose(new.daily.units * 100, original.daily.units)
    np.testing.assert_allclose(new.daily.fund_value, original.daily.fund_value)
    np.testing.assert_allclose(new.daily.control, original.daily.control)
    assert new.daily.collateral.iloc[0] == original.daily.collateral.iloc[0]
    assert new.daily.collateral.iloc[1] <= original.daily.collateral.iloc[1]


def test_three_losses_stop_after_confirmation(sample):
    sessions, _, plans = sample
    cfg = Funding(halt=True, cash_fraction=0.025)
    result = run_plans(sessions, plans, "bull_call", cfg)
    review = result.decisions.loc[result.decisions.first_review].iloc[0]
    assert review.loss_streak == 3
    stopped = result.decisions[result.decisions.signal >= review.confirmation]
    assert not stopped.empty and stopped.reason.eq("halt").all()
    assert result.summary["halt_skips"] == len(stopped)


def test_redemption_sells_whole_units_then_waits_for_cash(sample):
    sessions, _, plans = sample
    cfg = Funding(cash_fraction=0.025, transfer="redeem")
    result = run_plans(sessions, plans, "bull_call", cfg)
    locked = run_plans(sessions, plans, "bull_call", replace(cfg, transfer="locked"))
    late = run_plans(sessions, plans, "bull_call", replace(cfg, transfer="late_bank"))
    event = result.transfers.iloc[0]
    i = result.daily.index.get_loc(event.pricing)
    assert i >= result.daily.index.get_loc(event.refusal) + 2
    assert result.daily.index.get_loc(event.receipt) == i + 5
    assert event.sold > 0 and event.sold == int(event.sold)
    assert result.daily.units.iloc[i - 1] - result.daily.units.iloc[i] == pytest.approx(event.sold)
    assert result.daily.transfer_claim.iloc[i : i + 5].eq(event.proceeds).all()
    assert result.daily.transfer_claim.iloc[i + 5] == 0
    assert result.daily.settled_cash.iloc[i + 5] - result.daily.settled_cash.iloc[
        i
    ] == pytest.approx(event.proceeds)
    np.testing.assert_allclose(result.daily.wealth.iloc[: i + 1], locked.daily.wealth.iloc[: i + 1])
    later = late.decisions.loc[late.decisions.signal > event.refusal].iloc[0]
    assert later.reason == "pending" and later.signal < late.transfers.receipt.iloc[0]
    assert result.summary["gap"] - locked.summary["gap"] == pytest.approx(
        result.summary["options_net"]
        - locked.summary["options_net"]
        + result.summary["unit_income"]
        - locked.summary["unit_income"]
    )
    stale = sessions.copy()
    stale.loc[stale.date == event.pricing, "nav"] = np.nan
    no_sale = run_plans(stale, plans, "bull_call", cfg)
    assert no_sale.transfers.status.iloc[0] == "unpriced_or_conversion"
    assert no_sale.daily.loc[event.pricing, "carried_nav"]


def test_deficit_is_retained(sample):
    sessions, _, plans = sample
    distressed = sessions.copy()
    distressed.loc[distressed.date.between("2031-01-03", "2031-01-30"), "nav"] = 1
    config = Funding(cash_fraction=0.1)
    result = run_plans(distressed, plans, config=config)
    assert result.summary["margin_fail_days"] > 0
    assert not result.summary["feasible"]
    assert result.decisions.deficit_days.sum() == result.daily.margin_failures.sum()
    with pytest.raises(ValueError, match="daily funding failures"):
        paired(distressed, plans, config, draws=10)


def test_omission_reprices_later_sizes_and_joint_resampling(sample):
    sessions, chain, plans = sample
    base = run_plans(sessions, plans)
    missing = omissions(sessions, plans)
    assert len(missing) == base.summary["fills"]
    assert missing.later_tickets.max() > 0
    replay = run_plans(sessions, plans, omit=missing.signal.iloc[0])
    assert replay.summary["gap"] == pytest.approx(missing.adjusted_gap.iloc[0])
    assert replay.decisions.reason.iloc[0] == "omitted"
    panel = compare(sessions, chain)
    assert len(panel) == 4 and panel.control.nunique() == 1
    paired_a = paired(sessions, plans, draws=123)
    paired_b = paired(sessions, plans, draws=123)
    pd.testing.assert_frame_equal(paired_a, paired_b)
    expected = 100 * np.log(base.summary["wealth"] / base.summary["control"])
    assert paired_a.annual_log_pp.iloc[0] == pytest.approx(expected)
    assert (paired_a.fraction_all_positive <= paired_a.fraction_positive).all()


def test_csv_roundtrip_and_cost_pressure(sample):
    sessions, chain, plans = sample
    s, c = [pd.read_csv(StringIO(z.to_csv(index=False))) for z in (sessions, chain)]
    original = run_plans(sessions, plans)
    roundtrip = simulate(s, c)
    np.testing.assert_allclose(roundtrip.daily.wealth, original.daily.wealth)
    stressed = simulate(s, c, variant="quad_slip")
    assert stressed.decisions.slippage.iloc[0] > original.decisions.slippage.iloc[0]
    assert stressed.decisions.requested.iloc[0] == original.decisions.requested.iloc[0]


def test_input_rejections(sample):
    s, c, _ = sample
    with pytest.raises(ValueError, match="Duplicate option bar"):
        make_plans(s, pd.concat([c, c.iloc[[0]]]))
    with pytest.raises(ValueError, match="warmup"):
        make_plans(s.assign(warmup=False), c)
    with pytest.raises(ValueError, match="increasing"):
        make_plans(s.iloc[::-1], c)
    with pytest.raises(ValueError, match="Settlement"):
        make_plans(s.assign(settlement=s.date), c)
    with pytest.raises(ValueError, match="fresh final NAV"):
        make_plans(s.assign(nav=s.nav.shift(-1)), c)
    with pytest.raises(ValueError, match="clock"):
        Funding(clock="same_day")


def test_terminal_redemption_is_owned_but_unavailable(sample):
    sessions, chain, plans = sample
    cfg = Funding(cash_fraction=0.025, transfer="redeem")
    event = run_plans(sessions, plans, "bull_call", cfg).transfers.iloc[0]
    # End after pricing but before cash receipt. Keep the expiry in the price
    # engine by truncating only the account clock on this rejected signal.
    short = sessions[sessions.date <= event.pricing + pd.Timedelta(days=1)]
    prefix = {"bull_call": [p for p in plans["bull_call"] if p.date <= short.date.max()]}
    partial = run_plans(short, prefix, "bull_call", cfg)
    assert partial.transfers.status.tolist() == ["pending_end"]
    assert partial.daily.transfer_claim.iloc[-1] == pytest.approx(event.proceeds)
    assert partial.daily.settled_cash.iloc[-1] == pytest.approx(event.cash)
    assert partial.summary["unconfirmed"] == pytest.approx(event.proceeds)


def test_no_chain_and_mismatched_plan_inputs(sample):
    sessions, chain, plans = sample
    empty = simulate(sessions, chain.iloc[:0])
    assert empty.decisions.reason.eq("no_chain").all()
    assert empty.summary["fills"] == 0
    assert empty.daily.open_value.eq(0).all()
    assert empty.summary["gap"] == pytest.approx(
        -empty.summary["pledge"] - empty.summary["idle_cost"]
    )
    with pytest.raises(ValueError, match="signal spot"):
        run_plans(sessions.assign(spot=sessions.spot + 1), plans)
    with pytest.raises(ValueError, match="Missing"):
        make_plans(sessions, chain.drop(columns="lot"))
