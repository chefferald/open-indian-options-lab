"""Replay an invented monthly chain or a pair of locally supplied CSV files."""

from argparse import ArgumentParser
from pathlib import Path

import pandas as pd

from indiaopts.funded import RULES, Funding, make_plans, run_plans, synthetic_inputs
from indiaopts.shared import DATA


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=Path, help="Local session and fund marks CSV")
    parser.add_argument("--chain", type=Path, help="Local option closing bars CSV")
    parser.add_argument("--out", type=Path, help="New directory for local CSV reports")
    parser.add_argument("--rule", choices=RULES, default="reversal", help="Detail report rule")
    parser.add_argument("--capital", type=float, default=1_000_000)
    parser.add_argument("--cash", type=float, default=0.20, help="Opening cash fraction")
    parser.add_argument("--unpledged", action="store_true")
    parser.add_argument("--fresh", action="store_true", help="Charge modeled unit issue duty")
    parser.add_argument("--halt", action="store_true", help="Stop on three consecutive losses")
    parser.add_argument("--clock", choices=("indexed", "scheduled", "delayed"), default="scheduled")
    parser.add_argument("--transfer", choices=("locked", "redeem", "late_bank"), default="locked")
    parser.add_argument("--variant", choices=("base", "double_slip", "quad_slip"), default="base")
    args = parser.parse_args()
    if bool(args.sessions) != bool(args.chain):
        parser.error("Supply both --sessions and --chain or neither")
    if args.sessions:
        sessions, chain = pd.read_csv(args.sessions), pd.read_csv(args.chain)
        print("Local inputs")
    else:
        sessions, chain = synthetic_inputs()
        print("Synthetic demonstration with invented prices and dates")
    print("Teaching schedules" if DATA is None else "Locally configured schedules")
    cfg = Funding(
        capital=args.capital,
        cash_fraction=args.cash,
        pledged=not args.unpledged,
        fresh=args.fresh,
        halt=args.halt,
        clock=args.clock,
        transfer=args.transfer,
    )
    plans = make_plans(sessions, chain, variant=args.variant)
    books = {rule: run_plans(sessions, plans, rule, cfg) for rule in RULES}
    panel = pd.DataFrame([b.summary for b in books.values()])
    panel["variant"] = args.variant
    cols = "rule fills lots pending_skips feasible options_net idle_cost control wealth gap".split()
    print(panel[cols].round(2).to_string(index=False))
    if not panel.feasible.all():
        print("Funding failures invalidate the affected paths. Inspect the daily records.")
    if panel.indexed_fallbacks.any():
        print("Missing scheduled dates used the next indexed session as a fallback.")
    book = books[args.rule]
    print(f"\nMonthly detail for {args.rule}")
    cols = "sleeve signal direction requested intended desk filled reason net".split()
    print(book.decisions[cols].round(2).to_string(index=False))
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        panel.to_csv(args.out / "comparison.csv", index=False)
        book.daily.to_csv(args.out / "daily.csv")
        book.decisions.to_csv(args.out / "decisions.csv", index=False)
        book.transfers.to_csv(args.out / "transfers.csv", index=False)


if __name__ == "__main__":
    main()
