# Open Indian Options Lab

[![Research checks](https://github.com/chefferald/open-indian-options-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/chefferald/open-indian-options-lab/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-285681)](pyproject.toml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f66)](LICENSE)

**Can an Indian index options strategy beat the cash it ties up?** This Python lab follows a trade from yesterday’s signal to whole-lot sizing, modeled fills, settlement and the return on the entire account. It keeps rejected orders in the ledger. You can see when a promising spread disappears because the account cannot pay for its protective leg.

The historical investigation **did not establish a durable, executable edge**. Some results depended on the period, available cash, or a handful of entries. The [research notes](docs/evidence.md) explain how to challenge that conclusion and what evidence is still missing.

[Run the study](docs/replication.md) · [Understand the methods](docs/methods.md) · [Prepare licensed inputs](docs/data.md) · [Contribute](CONTRIBUTING.md)

## Try it in five minutes

Use Python 3.12 and a new output folder. The commands below use a POSIX shell. On Windows, activate with `.venv\Scripts\Activate.ps1` in PowerShell.

```sh
git clone https://github.com/chefferald/open-indian-options-lab.git
cd open-indian-options-lab
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-build-isolation -e .
python -m indiaopts demo --out runs/first
python examples/trace.py runs/first/results
```

Open **`runs/first/results/report.html`** locally. It compares twelve monthly rules with cash and passive exposure, with links into the ledgers. All example observations are **invented**. After installation the calculations work offline without a broker, API key or external data service.

### Trace one trade

The example follows the first filled bull call spread in the synthetic test period. Three lots of 50 units buy the 8,700 call and sell the 9,000 call. The next session’s simulated entry costs ₹15,615 before fees.

| Component | Synthetic account effect |
| --- | ---: |
| Gross profit at reference prices | +₹9,616.97 |
| Adverse movement in modeled entry prices | −₹180.00 |
| Trading and exercise charges | −₹141.15 |
| **Net change** | **+₹9,295.82** |

[The trace](examples/trace.py) independently sums all four leg cash flows, checks the cost decomposition and reconciles all 22 filled trades to the final balance. This is a calculation check. A winning invented trade says nothing about expected returns.

## Pick a research question

| Question | Run from this checkout | Read next |
| --- | --- | --- |
| What happens across risk budgets, capital sizes, weekly contracts and bank index options? | `python -m indiaopts demo --full --out runs/full` | [Study design](docs/methods.md) |
| Can the fund and settlement account support a trade? | `python examples/funded.py` | [Fund units and cash](docs/funding.md) |
| How much does changing the intraday clock matter when some bars are suspect? | `python examples/paired.py` | [Paired price bounds](docs/paired.md) |
| What if a bank receipt is late, a short fills partially, or a cancellation races a fill? | `python examples/operations.py` | [Cash and order events](docs/operations.md) |
| Can I repeat the full study on my data and simulate five-year paths? | `python -m indiaopts --help` | [Replication guide](docs/replication.md) |

## What ships

- A fixed family of twelve strategies, fourteen controls, whole-lot execution and an account simulator for NIFTY and BANKNIFTY research.
- Chronological forecast comparisons, paired block inference, multiple-testing correction, ranking stability and 30,000-path risk experiments.
- A synthetic market generator, explicit input schemas, offline reports, tests and local checksums. An optional hold separates validation from test release.

**Historical inputs are separate.** Supply your own authorized prices, NAVs, calendars and vintage-specific schedules to replay the historical design. This repository distributes no historical market records, client information, vendor archives or private results. The [verification record](docs/evidence.md) separates the local historical comparisons from checks anyone can perform here.

## Development

```sh
python -m pytest -q
ruff check src tests examples scripts
ruff format --check src tests examples scripts
python scripts/check_public.py
```

Start with the [contribution guide](CONTRIBUTING.md). Small synthetic counterexamples, independent accounting checks and documented failure cases are particularly useful. Keep market and account data outside your checkout.

The code and accompanying documentation are under the [MIT license](LICENSE). Cite the software with [CITATION.cff](CITATION.cff). This is research software. It has no broker integration and provides no investment recommendation.
