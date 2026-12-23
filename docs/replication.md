# Replication guide

There are two different questions. Does the software reproduce a calculation with known inputs? Would an untouched market sample support the proposed strategy? The steps here address the first question. Reusing the historical test period cannot answer the second one.

## 1. Set up an isolated environment

Use the [installation steps](../README.md) with CPython 3.12. The release environment used Python 3.12.16. The [pinned file](../requirements.txt) includes numerical libraries, transitive dependencies and the test and build tools. To install offline, prepare a wheel directory on a connected machine with the **same Python, operating system and architecture**.

```sh
python -m pip download --only-binary=:all: -r requirements.txt -d ../wheelhouse
```

Transfer those wheels and the source checkout to the analysis machine. In a new virtual environment, run

```sh
python -m pip install --no-index --find-links ../wheelhouse -r requirements.txt
python -m pip install --no-index --no-build-isolation -e .
python -m pip check
python -m pytest -q
```

No internet access is required for the analysis. An editable install reads Python source from the working tree. Finish any edits before you freeze a run. Keep separate checkouts for comparisons across revisions.

## 2. Run the public benchmark

```sh
python -m indiaopts demo --full --out runs/full
python -m indiaopts verify --data runs/full/inputs --out runs/full/results
python examples/trace.py runs/full/results
```

The generator uses an independent seeded random walk for the example market, with correlated underlying returns, invented weekday listings, a constant lot of 50 and artificial fees. Sessions in 2029–2030 provide warm-up. Each 24-month block from 2031 through 2036 is a separate account. Both symbols have synthetic weekly listings. The historical weekly windows do not apply to this profile.

The shorter `demo` without `--full` runs the same twelve primary accounts. Expect 24 signal dates, 312 intention rows including both blend sleeves and 48 inference rows in **each** short partition. Expect 814 configurations per synthetic partition in full mode. The first simulated test bull call has a net change of ₹9,295.82. See [the trace](../examples/trace.py) for the underlying equality tests.

### Add the execution and funding experiments

Run these from the same environment after the main study. Their output folders are new and each command starts by verifying the main run.

```sh
python -m indiaopts minutes --data runs/full/inputs --out runs/full/results --bars runs/full/inputs/minutes
python -m indiaopts funding --data runs/full/inputs --out runs/full/results --funds runs/full/inputs/funds
python -m indiaopts risk --data runs/full/inputs --out runs/full/results
```

- `minutes` pairs frozen close intentions against 15:15 and 15:20 snapshots. The generated minute bars are mechanical perturbations of the daily example. Use `--legacy-clock` only to reproduce the older OHLC screen in a separate `minutes_legacy/` folder. [Why the two differ](evidence.md).
- `funding` produces 5,040 rows in `funding/accounts.csv`. It crosses three cash fractions, two collateral policies, optional loss stops, three settlement clocks, eligible fund plans, issuance assumptions, signals and capital sizes. It also runs the half-size accounts needed for the two independent sleeves. For individual ledgers, unit sales and missed-entry experiments see [funding](funding.md).
- `risk` requires the full grid. It produces 14 CSVs, including the monthly integer-lot reconstruction. This stage uses more CPU and memory than the short demonstration. [Risk assumptions](methods.md).

The three standalone [funding](../examples/funded.py), [price-pairing](../examples/paired.py) and [operations](../examples/operations.py) examples can be run independently of an account simulation.

## 3. Freeze your own historical inputs

Follow the [data contract](data.md). Create a disposable schema reference with `python -m indiaopts generate --out runs/schema`. Start your historical bundle in a separate empty directory so that invented schedules cannot leak into the real replay. The following paths are examples of sibling directories outside the checkout.

```sh
python -m indiaopts run --full --hold-test --data ../licensed/normalized --out ../analysis/replay
```

Inspect development and validation summaries, account ledgers and pre-test diagnostics. Verify the chain calendar, fee intervals, denominator, missing sessions and attempted-order counts. Record the revision and pre-test manifest in your own independent audit system. Do not revise the decision rule to fit a known test outcome.

```sh
python -m indiaopts release --data ../licensed/normalized --out ../analysis/replay
python -m indiaopts verify --data ../licensed/normalized --out ../analysis/replay
python -m indiaopts minutes --data ../licensed/normalized --out ../analysis/replay --bars ../licensed/minutes
python -m indiaopts funding --data ../licensed/normalized --out ../analysis/replay --funds ../licensed/funds
python -m indiaopts risk --data ../licensed/normalized --out ../analysis/replay
```

Omit `--hold-test` for a single uninterrupted replication. Historical coverage can vary by provider. Under the original windows the full historical study produced 702 configurations in development and 814 in each later partition. A weekly family is skipped when there are no scheduled dates. The complete study assumes sufficient capital and complete settlement paths for the listed hypotheses. Reconcile deviations before comparing returns.

## 4. Read and verify the output

All paths below are relative to the results directory. Replace `S` with `development`, `validation` or `test`.

| File | What to check |
| --- | --- |
| `report.html` | Offline overview with separate period labels. The view is derived from the underlying tables. |
| `backtests/S/summary.csv` | One row per configuration. Compare `final_inr`, `cash_end`, `passive_end`, drawdown, costs, shortfalls and cohort count. |
| `backtests/S/events.parquet` | Every decision, including gates, rejected entries and partial fills. The keys include configuration ID, signal and sleeve strategy. |
| `backtests/S/legs.parquet` | Reference-tier order prices, signs, cash flows and fee components. Each expiry row reverses the original sign. |
| `backtests/S/daily.parquet` | Marked equity, margin, reserve and stale flags for the reference and main base accounts. |
| `backtests/S/primary_monthly.csv` and `benchmark_monthly.csv` | Align month keys before subtracting benchmark log returns. The broader grid is in `monthly.csv.gz`. |
| `backtests/S/inference.csv` | Primary three-month blocks and three sensitivity lengths. Start with `eligible` and `p_holm`. |
| `experiments/S/forecast_21.parquet` | Last training label, start of fit, predictions and subsequent outcomes. The five-session horizon is stored separately. |
| `diagnostics/` | Pre-test rank stability and development-only allocation estimates. |
| `lock.json`, `pretest.json`, `test-opened.json`, `completed.json` | Frozen code, inputs, execution mode, package versions and release sequence. Keep these private with the ledgers. |

The lock hashes the normalized files, including held files, without decoding the held option chain during the pre-test stage. `release` requires intact earlier manifests and exclusively creates the opening marker. `verify` rechecks core calculations against the recorded file hashes. It does not rerun the models or certify data quality. The HTML view is outside the hash comparison. Each optional study writes its own checksums. These local records detect mistakes but cannot establish independent custody against someone able to replace the entire folder.

### If a check fails

- **Output directory exists.** Choose a new directory. Preserve the old run, including any partial test-opening marker.
- **Frozen inputs changed.** Recreate the original environment and source revision or record a new experiment. A change to funds or market terms is a new input vintage.
- **Missing control, ambiguous lot or unresolved settlement.** Audit the licensed inputs. Never patch a hole with a favorable hypothetical fill.
- **Different outputs across machines.** Compare calendar keys, statuses and quantities first. Then compare cash identities and floating-point tolerances. Serialization, numerical backends and package builds can change bytes. An exact local match does not guarantee bitwise equality on every platform.

For a second independent computation use a new output path, the same locked inputs and the same version. Compare both successes and rejections. Keep private data, generated results and their hashes off public issue trackers.
