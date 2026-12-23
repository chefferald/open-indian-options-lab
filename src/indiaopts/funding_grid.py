"""Cross the original funded-account assumptions against unchanged monthly intentions."""

from itertools import product

import pandas as pd

from .execution import Tape
from .funded import RULES, SINGLE_RULES, Funding, run_plans
from .market import Chain, signals
from .models.forecast import load_reference
from .shared import CONF, ROOT, SPLITS, csv, save_json, sha256


def cases(split):
    sizes = CONF["initial_account_inr"]
    halves = sorted(set(sizes + [s // 2 for s in sizes]))
    for fresh, portion, pledged, halt, clock, rule in product(
        [False, True] if split == "test" else [False],
        [0.2, 0.1, 0.4],
        [True, False],
        [False, True],
        ["indexed", "scheduled", "delayed"],
        RULES,
    ):
        for cap in halves if rule in ("bull_call", "bear_put") else sizes:
            yield rule, Funding(cap, portion, pledged, fresh, halt, clock)


def replay(split, directory):
    z = load_reference(split)
    days = z.loc[slice(*SPLITS[split])].index
    tape = Tape(Chain(split, "NIFTY"), z, days)
    monthly = list(signals(tape.chain, z, split))
    plans = {r: [tape.match(d, s, r, "base") for d, s in monthly] for r in SINGLE_RULES}
    dates = z.index[z.index.get_loc(days[0]) - 1 :]
    for label in ["regular"] if split == "development" else ["regular", "direct"]:
        f = pd.read_csv(directory / f"{split}_{label}.csv", parse_dates=["date"])
        if list(f.columns) != ["date", "nav", "divisor", "settlement"] or not dates.equals(
            pd.DatetimeIndex(f.date)
        ):
            raise ValueError(f"Need one prior mark and every session for {split} {label}")
        f["spot"] = z.NIFTY.loc[dates].to_numpy()
        f["warmup"] = (dates < days[0]).astype(int)
        for rule, config in cases(split):
            result = run_plans(f, plans, rule, config)
            yield {"split": split, "plan": label, **result.summary}


def run(directory):
    paths = [
        directory / f"{s}_{p}.csv"
        for s in SPLITS
        for p in ("regular", "direct")
        if s != "development" or p == "regular"
    ]
    before = {p.name: sha256(p) for p in paths}
    out = ROOT / "funding"
    out.mkdir(mode=0o700, exist_ok=False)
    rows = []
    for s in SPLITS:
        rows.extend(replay(s, directory))
        print("Funded accounts through", s, len(rows), flush=True)
    if before != {p.name: sha256(p) for p in paths}:
        raise ValueError("Funding inputs changed during replay")
    csv(pd.DataFrame(rows), out / "accounts.csv", float_format="%.16g")
    save_json(out / "checksums.json", {"inputs": before, "accounts": sha256(out / "accounts.csv")})
