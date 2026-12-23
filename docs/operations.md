# Funding, overnight costs and partial fills

A spread can pass its opening checks and still lack cash to buy back a partial short. This offline example works through that interval while all the protective lots remain open. The prices, amounts, order reports, time gaps and tariffs are **entirely synthetic**. The model sends no orders, payments or network requests.

## Reproduce the example

From the repository root, use Python 3.12. The example uses only the standard library. The tests require pytest.

```sh
PYTHONPATH=src python -B examples/operations.py
PYTHONPATH=src python -B -m pytest -q tests/test_operations.py
```

Read the [worked example](../examples/operations.py), [invented inputs](../src/indiaopts/operations/synthetic.py) and [boundary tests](../tests/test_operations.py) together. The public API is in [indiaopts.operations](../src/indiaopts/operations/__init__.py).

The example commits ₹11,800.00 before an expected withdrawal. The opening requires at least ₹10,046.41 to arrive by the check. A one-session delay misses that check. With the full deposit available, a separate reversal scenario buys four protective lots and sells two lots across two fills. At five ticks above the sale price, buying back those two lots requires another ₹1,310.83 if none of the sale premium is immediately usable. Crediting 4,312 basis points of the premium suffices. These are arithmetic checks on invented inputs.

## Supply a fixed ledger

Use records you have permission to process. Keep historical inputs outside the repository. Strip account, broker and order identifiers. Build one ledger per segregated pool of money. The method assumes all settled cash starts at the broker and all investment decisions are fixed.

Supply **integer paise**, including for prices per unit. One rupee is 100 paise. Use integer lot counts, whole units per lot and integer basis points where 10,000 represents 100%. The code does no currency conversion. Convert your records using decimal arithmetic and document any loss of precision. Floor available cash, round a weak minimum up, and use the first integer above a strict minimum.

`read_sessions` takes a text stream with this exact header. These five rows are the invented ledger in the example.

```csv
session,settled,check_cap,close_cap,sweep_floor,wait
0,3000000,3000000,3000000,1500000,1
1,3000000,3000000,3000000,0,1
2,3000000,3000000,3000000,3000000,1
3,2603359,1995359,2603359,0,1
4,2603359,2603359,2603359,0,1
```

| Column | Meaning |
| --- | --- |
| `session` | Consecutive index from zero in the supplied trading calendar. Include every session, even without a trade. |
| `settled` | Closing settled cash owned across broker, bank and transfers in transit. Use a reference ledger before redistributing cash. |
| `check_cap` | Largest amount that can be outside the broker at the checks. Take the minimum of `close_cap` and each check's available reference cash less its required cash at that instant. |
| `close_cap` | Closing reference cash less the required overnight cash after allowing eligible collateral. |
| `sweep_floor` | Minimum amount that must be outside after this close. Use zero on an ordinary day, or the positive part of settled cash less permitted retention on a withdrawal day. |
| `wait` | Positive number of indexed sessions from withdrawal to eligibility. A withdrawal on session 2 with a wait of 1 first becomes eligible on session 3. |

Caps may be negative when even the unswept book fails. Require `check_cap <= close_cap <= settled` and `0 <= sweep_floor <= settled`. A floor above the closing cap is a possible modeled failure. The caller supplies actual settlement rules, fees, holdings, resource requirements and the calendar. A temporary price buffer can reduce the relevant check cap without changing the amount subsequently paid.

To build a row from balances instead, use `Session.from_balances`. It accepts standard margin `M` and the pledged whole-unit asset value before haircut. The default assessment and usable credit each take 90% of that value, independently adjustable with `assessment_bp` and `usable_bp`. The illustrative overnight cash requirement is the positive part of `1.5 × M − usable credit`, rounded up. With `sweep=True`, permitted retention is `0.5 × M + max(0, 1.75 × M − assessed pledge)`, rounded down. A flat account with zero margin therefore retains zero. These are scenario assumptions. For a different convention, supply the caps and floor directly.

For an opening, construct a `Ticket` using the unswept pretrade cash and pass `intraday_cap=ticket.cash - ticket.opening_required` to that helper. If other checks bind on the same day, take the smallest intraday cap first. After replaying the funding path, construct the ticket again with the actual modeled pretrade cash for the buyback test.

For example, save those rows as a local CSV and replace the in-memory stream.

```python
from indiaopts.operations import Notice, PostingShock, read_sessions, simulate_funding

with open("ledger.csv", encoding="utf-8", newline="") as source:
    rows = read_sessions(source)

plans = [Notice(signal=1, entry=3, prior_assets=26_500_000,
                pledge=10_000_000, expect_sweep=True)]
base = simulate_funding(rows, plans)
late = simulate_funding(rows, plans, shock=PostingShock(3, "next_session"))
print(base.days[3].scheduled.minimum_bp, late.failure)
```

Replace the plan as well as the rows when adapting this to another ledger. Include each potential entry, even one with no final order. Plans must be ordered and disjoint, with a flat signal before each planned entry. Supply prior asset value at the preceding close and usable pledged value after any haircut and whole-unit restriction. Set `pending=True` if a settlement is unresolved at the signal. Supply `expect_sweep` using only the forecast available at the signal, covering the signal close through the close before entry. Actual withdrawals are independent inputs.

## Follow one deposit

1. At the signal, wealth is settled cash plus prior asset value. The default purchase target is 4% of wealth. With `policy="commitment"`, take the larger of that and 80% of wealth less usable pledge. Round up once and cap at settled cash. Pending settlement makes the target zero.
2. Commit the target less broker cash, floored at zero. An expected sweep assumes zero retained cash. Only withdrawals already eligible at the signal can fund the commitment. A mistaken forecast can leave excess cash at the broker.
3. Post before the planned entry check. Outside cash includes eligible, locked and committed funds until posting. At each close withdraw exactly the amount needed to reach the floor, never a negative amount. Stop at the first failed check or closing requirement.
4. Test one disrupted posting per run. `after_checks` credits it before the sweep if checks pass. `next_session` holds it until the next indexed session. `cancel` returns the commitment to eligible funds. Future withdrawals and instructions are recalculated. A delay beyond the supplied horizon remains in flight.

`FundingDay.scheduled` records a `Credit` at each planned entry, including zero deposits. Its `needed` is the positive excess of pre-posting outside cash over the check cap. Its `source` is the promised deposit. `gap(bp)` subtracts the fraction credited, rounded down to paise. `minimum_bp` returns zero when no credit is needed and `None` when even the full source falls short. For separate books, sum their gaps at the same service fraction. The joint minimum is the maximum of their finite thresholds if all are feasible. Never pool the sources before rounding.

To obtain cash before a protective purchase, subtract `outside_at_check` from unswept cash **at that check**. The example uses the preceding flat balance, which remains unchanged up to entry. Its opening costs ₹10,000 in principal plus ₹46.404 in modeled fees. Strict coverage requires ₹10,046.41, leaving a check cap of ₹19,953.59 from ₹30,000.

## Stress the buyback

`Ticket` validates the whole intended opening. It requires positive prices on the tick grid, a positive debit below width, the supplied price limits, strict cash coverage for the long and two fees, and enough cash plus pledge to retain the full reserve. The modeled gross plus a ₹60 cushion must fit 4% of wealth. Gross plus the reserve must fit 80%. Tick size, cushion, limits, reserve and tariff are explicit inputs or changeable assumptions.

For each independent scenario, `cover` retains all long lots and repurchases the number actually written. Test one through the requested number. The last value is a complete reversal. A single-lot ticket has no partial state. Zero written lots require no buyback and are excluded.

- `principal` requires cash strictly above the long cost plus buyback principal, after credit.
- `reserved` adds three executed-order charges and also requires cash plus pledge to cover that total plus the original full reserve. One write filled twice counts as one order. The modeled buyback gets no proceeds from a subsequent protective sale.
- Credit is capped at the smaller of sale premium and repurchase principal. The reported fraction uses that capped source. At or above the original sale price it is a fraction of the entire sale premium.

The invented tariff charges ₹17 per executed order plus 450 parts per million of purchases and 1,300 of sales. These rates resolve exactly to one millionth of a paisa. Fractional fees remain exact through comparisons. For the two-lot, five-tick scenario, the buyback costs ₹3,050, the sale raised ₹3,040 and three charges total ₹60.8245. Strict coverage needs ₹13,110.83 against ₹11,800 available. The opening risk budgets do not bind a second time on this reduction.

## Reconcile cancellation and late fills

`reconcile` audits a single ordered stream. Each `Report` has a consecutive sequence from one, event and receipt milliseconds from a common origin, and a typed payload. Each new event must follow the previous receipt. This deliberately strict convention rejects ambiguous timing. The default age limit is 2,000 ms. The example assumes a single order per leg, an already checked opening ticket, fresh quotes with enough displayed lots and exact quoted prices.

A cancellation request leaves the write live. Any late fill before the terminal reply increases the short. The final cancelled quantity must balance all writes. A position snapshot must show every protective lot, the reconciled short and zero working lots. Fresh resources must confirm the stated cash, reserve, pledge and same-segment premium credit before the cover. Selling the protection requires another snapshot showing a flat short.

Missing evidence, a late fill completing the entire write, stale quotes, inconsistent positions or partial reductions stop this narrow rehearsal. Read `reason` and the last accepted quantities. Even a complete synthetic replay leaves final cash settlement unverified.

## Price a separate overnight exposure

For a held-position scenario supply one `Overnight` per held close per book, from entry up to but excluding exit. `nights` counts calendar days until the next indexed session. Exclude intraday-only charges. Use standard margin, prior usable pledge and settled cash after the entry debit but before sweeps. `exposure(*books, ...)` aligns on a shared session index, checks each book separately, then adds overlapping balances. Use `basis="indexed"` for one day per interval or `basis="calendar"` for elapsed days.

Scale margin by 1 or 1.5 using `scale_bp=10_000` or `15_000`. Cash-first usage is the positive excess of scaled margin over cash. Pledge-first usage is the lesser of pledge and scaled margin. The ceiling takes the entire usable pledge. Inputs must cover the scaled reserve within each book.

`charge(Fraction(1125, 10_000 * 365))` applies an invented simple annual rate of 11.25% on a 365-day basis. It rounds the aggregate charge once, half up. `break_even_bp(gap)` uses the **unrounded** charge to find the smallest annual basis-point rate reaching the specified gap in paise. A nonpositive gap needs zero. A positive gap with no exposure has no finite rate.

The replay and the held-position cost are alternative scenarios. No charge feeds back into trading, and none of these checks estimates fill probabilities, verifies broker practices, establishes tax treatment or measures historical investment performance.
