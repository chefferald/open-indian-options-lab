# Contributing

A useful contribution makes a research claim easier to check. Good first projects include an independent ledger identity, a minimal example of a stale quote changing selection, or a test that perturbs future observations without changing an earlier decision.

## Protect inputs first

Use invented fixtures in Python. Keep licensed files, real fills, account details, environment variables, local paths, provider identifiers, derived price series and screenshots off GitHub. Do not upload a private file to illustrate a parsing problem. Reduce the problem to a synthetic example with the same schema. Never copy a licensed archive, even into an ignored directory in a pull request.

## Local workflow

1. Fork the project, work on a branch and follow the [installation guide](README.md).
2. Describe the expected behavior before modifying the implementation. Write a test that fails on the old behavior.
3. Keep the historical specification stable. Put alternative hypotheses in a separate experiment with a clear name and a prespecified comparison. State the capital base, information time, fill rule, benchmark, costs and rejection criterion.
4. Run the checks below and review the complete staged diff before pushing.

```sh
ruff format src tests examples scripts
ruff check src tests examples scripts
python -m pytest -q
python -m indiaopts demo --out runs/check
python examples/trace.py runs/check/results
git diff --cached --check
python scripts/check_public.py
```

Stage individual reviewed files before using the index check. It scans tracked content and relative Markdown links. It cannot recognize every private observation. Review your entire branch history as well as the final diff.

## What reviewers need

Explain which previously observable inputs drive the result and why no future information enters. Include a deterministic command, the expected result on invented data, an adverse case and a short statement of limitations. A change in results requires an explanation. Negative results, rejection counts and unchanged conclusions are welcome. A rerun of an already examined test period is exploratory.

Contributions are offered under this project’s [MIT license](LICENSE). Submit only work you can share under those terms. Respect the [code of conduct](CODE_OF_CONDUCT.md) and follow the [security guide](SECURITY.md) for sensitive reports.
