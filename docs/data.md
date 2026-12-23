# Normalized input contract

Every example can be generated locally. For historical work you supply all observations and schedules. There is no bundled historical sample or download script. A public web page alone does not establish redistribution rights. Check permissions for your specific use and retain the license, provenance, revision time, file digests and exceptions privately.

## Directory layout

Run `python -m indiaopts generate --out runs/schema` for a complete **invented** example, including the two optional side inputs. Inspect the dtypes with `pandas.read_parquet`. Create your licensed bundle separately.

```text
normalized/
  profile.json
  spot.parquet
  lots.csv
  fees.csv
  expiry_relabels.csv
  legacy_adjustments.csv
  development_NIFTY.parquet
  development_BANKNIFTY.parquet
  validation_NIFTY.parquet
  validation_BANKNIFTY.parquet
  test_NIFTY.parquet
  test_BANKNIFTY.parquet
minutes/
  development.parquet
  development_coverage.csv
  ... repeat for validation and test
funds/
  development_regular.csv
  validation_regular.csv
  validation_direct.csv
  test_regular.csv
  test_direct.csv
```

Use `{"profile":"historical"}` for the historical dates in [study.json](../src/indiaopts/study.json). The synthetic profile selects different dates and weekly eligibility. Both profiles require every core file, even for the short suite. The optional side inputs are required only by their own commands.

Use ISO dates in CSV and timezone-naive local midnight dates in Parquet. The reference `date` column must be a timestamp, such as pandas `datetime64[ns]`. Use the Indian exchange session date. Use plain numbers without separators, prices in index points, account amounts in INR, and decimals for rates. The [paired](paired.md) and [operations](operations.md) modules have separate integer-paise schemas.

## Session reference

One row per indexed session including special sessions, unique and ascending. These are the exact columns in `spot.parquet`. Store numeric columns as floating point and flags as booleans.

| Fields | Definition |
| --- | --- |
| `date` | Local session calendar. Include prior observations before the first evaluation date. |
| `NIFTY`, `BANKNIFTY` | Positive underlying closing levels. The engine also uses the corresponding close at expiry for settlement. Verify that mapping before applying it to a different contract. |
| `NIFTY_open`, `BANKNIFTY_open` | Same-session opening levels. Leave unavailable marks missing. |
| `NIFTY_disputed`, `BANKNIFTY_disputed` | Cross-check flag known at signal time. A true value prevents a new order. |
| `cash`, `passive`, `direct` | Positive growth indices or consistently adjusted NAV levels for a liquid fund, a passive broad index fund and its alternative plan. Compare like-for-like share classes. |
| `cash_age`, `passive_age`, `direct_age` | Calendar days since the observation used. No future publication can fill an earlier row. Cash and passive require marks no older than seven days over the evaluation window. |
| `INDIA_VIX`, `USDINR`, `GOLDBEES`, `NIFTYBEES`, `SENSEX` | Volatility index in percentage points, exchange rate, adjusted ETF prices and secondary index level. Use nulls for genuine historical gaps. |

Use full prior history where authorized. Allow at least 126 trading sessions for rolling features, then 252 eligible training observations, the forecast horizon and the embargo for fitted models. Some models can legitimately be absent in earlier periods. The monthly cash return also needs a preceding control mark. Align NAVs by the most recent prior observation and record age. Adjust for unit conversions before computing returns. The funded model instead keeps native units with a divisor.

## Daily chains

Each partition and symbol has one table. Use the label known **on each observation date**. Preserve all listed strikes including inactive ones. Restrict the time to expiry to 0–70 calendar days inclusive. Each `date, expiry, strike, option_type` key must be unique.

| Field | Type and units |
| --- | --- |
| `date`, `expiry` | Observation and listed contract expiry. |
| `option_type`, `strike` | `CE` or `PE` and a positive numeric strike. |
| `open`, `high`, `low`, `close` | Premium per underlying unit. Active observations require positive, coherent prices on the study’s 0.05 point grid. |
| `volume` | Nonnegative whole **contracts** traded in the session. Convert underlying units using the vintage lot size first. |
| `oi` | Nonnegative open interest in **underlying units**. |
| `file_lot` | Positive integral units per contract, or a floating-point null when unavailable. Selected rows with known units must agree with the supplied schedule. |
| `traded` | Boolean. True exactly when volume is positive and both open and close are within a positive low and high. |

Verify coverage against a separate session and listing calendar. A missing day, inactive listing and unlisted contract have different meanings. Reconcile discrepancies with another authorized source, preserve a private audit log and flag unresolved spot conflicts. Never substitute an adjacent contract for a missing leg. The [validators](../src/indiaopts/validation.py) check structural consistency. They cannot detect every missing listing or a plausible price in the wrong units.

## Point-in-time terms

Use exactly the following UTF-8 CSV headers. Include header-only files when no relabel or settlement exception applies. Document the evidence for every interval privately.

**`lots.csv`**

```text
symbol,cycle,trade_from,trade_to,expiry_from,expiry_to,units
```

Use `NIFTY` or `BANKNIFTY` with `monthly` or `weekly`. Both date ranges are inclusive. A trade and expiry must resolve to one row. Different expiries on the same trading day can use different lot sizes.

**`fees.csv`**

```text
from_date,to_date,stt_sale,sale_base,stt_exercise,exercise_base,exchange,ipft,sebi,stamp_buy,stamp_sell,tax_service,tax_sebi,clearing
```

Dates are inclusive. All charge columns other than the two bases are fractions, so 0.1% is `0.001`. `sale_base` is `premium` or `strike_plus_premium`. `exercise_base` is `none`, `intrinsic` or `underlying_close`. The [fee code](../src/indiaopts/rules.py) separates variable charges and fixed brokerage. Supply the original vintage tariff for each date, including the final study date for the static-rate sensitivity. Model approximations include per-leg tickets, exercise turnover, investor-specific stamp charges and rounding. Reconcile to actual trade confirmations before relying on these amounts.

**`expiry_relabels.csv`**

```text
symbol,first_trade_date,old_expiry,revised_expiry
```

Apply a label change only from `first_trade_date`. Include holiday changes that were announced after a contract had already been selected. The public code has no hidden one-off relabel table.

**`legacy_adjustments.csv`**

```text
symbol,nominal_expiry,actual_expiry,evidence_by_date
```

Use for settlement exceptions that do not change the earlier selection label. `evidence_by_date` may be blank where the original announcement date is unknown. It is audit metadata. An actual settlement outside the path stops the replay.

## Optional minute data

For each split provide a `S_coverage.csv` with `date,covered`. Enumerate all entry dates selected for the audit, including those where coverage failed. `covered` is a boolean indicating independent session coverage. An omitted date is outside the study. Keep coverage decisions independent of the P&L.

The accompanying `S.parquet` contains only the NIFTY observations for those dates, with columns

```text
date,expiry,option_type,strike,clock,open,high,low,close,volume
```

Use strings `15:15` and `15:20` in Indian local time. Document whether the timestamp labels the start or end of a minute. Here `volume` is **underlying units in that minute**. Normalize it independently of the daily volume field. Include the original contract key and leave unavailable bars absent. Repeated valid keys are unusable. Both clocks must refer to the same frozen intention. The earlier replication window considered next-session entries in 2017–2020 and 2024-10-01 through 2026-07-21. Execution at those prints remains hypothetical.

## Optional fund calendars

The five `funds/` files use `date,nav,divisor,settlement` in that order. Supply exactly one prior indexed session and every live session of the partition. Use native NAV per unit and a positive cumulative consolidation divisor. Supply an explicit prior mark. Leave a missing NAV blank to carry the last one available. A new divisor and the final session each require a fresh mark. For every expiry supply the independently verified confirmation date in `settlement` or leave it empty to use a flagged indexed fallback. The standalone [funding example](funding.md) uses a wider session schema because it also computes signals from the CSV.

## Reference starting points

The [NSE derivatives reports](https://www.nseindia.com/all-reports-derivatives) and [contract specifications](https://www.nseindia.com/products-services/equity-derivatives-contract-specifications) help identify series and contract conventions. Check dated exchange and clearing circulars for changes. [Nifty Indices historical data](https://www.niftyindices.com/reports/historical-data) and [AMFI NAV history](https://www.amfiindia.com/net-asset-value/nav-history) are useful cross-checks. Confirm entitlements, corporate actions, clock definitions and vendor revisions independently. These links do not supply a complete, interchangeable historical bundle.
