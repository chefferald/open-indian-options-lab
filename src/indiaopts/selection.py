"""Exploratory, pre-test data only. PBO is a stability check, not a p-value."""

from itertools import combinations

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar
from scipy.stats import rankdata

from indiaopts.rules import D
from indiaopts.shared import BACK, ROOT, csv, rng
from indiaopts.stats import circular

VAL = ROOT / "diagnostics"


def paths(split):
    if split not in ("development", "validation"):
        raise ValueError("Use pre-test months only")
    x = pd.read_csv(BACK / split / "primary_monthly.csv", index_col=0)[D["primary"]]
    b = pd.read_csv(BACK / split / "benchmark_monthly.csv", index_col=0)
    return x, b.loc[x.index]


def sr(x):
    return np.mean(x, 0) / np.std(x, 0, ddof=1)


def run():
    xd, bd = paths("development")
    xv, bv = paths("validation")
    x = pd.concat([xd, xv])
    b = pd.concat([bd, bv])
    z = np.log1p(x).sub(np.log1p(b.cash), axis=0)
    block_count = 8
    blocks = np.array_split(np.arange(len(x)), block_count)
    results = []
    for subset in combinations(range(block_count), block_count // 2):
        train = np.concatenate([blocks[i] for i in subset])
        test = np.setdiff1d(np.arange(len(x)), train)
        a = sr(z.values[train])
        y = sr(z.values[test])
        chosen = int(a.argmax())
        w = rankdata(y)[chosen] / (1 + len(y))
        results.append(
            dict(
                blocks="-".join(map(str, subset)),
                selected=x.columns[chosen],
                is_month_sr=a[chosen],
                oos_month_sr=y[chosen],
                rank_logit=np.log(w / (1 - w)),
                oos_below_median=int(w < 0.5),
                under_cash=int(y[chosen] < 0),
            )
        )
    tab = pd.DataFrame(results)
    csv(tab, VAL / "rank_stability.csv")
    # Kelly on development, no leverage, block uncertainty, validation only evaluated later.
    rows = []
    g = rng("KellyA1")
    idx = circular(len(xd), 3, 4999, g)
    for n in D["primary"]:
        r = (xd[n] - bd.cash).values / (1 + bd.cash.values)
        # Concave sample objective. Ties choose cash.
        optimum = minimize_scalar(
            lambda f: -np.log1p(f * r).mean(), bounds=(0, 1), method="bounded"
        ).x
        if r.mean() <= 0:
            optimum = 0.0
        elif (r / (1 + r)).mean() >= 0:
            optimum = 1.0
        a = np.zeros(len(idx))
        c = a + 1
        sample = r[idx]
        for _ in range(20):
            m = (a + c) / 2
            up = np.mean(sample / (1 + sample * m[:, None]), axis=1) > 0
            a = np.where(up, m, a)
            c = np.where(up, c, m)
        out = (xv[n] - bv.cash) / (1 + bv.cash)
        rows.append(
            dict(
                rule=n,
                f_dev=optimum,
                bootstrap_q05=np.quantile(a, 0.05),
                bootstrap_q95=np.quantile(a, 0.95),
                fraction_positive=(a > 1e-5).mean(),
                validation_fitted_log_excess=np.log1p(optimum * out).mean(),
                validation_half_log_excess=np.log1p(0.5 * optimum * out).mean(),
                pbo=tab.oos_below_median.mean(),
            )
        )
    csv(pd.DataFrame(rows), VAL / "kelly_training.csv")
    print(
        "CSCV",
        len(tab),
        tab.oos_below_median.mean(),
        "below median,",
        tab.under_cash.mean(),
        "below cash.",
    )
    print("Positive development fractions", sum(q["f_dev"] > 0 for q in rows))
