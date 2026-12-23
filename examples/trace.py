"""Reconcile one simulated trade two ways, then verify the entire cash account."""

import argparse
import json
import math
from pathlib import Path

import pandas as pd


def trace(results: Path):
    if json.loads((results.parent / "inputs" / "profile.json").read_text()) != {
        "profile": "synthetic"
    }:
        raise ValueError("Use a synthetic demo folder")
    folder = results / "backtests" / "test"
    uid = "NIFTY.monthly.bull_call.1000000.balanced.base"
    events = pd.read_parquet(folder / "events.parquet", filters=[("id", "==", uid)])
    orders = events.loc[events.filled > 0].sort_values("signal")
    row = orders.iloc[0]
    legs = pd.read_parquet(folder / "legs.parquet", filters=[("id", "==", uid)])
    selected = legs.loc[legs.signal == row.signal]
    by_legs = (selected.cashflow - selected.fees).sum()
    by_costs = row.pre_cost - row.fee - row.slippage
    summary = pd.read_csv(folder / "summary.csv").set_index("id").loc[uid]
    if not (
        len(selected) == 4
        and math.isclose(row.pnl, by_legs, abs_tol=1e-6)
        and math.isclose(row.pnl, by_costs, abs_tol=1e-6)
        and math.isclose(orders.pnl.sum(), summary.net_inr, abs_tol=1e-5)
    ):
        raise ArithmeticError("The trade or account failed to reconcile")
    print("Invented monthly bull call | first filled test trade")
    print(row.signal.date(), row.structure, int(row.filled), "lots x", int(row.unit), "units")
    print(
        selected[["date", "action", "right", "strike", "side", "price", "cashflow", "fees"]]
        .round(4)
        .to_string(index=False)
    )
    print(
        f"Reference {row.pre_cost:,.2f} - slippage {row.slippage:,.2f} - fees {row.fee:,.2f} = {by_legs:,.2f} INR"
    )
    print(f"All {len(orders)} fills reconcile to net account change {summary.net_inr:,.2f} INR")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("results", type=Path)
    trace(cli.parse_args().results)
