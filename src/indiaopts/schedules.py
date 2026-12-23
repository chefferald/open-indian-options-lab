"""Public input schemas. The fallback is a fictitious classroom schedule."""

import pandas as pd

TABLES = {
    "lots": "symbol cycle trade_from trade_to expiry_from expiry_to units",
    "fees": "from_date to_date stt_sale sale_base stt_exercise exercise_base exchange ipft sebi stamp_buy stamp_sell tax_service tax_sebi clearing",
    "expiry_relabels": "symbol first_trade_date old_expiry revised_expiry",
    "legacy_adjustments": "symbol nominal_expiry actual_expiry evidence_by_date",
}
DATES = {
    "lots": "trade_from trade_to expiry_from expiry_to",
    "fees": "from_date to_date",
    "expiry_relabels": "first_trade_date old_expiry revised_expiry",
    "legacy_adjustments": "nominal_expiry actual_expiry evidence_by_date",
}


def teaching_tables():
    """Deliberately constant invented numbers, applicable to the standalone examples."""
    first, last = "1990-01-01", "2100-12-31"
    return {
        "lots": pd.DataFrame(
            [
                [s, c, first, last, first, last, 50]
                for s in ("NIFTY", "BANKNIFTY")
                for c in ("monthly", "weekly")
            ],
            columns=TABLES["lots"].split(),
        ),
        "fees": pd.DataFrame(
            [
                [
                    first,
                    last,
                    0.001,
                    "premium",
                    0.00125,
                    "intrinsic",
                    0.0004,
                    0,
                    0.000001,
                    0.00003,
                    0,
                    0.18,
                    0.18,
                    0.00001,
                ]
            ],
            columns=TABLES["fees"].split(),
        ),
        **{
            key: pd.DataFrame(columns=TABLES[key].split())
            for key in ("expiry_relabels", "legacy_adjustments")
        },
    }


def read_tables(directory):
    tables = (
        teaching_tables()
        if directory is None
        else {key: pd.read_csv(directory / f"{key}.csv", keep_default_na=False) for key in TABLES}
    )
    for name, frame in tables.items():
        if set(frame.columns) != set(TABLES[name].split()) or frame.isna().any().any():
            raise ValueError(f"{name}.csv must contain only the documented columns and no nulls")
        for col in DATES[name].split():
            frame[col] = pd.to_datetime(frame[col], format="%Y-%m-%d", errors="raise")
            if col != "evidence_by_date" and frame[col].isna().any():
                raise ValueError("Missing schedule date")
        if "symbol" in frame and not frame.symbol.isin(["NIFTY", "BANKNIFTY"]).all():
            raise ValueError("Unexpected symbol")
    lots, fees = tables["lots"], tables["fees"]
    if (
        lots.empty
        or not lots.cycle.isin(["monthly", "weekly"]).all()
        or (lots.units <= 0).any()
        or (lots.units % 1 != 0).any()
        or (lots.trade_from > lots.trade_to).any()
        or (lots.expiry_from > lots.expiry_to).any()
    ):
        raise ValueError("Invalid lot schedule")
    if (
        fees.empty
        or (fees.from_date > fees.to_date).any()
        or not fees.sale_base.isin(["premium", "strike_plus_premium"]).all()
        or not fees.exercise_base.isin(["none", "intrinsic", "underlying_close"]).all()
    ):
        raise ValueError("Invalid fee schedule")
    for col in set(fees.columns) - {"from_date", "to_date", "sale_base", "exercise_base"}:
        if not fees[col].between(0, 1).all():
            raise ValueError(f"Invalid fractional rate {col}")
    for name, col in [("expiry_relabels", "old_expiry"), ("legacy_adjustments", "nominal_expiry")]:
        if tables[name].duplicated(["symbol", col]).any():
            raise ValueError("Ambiguous expiry mapping")
    tables["expiry_relabels"] = tables["expiry_relabels"].sort_values(
        "first_trade_date", kind="stable"
    )
    return tables
