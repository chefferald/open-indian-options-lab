"""A reader should be able to reproduce and challenge the experiment offline."""

import json
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from indiaopts.gate import execute
from indiaopts.intraday import load_bars
from indiaopts.models.forecast import forecast
from indiaopts.rules import D
from indiaopts.run import experiments
from indiaopts.schedules import read_tables, teaching_tables
from indiaopts.synthetic import levels, surface
from indiaopts.validation import check_chain, check_spot


def invoke(*args, ok=True):
    result = subprocess.run(
        [sys.executable, "-m", "indiaopts", *map(str, args)], text=True, capture_output=True
    )
    assert (result.returncode == 0) == ok, result.stdout + result.stderr
    return result.stdout + result.stderr


def test_full_roster_is_fixed():
    assert {s: len(list(experiments(s, "monthly"))) for s in ("NIFTY", "BANKNIFTY")} == {
        "NIFTY": 446,
        "BANKNIFTY": 144,
    }
    assert len(set(experiments("NIFTY", "weekly"))) == 112
    assert len(D["primary"]) == len(set(D["primary"])) == 12


def test_no_test_read_or_implicit_release(tmp_path, monkeypatch):
    monkeypatch.delenv("INDIAOPTS_BATCH", raising=False)
    with pytest.raises(PermissionError):
        load_bars(tmp_path, "test")
    with pytest.raises(ValueError, match="Unknown action"):
        execute("typo")


def test_future_perturbation_cannot_change_prior_forecasts():
    z = levels().iloc[:850].set_index("date")
    pivot = z.index[690]
    after = z.copy()
    after.loc[after.index > pivot, "NIFTY"] *= 1.25

    def fit(frame):
        return forecast(frame, z.index[530], z.index[-1], 21, tree_count=3)

    x, y = fit(z), fit(after)
    cols = ["logit", "har", "trees", "ridge", "freq", "last_label"]
    assert x.loc[:pivot, "har"].notna().any()
    pd.testing.assert_frame_equal(x.loc[:pivot, cols], y.loc[:pivot, cols], check_exact=True)
    assert x.loc[pivot, "rv"] != y.loc[pivot, "rv"]


@pytest.mark.parametrize("error", ["duplicate", "flag", "lot", "tick", "volume", "past"])
def test_bad_chain_fails_closed(error):
    z = levels().iloc[:4]
    d = surface(z, "NIFTY").reset_index(drop=True)
    a, b = z.date.min(), z.date.max()
    check_chain(d, a, b)
    if error == "duplicate":
        d = pd.concat([d, d.iloc[:1]])
    if error == "flag":
        d.loc[0, "traded"] = False
    if error == "lot":
        d.loc[0, "file_lot"] = 1.5
    if error == "tick":
        d.loc[0, "high"] += 0.01
    if error == "volume":
        d.loc[0, "volume"] = -2
    if error == "past":
        d.loc[0, "expiry"] = a - pd.Timedelta(days=1)
    with pytest.raises(ValueError):
        check_chain(d, a, b)


def test_stale_fund_control_is_rejected():
    z = levels().iloc[:60].copy()
    start, end = z.date.iloc[1], z.date.iloc[-1]
    check_spot(z, start, end)
    z.loc[12, "cash_age"] = 8
    with pytest.raises(ValueError, match="Stale"):
        check_spot(z, start, end)


def test_schedule_rejects_invalid_fee_units(tmp_path):
    tables = teaching_tables()
    tables["fees"].loc[0, "stt_sale"] = 5
    for key, frame in tables.items():
        frame.to_csv(tmp_path / f"{key}.csv", index=False)
    with pytest.raises(ValueError, match="fractional rate"):
        read_tables(tmp_path)


def test_rehearse_hold_release_and_tamper_detection(tmp_path):
    inputs = tmp_path / "inputs"
    out = tmp_path / "run"
    invoke("generate", "--out", inputs)
    args = ["--data", inputs, "--out", out]
    invoke("run", *args, "--hold-test")
    assert not (out / "test-opened.json").exists()
    lock = out / "lock.json"
    original = lock.read_bytes()
    lock.write_text(json.dumps(dict(json.loads(original), full=True)))
    assert "pre-test manifest changed" in invoke("release", *args, ok=False)
    lock.write_bytes(original)
    fees = inputs / "fees.csv"
    orig = fees.read_bytes()
    fees.write_bytes(orig + b"\n")
    assert "inputs have changed" in invoke("release", *args, ok=False)
    fees.write_bytes(orig)
    assert not (out / "test-opened.json").exists()
    invoke("release", *args)
    assert "SYNTHETIC" in (out / "report.html").read_text(encoding="utf-8")
    invoke("verify", *args)
    invoke("release", *args, ok=False)
    invoke("run", *args, ok=False)
    for split in ["development", "validation", "test"]:
        folder = out / "backtests" / split
        table = pd.read_csv(folder / "summary.csv")
        assert table.rule.tolist() == D["primary"]
        np.testing.assert_allclose(
            table.gross_inr - table.slip_inr - table.fee_inr, table.net_inr, atol=1e-4
        )
        assert (table.trades > 0).any()
        inference = pd.read_csv(folder / "inference.csv")
        assert len(inference) == 48
        assert (inference.p_holm >= inference.p).all()
        assert (inference.loc[~inference.eligible, "p_holm"] == 1).all()
        assert pd.read_parquet(folder / "events.parquet").shape[0] == 312
    invoke("minutes", *args, "--bars", inputs / "minutes")
    clocks = pd.read_csv(out / "minutes" / "test" / "minute_pairs.csv")
    assert set(clocks.clock) == {"15:15", "15:20"}
    assert (clocks.minute_fill > 0).any()
    (out / "backtests" / "test" / "summary.csv").write_text("corrupt")
    assert "Output changed" in invoke("verify", *args, ok=False)
