# Research findings and verification record

## What did the investigation establish?

**The historical study did not establish a repeatable edge that could be executed with real money.** The twelve prespecified primary monthly rules failed to beat the liquid-fund alternative over each of the three complete historical windows. A positive option payoff could coexist with lower account wealth once idle cash and costs were included.

Three observations are especially useful for replication.

1. **Choose the right counterfactual.** A funded reversal strategy looked more attractive under generous cash-yield assumptions. A funded put spread also led in a recent window. The earlier windows and missed-entry checks gave insufficient support for a durable timing effect. Compare the same capital placed entirely in the matched fund, both fixed directions and a split account. Inspect the effect of removing individual trades and resizing later orders.
2. **Keep the same opportunities in both samples.** The two clocks can appear equally well covered even when they observe different orders. Match on date and intention before comparing price gaps. Shared dates and repeated legs are sources of dependence. An off-grid price can affect multiple strategies.
3. **Follow cash through the final message.** A margin estimate that passes at entry cannot prove the desk can cover a partial short fill. A sale acknowledgement, cancellation request, final execution report and posted bank balance answer different questions. The [operations example](operations.md) makes the difference testable.

The investigation also considered other venues, single-stock options and hedged alternatives. Their data and execution requirements were unresolved. They have no executable performance claim in this release. Two earlier secondary ETF drawdown readings were withdrawn following data-quality checks. Those figures are excluded from the conclusions. Revalidate secondary price series independently.

## What was reproduced before publication?

The checks below ran privately against the archived calculations, using the release implementation and locally normalized inputs. The comparison excluded personal identifiers, provider labels and provenance manifests from the public release. No matching file or fingerprint of a licensed observation is required to run the example.

| Stage | Comparison | Outcome |
| --- | --- | --- |
| Daily engine, forecast and inference | Ten account and four forecast artifacts per partition across three historical partitions | All 42 files matched byte for byte |
| Allocation and rank stability | Development allocation and pre-test rank tables | Both files matched byte for byte |
| Risk | Seven simulations per later partition, including whole-lot sizing | All 14 files matched byte for byte |
| Original two-clock diagnostic | Three pairs of detailed and summary tables under `--legacy-clock` | Exact field equality after removing the provider label |
| Matched funding | 5,040 configuration keys and 44 comparable numeric fields, including fills, lots, cash, NAV effects, costs, terminal wealth, fund and drawdown | All keys matched. Numeric checks used absolute tolerance 0.00001 with no relative tolerance |
| Paired bounds and order operations | Constructed counterexamples, enumerated boundary cases and independent arithmetic checks | Method-level tests. No claim of a full historical replay of the later field investigations |

**The current minute default is stricter than the original replay.** It excludes a minute if any of its four prices misses the study tick grid. That changed classification on 31 strategy-and-clock rows in the final period. Those rows need not represent 31 distinct market events. Earlier-period classifications were unchanged. The legacy switch preserves the prior comparison for auditing. The stricter screen is a known-data sensitivity and has no fresh holdout.

A successful replay shows that the same software logic produces the same calculations on matched inputs. It shares assumptions and inputs with the source study. Independent teams can reproduce the design with licensed inputs, but the public checkout alone cannot reconstruct the exact historical series, original vendor revisions, discretionary source repairs or private archive. The public example does not estimate historical returns.

## What remains uncertain?

| Claim | Evidence needed to revisit it |
| --- | --- |
| The basket can be traded near the modeled price | Entitled, time-aligned quotes and size on every leg, documented order priority, partial fills, cancellations and rejected orders |
| The collateral plan is feasible | Dated margin files, broker-specific collateral eligibility, cash restrictions, transfer receipts and actual settlement confirmations |
| A signal adds value over fixed directions | A prospectively frozen comparison with matched capital, identical trade opportunities, common calendar sampling and no retuning |
| Results survive selection | Independent data custody, new observations unavailable during model development, registered multiplicity treatment and publication of failures |

No test in this repository sends an order or simulates an exchange queue from daily bars. The most useful contribution is an independently checkable failure case. See [contributing](../CONTRIBUTING.md) for how to share one without exposing market records.
