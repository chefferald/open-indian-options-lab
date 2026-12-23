# Study design and interpretation

The primary question is whether a fixed, self-financed options rule improves account growth over a liquid-fund alternative. A second question is whether the same market signal still helps after matching investment opportunities, execution times and funding constraints. These questions have different controls.

## 1. The experiment

| Partition | Inclusive historical window | Purpose |
| --- | --- | --- |
| Development | 2007-01-01 to 2017-10-31 | Build the design and assess training behavior |
| Validation | 2017-11-01 to 2022-09-30 | Challenge stability and capital assumptions |
| Test | 2022-10-01 to 2026-09-30 | Reproduce the previously opened final period |

Each account resets at the start of a partition. Historical features may use earlier observations. Pooling endpoints would imply a different investment history. The synthetic profile substitutes its own dates.

The [design](../src/indiaopts/design.json) and [experiment generator](../src/indiaopts/run.py) specify the family. The primary tier starts at ₹1,000,000, trades monthly NIFTY contracts and budgets 4% for one new order. Other accounts start at ₹300,000, ₹500,000 or ₹2,000,000. The four budgets are 2%, 4%, 7% and 11%. This budget controls the ex-ante estimate. It is no guarantee of a maximum realized loss.

### Primary rules

Widths and distances below are percentages of signal-day spot. Each target uses the nearest listed strike with ties going to the lower strike. Missing or collapsed wings disqualify the structure.

| ID | Position or gate |
| --- | --- |
| `put_credit` | Sell a 2% out-of-the-money put and buy the 5% put. |
| `call_credit` | Sell a 2% out-of-the-money call and buy the 5% call. |
| `condor` | Combine the put and call credits. |
| `iron_fly` | Sell both at-the-money options and buy wings 3% away. |
| `rich_fly` | Enter the fly only if ATM implied volatility exceeds 1.10 times trailing EWMA volatility. |
| `long_straddle` | Buy the at-the-money call and put at the same strike. |
| `bull_call` | Buy the at-the-money call and sell a call 3% higher. |
| `bear_put` | Buy the at-the-money put and sell a put 3% lower. |
| `trend` | Use the bull call after a positive 63-session log return and the bear put otherwise. |
| `reversal` | Use the bull call after a negative five-session log return and the bear put otherwise. |
| `skew_put` | Require 98% put implied volatility to exceed 102% call implied volatility by more than 0.025 before selling a put spread. |
| `blend` | Start separate trend and rich-fly sleeves at half capital each. Sum the two accounts without cross-funding them. |

The full grid includes fourteen controls, secondary NIFTY and BANKNIFTY schedules, and execution, carry, sizing and stress variants. Variants apply one change at the reference tier. The complete roster is generated programmatically. Choosing the best result from that grid creates an additional selection problem.

## 2. Information and execution clocks

1. On the first indexed weekday of the month, consider listed expiries in that month 15–35 days away. Select the latest one. The weekly experiment uses an expiry-day signal and the next listed maturity 4–10 days away under the [calendar filters](../src/indiaopts/market.py).
2. Determine direction, strikes, allowable debit, risk allowance and intended lots using that snapshot and earlier information. Each leg needs at least 100 prior contracts and open interest equivalent to 50 lots. The weakest leg caps the order at 1% of contract volume, 2% of open interest in lots and ten lots.
3. Size in whole lots. Intersect that limit with the risk budget and an 80% capital budget after ticket buffers. The long-leg payment is prefunded. The collateral proxy takes the greater of estimated loss and a short-notional reserve, plus a conditional expiry buffer. A separate check stresses the reserve by 1.5×. These are model assumptions. Exact historical margin and broker release timing require separate evidence.
4. Attempt entry on the next indexed weekday. Adjust each reference price against the trader by the next whole tick above the greater of 0.25 points and `0.005 × premium + 0.000025 × spot`. Recheck price bounds, limits, listings and funding. Daily close references are a fill model. They cannot establish a simultaneous multi-leg trade.
5. Mark the position daily. Missing or incoherent interim marks receive the adverse payoff bound and a flag. Early liquidation variants retry failed observations. At expiry the baseline applies intrinsic settlement and modeled charges. An unresolved settlement raises an error.

The [order design](../src/indiaopts/strategies/orders.py), [execution engine](../src/indiaopts/execution.py) and [ledger](../src/indiaopts/account.py) keep intended size separate from the matched path. For a baseline account, the sum of reference gains less slippage and fees must equal its change in wealth. Reserve usage and losses are reported separately. Idle broker cash earns zero in the primary study. Half and full carry are sensitivities.

## 3. Pricing and forecasting

[Pricing functions](../src/indiaopts/models/pricing.py) include a discounted Black model, implied-volatility inversion, analytic Greeks, a binomial check and a compensated jump mixture. ATM put-call parity supplies a forward estimate. The rate proxy uses lagged growth of the cash control. Hypothetical option values are used to construct the classroom market. In historical runs, the strategy cannot fill a missing quote with a theoretical price.

The [forecast exercise](../src/indiaopts/models/forecast.py) compares trailing variance, EWMA, implied volatility, a log HAR-style regression, ridge and randomized trees. Directional controls include a frequency estimate, logistic regression and tree probabilities. The scale decomposition draws on [Corsi’s HAR model](https://statmath.wu.ac.at/~hauser/LVs/FinEtricsQF/References/Corsi2009JFinEtrics_LMmodelRealizedVola.pdf). This implementation uses squared daily returns as a variance proxy.

Five- and 21-session targets begin *after* the feature date. Quarterly refits train on matured labels only, exclude targets crossing partition cutoffs and leave at least one complete session between the last training outcome and the new quarter. Scaling is fit inside training. The output includes both predictions and future outcomes for scoring. Only explicitly selected predictions may enter decision rules. Improved forecast loss alone says little about transaction-level profitability.

## 4. Inference and selection

For rule `j` and month `t` the primary statistic is the mean of `log(1 + r[j,t]) − log(1 + cash[t])`. The alternative is positive excess growth. Use the complete paired month panel including periods in which an account stayed in cash. A strategy can make money in rupees and still lose this comparison.

- Draw 19,999 circular block resamples with the same month indices for all twelve rules. The main block length is three months. Lengths one, six and twelve are sensitivity checks. Center bootstrap means for the one-sided null and use the plus-one correction.
- Require at least 24 months, 12 active monthly cohorts, positive account survival and non-degenerate finite samples. Ineligible rows receive a p-value of one. Apply [Holm’s step-down procedure](https://www.ime.usp.br/~abe/lista/pdf4R8xPVzCnX.pdf) across twelve rules within a partition and block length. The nominal threshold is 5%. This correction does not cover a later search across all variants and windows.
- Read the basic bootstrap interval alongside the HAC standard error, lower-tail mean loss and daily peak-to-trough drawdown. A negative lower-tail loss statistic can occur if even the tail is profitable. Short samples make all of these estimates uncertain.
- Pre-test diagnostics split development and validation into eight chronological blocks and score all 70 four-block choices. They track how often an in-sample winner falls below the median elsewhere, following the stability question in [Bailey and colleagues](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf). Overlapping partitions are dependent. Development-only allocation estimates are exploratory and capped at full capital.

See [the statistical implementation](../src/indiaopts/stats.py) and [ranking diagnostics](../src/indiaopts/selection.py). Root seed 241217 is combined with experiment tags so changing loop order does not change the resamples.

## 5. Five-year scenarios

[The risk module](../src/indiaopts/risk.py) runs 30,000 paths over 60 monthly steps for validation and test separately. It compares three-month blocks with single-month and six-month resampling, Student-t log innovations, removal of positive excess growth plus a cost shock, and disruptions to active months. The disruption subtracts 15 percentage points with a 1% monthly draw conditional on activity. These scenarios are assumptions about possible environments.

A separate eight-rule simulation reconstructs order opportunities and verifies historical terminal balances to the paise before resampling and resizing integer lots against changing wealth. It reports paths with no trades, shortfalls, losses, drawdown and unrecovered peaks. The scenarios cannot create a missing market regime or prove a probability of ruin. Five-year projections from a shorter window depend strongly on assumed stationarity.

## 6. What to test next

The [funding replay](funding.md) purchases fund units and tracks expiry claims, so a modeled premium cannot silently become available capital. The [clock comparison](paired.md) holds the order fixed and studies uncertainty in paired price gaps. The [operations replay](operations.md) tests posting delays and the cash needed to cover a partial short sale. None substitutes for authorized time-stamped bids, offers, depth, order acknowledgements and settled cash movements.
