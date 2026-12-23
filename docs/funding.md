# Can the account actually fund the trade?

A profitable spread can still leave its owner behind a fully invested fund.
Cash set aside to buy protection forgoes fund income. On expiry the account
may own a claim that it cannot yet spend. This replay keeps those effects
separate and compares **daily total wealth** against one purchase of the same
fund on the same starting date.

## Run the example offline

From the repository root, with the project dependencies installed and
`INDIAOPTS_DATA` unset, run

```sh
PYTHONPATH=src python examples/funded.py
PYTHONPATH=src python -m pytest -q tests/test_funded.py
```

The example invents one year of weekdays, fund marks, index levels, option
closing prices, depth and settlement dates. The standalone tariff and lot
schedule are teaching assumptions. There are no historical observations in
this example. The four summary rows compare independent accounts. The last
table traces the reversal rule month by month.

Try these changes separately to see each mechanism in isolation.

```sh
PYTHONPATH=src python examples/funded.py --clock indexed
PYTHONPATH=src python examples/funded.py --rule bull_call --cash 0.025 --transfer redeem
PYTHONPATH=src python examples/funded.py --rule bull_call --cash 0.025 --transfer late_bank
PYTHONPATH=src python examples/funded.py --variant quad_slip --halt
```

For example, look for a row marked `pending` after a losing trade. An expiry
fee can create a **negative** claim even when both options expire worthless.
The account waits for the debit to clear. The indexed clock changes when that
happens, which can change later lot sizes as well as the next decision.

Use `--out NEW_DIRECTORY` to write a comparison and the selected rule's
daily ledger, decisions and transfer requests to a new local directory.
Keep any reports derived from restricted observations outside public source
trees. The default command prints to the terminal and writes no reports.

## Read the ledger

| Output | What to inspect |
| --- | --- |
| `comparison.csv` | `wealth`, `control` and their signed difference `gap`. Check `feasible`, `margin_fail_days`, `cash_fail_days` and `indexed_fallbacks` before comparing returns. |
| `daily.csv` | `fund_value`, `settled_cash`, `open_value`, `option_claim`, `transfer_claim` and daily wealth. Margin capacity and reserve are separate columns. |
| `decisions.csv` | Each monthly intention, the four lot counts below, reason, entry, expiry, modeled confirmation, cost attribution and closing balances. Split accounts have one row per sleeve per month. |
| `transfers.csv` | Cash rejections, requests for owned units, pricing and receipt dates, and statuses. A rejected request can leave this ledger without a sale. |

The daily check evaluates two accounts of the same wealth. The first adds
assets at the close. The second accumulates marked option profit from the
initial cash balance and accounts separately for any fund units sold.

```text
wealth = fund value + settled cash + open option value
         + signed option claim + pending redemption proceeds
       = fund value + initial settled cash + cumulative marked option profit
         + cumulative proceeds of priced redemptions

gap    = options_net - idle_cost - pledge + control_duty - issue_duty
```

Here `idle_cost` is the control's unit income less the strategy's unit income.
Strategy unit income includes proceeds from a sale exactly once, subtracting
the initial value of the units. Pledged collateral is a **spending limit for
margin**. Adding it to wealth would count the same units twice.

The implementation checks the daily identities, the cash available at every
signal, the count of daily reserve failures, each fill's price and fee
attribution, and the terminal gap. A failed arithmetic check raises an
exception. A simulated **funding failure** remains visible in the path and
sets `feasible` to false. The engine does not introduce a forced trade or a
loan to repair it. Split portfolios report failures in sleeve-days, so one
sleeve cannot offset another's deficit. A later breach of the 80% admission
threshold is recorded separately as `warning_80`.

## Reuse with local inputs

Pass two pandas DataFrames to the same functions used in the example.

```python
from indiaopts.funded import Funding, compare, simulate, synthetic_inputs

sessions, chain = synthetic_inputs()
cfg = Funding(capital=1_000_000, cash_fraction=0.20, pledged=True)
book = simulate(sessions, chain, rule="reversal", config=cfg)
print(book.summary["gap"], book.summary["feasible"])
print(book.daily[["wealth", "control", "gap"]].tail())
print(compare(sessions, chain, config=cfg))
```

Alternatively use local CSV files containing only observations you are
entitled to use. The command below assumes the project's local schedule
directory and its profile have already been prepared. The shared rule
module loads the directory when Python imports it. Start a new process for
each schedule. Without a directory, the example uses the teaching terms,
including a constant 50-unit lot. Historical runs require your own dated lot,
fee and expiry schedules.

```sh
INDIAOPTS_DATA=local/schedules PYTHONPATH=src python examples/funded.py \
  --sessions local/sessions.csv --chain local/chain.csv
```

Use ISO calendar dates (`YYYY-MM-DD`) in local market time, without times or
time zones. Supply the actual session calendar, including any special
sessions, and complete months for comparable annualization. Dates missing
inside a month cannot be inferred from these files.

### Session and fund file

| Field | Meaning |
| --- | --- |
| `date` | Unique, strictly increasing indexed session date. Include a prefix before the first live month. |
| `warmup` | 1 for every prefix row and 0 thereafter. Supply at least five prior closes for the first reversal decision. At least one prior close is required to establish the initial fund holding. |
| `spot` | Finite positive index close, in points, including on expiry. |
| `nav` | Positive native fund NAV per unit. A blank carries the last observed value forward. The initial purchase needs a known mark, and the final date and conversion dates require fresh marks. |
| `divisor` | Optional positive cumulative unit consolidation factor, default 1. A 100-for-1 consolidation changes the factor from 1 to 100, reducing units by 100 as the native NAV rises by the same factor. Use 1 throughout for a consistent adjusted series. |
| `settlement` | Optional date on an **actual expiry row**, strictly after expiry. A missing date applies an explicit indexed fallback and increments the fallback count on affected fills. |
| `disputed` | Optional 0 or 1. A disputed underlying close blocks order design on that signal. |

Run different fund plans as distinct scenarios using their own NAV and
conversion histories. Keep a record of every carried mark and every missing
settlement date. The model assumes a prior indexed NAV is available in time
for the next decision. Publication timing must be checked independently.

### Option closing bars

The compact adapter covers one index, using the shared `NIFTY` rule key.
Supply rows for live dates only, one per `date, expiry, right, strike`. Include
the full listed strike grid at the signal to avoid selecting a different
nearest strike. The adapter uses the following fields.

| Field | Meaning |
| --- | --- |
| `date`, `expiry` | Session date and listed expiry as identified on that date. Supply relabels through the shared schedules. |
| `right`, `strike` | `CE` or `PE` and a positive strike in points. |
| `close` | Positive premium per index unit for a traded observation. |
| `volume`, `oi` | Session volume in **contracts** and open interest in **underlying units**. |
| `lot` | Positive integer units per contract. The shared lot schedule is checked on the selected signal and entry bars. |
| `traded` | Optional 0 or 1, default 1. Set to 0 for an untraded listing. A traded observation must have positive volume. |

The lightweight CSV adapter is for inspectable experiments. If the main
study has already built a full chain, reuse its monthly execution objects
directly. Supply the exact same live dates, spot and fund inputs to
`run_plans`. The following fragment assumes an existing `tape` and a materialized
list of `(day, signal)` pairs from the shared monthly signal generator.

```python
from indiaopts.funded import SINGLE_RULES, run_plans

plans = {
    rule: [tape.match(day, signal, rule, "base") for day, signal in monthly]
    for rule in SINGLE_RULES
}
book = run_plans(sessions, plans, rule="split_drift")
```

## How a monthly intention becomes a position

1. **Signal.** On the first indexed weekday of the month, select the latest
   same-month listed expiry 15–35 calendar days away. Missing chains produce
   a recorded skip. `bull_call` buys the nearest call and sells a call near
   103% of spot. `bear_put` buys the nearest put and sells a put near 97%.
   `reversal` takes the call spread after a negative five-session log change,
   the put spread otherwise, and abstains on insufficient history. Equal
   strike distances resolve to the lower strike. `split_drift` starts separate
   call and put accounts with half the capital each. No cash moves between them.
2. **Requested lots.** Size only from confirmed cash plus units marked at
   the prior close. The shared order model caps the loss budget at 4% and
   funding at 80% of this amount. It rounds down to whole lots, with at most
   ten. The debit limit is the signal debit plus the greater of 20% of gross
   premiums and 0.15% of spot, capped at the spread width.
3. **Intended lots.** Both legs must have traded with at least 100 contracts
   of volume and 50 lots of open interest on the signal date. Capacity uses
   the smaller leg's volume and open interest, capped at 1% of volume and 2%
   of open interest in lots. Depth can reduce `requested` to `intended`.
4. **Entry and desk checks.** Try the next indexed weekday close once. Apply
   adverse slippage of at least 0.25 points per leg, otherwise 0.5% of the
   premium plus 0.0025% of spot, rounded outward to a 0.05 tick. The
   `double_slip` and `quad_slip` variants multiply the wedge before rounding.
   Enforce the limit, payoff bounds, long premium cap and contract continuity.
   Search downward for the largest `desk` quantity whose long premium plus
   all entry fees and a ₹30 per-leg buffer fits 4%. The same premium and
   fees plus 1.5 times the entry reserve with expiry add-on must fit 80%.
5. **Settled funding.** Reduce further to the largest `filled` quantity that
   leaves strictly positive settled cash after the gross purchase and fees.
   That remaining cash plus eligible collateral must cover the stressed
   reserve. Only after the pair is admitted does the account book the net
   debit. A reduction or block records `cash`, `collateral` or both.
6. **Daily marks and expiry.** Hold to expiry. Mark a missing or inconsistent
   spread at its gross lower bound and count the observation. Such a mark
   cannot fill an order. Use intrinsic payoff at expiry, assess modeled
   exercise charges and convert the value to a signed claim. The reserve
   monitor uses 1.5 times the shared daily reserve model, including the
   previous close for the expiry add-on. Three consecutive losing fills
   flag a review. With `halt=True`, the sleeve permanently stops taking
   positions once confirmed. Pending signals remain blocked independently.
   A skipped month does not reset the streak.

The exact order, fee, lot, reserve and path functions are in
[orders.py](../src/indiaopts/strategies/orders.py),
[rules.py](../src/indiaopts/rules.py) and
[execution.py](../src/indiaopts/execution.py). Closing bars do not establish
that the legs could have traded simultaneously. The reserve model is a
stress assumption. It does not establish historical clearing requirements,
broker approval or executable capacity.

## Fund mechanics, settlement and optional cash access

The reference case leaves 20% of starting capital as non-earning cash and
buys units with the balance. The comparison invests the entire initial
capital in the same fund. Each purchase rounds units down to three decimal
places and keeps residual cash. `fresh=True` charges modeled inclusive issue
duty of `amount × 0.005 / 100.005` to both purchases. Each pledged sleeve
pays ₹35.40 once and receives margin capacity equal to 90% of whole eligible
units times the previous indexed NAV. Unpledged sleeves retain fund income
and receive no collateral credit.

- `indexed` converts expiry value to cash on the next indexed session.
- `scheduled` uses the first indexed session on or after the supplied
  settlement date, with the documented fallback for a blank.
- `delayed` waits one more indexed session after that scheduled or fallback
  session. A claim whose confirmation falls beyond the data stays in wealth
  and out of closing cash. The model assumes confirmation before a signal on
  the same date.

With `transfer="locked"`, units stay in place. With `"redeem"`, a funding
rejection caused by insufficient cash for even one gross long purchase can
trigger a sale of **owned whole units**. The rejected order stays rejected.
The request targets the initial nominal cash allocation at the prior NAV,
rounds up to whole units and cannot exceed the holding. Requested units lose
collateral eligibility from the following session. Pricing uses the first
Monday–Thursday at least two sessions after refusal that has a next-day
session. A stale pricing NAV, intervening conversion or missing horizon
prevents the modeled sale. After pricing, proceeds wait five indexed
sessions before entering cash. `"late_bank"` additionally delays receipt
until at least the session after the next signal. These are counterfactual
access assumptions. Actual release permissions, valuation cutoffs, holidays,
bank receipt times, investor taxes and execution evidence require separate
inputs.

## Reproduce sensitivities without changing the signal

The functions below separate matching from account replay. Rebuild plans
for a different slippage variant or market path. For funding, clock, halt
and unit-sale changes, reuse the same matched plans.

```python
from dataclasses import replace
from indiaopts.funded import Funding, make_plans, omissions, paired, run_plans, synthetic_inputs

sessions, chain = synthetic_inputs()
plans = make_plans(sessions, chain)
base = Funding()
for cash in (0.10, 0.20, 0.40):
    for clock in ("indexed", "scheduled", "delayed"):
        cfg = replace(base, cash_fraction=cash, clock=clock)
        result = run_plans(sessions, plans, config=cfg)
        print(cash, clock, result.summary["feasible"], result.summary["gap"])

misses = omissions(sessions, plans)
print(misses[["signal", "fixed_gap", "adjusted_gap", "later_tickets"]])
print(paired(sessions, plans, block=3, draws=19_999, seed=1729))
```

`omissions` drops each filled signal separately and recalculates all later
lot counts, admission decisions and cash movements. The arithmetic
`fixed_gap` simply subtracts the missed trade's net profit. Its difference
from `adjusted_gap` isolates the effect of later decisions.

`paired` compares reversal with the fund, both fixed directions and the
split. For each month it subtracts the comparator's log wealth change from
reversal's, beginning with equal capital. It resamples the **same circular
blocks of months across all four comparisons**. Multiplying the monthly
mean by 1,200 gives annualized log percentage points. Marginal 2.5% and
97.5% empirical quantiles describe each resampled contrast. The simultaneous
lower bound subtracts the 95th percentile of the largest centered contrast
in each draw. Try block lengths 1, 3, 6 and 12 where sufficient months
exist. One block spanning the full series leaves the circular mean unchanged.
The resampling function rejects funding failures. Its draw fractions describe
sensitivity to this particular path and resampling model. They do not
establish future profitability.

For a continuous account across adjacent windows, concatenate the sorted
live sessions and bars, retain one initial warmup prefix and match once
over the combined path. Running each window independently resets cash,
units, pending claims and loss streaks. The reported compound growth rate
uses the number of represented calendar months. Daily drawdown starts at
initial capital before purchase and pledge costs.
