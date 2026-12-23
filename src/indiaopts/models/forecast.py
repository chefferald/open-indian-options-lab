"""Chronological forecasts with overlapping labels, explicit embargo and simple controls."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ..gate import guard
from ..rules import D
from ..shared import DEV, EXP, PROCESSED, SPLITS, START, VALID, csv, parquet, rng_id
from ..validation import check_spot


def load_reference(split):
    guard(split)
    first, last = SPLITS[split]
    tab = pd.read_parquet(PROCESSED / "spot.parquet", filters=[("date", "<=", last)])
    return check_spot(tab, START, last)


def indicators(z, sym="NIFTY"):
    p = np.log(z[sym])
    r = p.diff()
    r2 = r.pow(2)
    t = pd.DataFrame(index=z.index)
    for n in (1, 5, 21, 63, 126):
        t[f"log{n}"] = p.diff(n)
        t[f"var{n}"] = r2.rolling(n).mean() * 252
    t["ewma"] = r2.ewm(alpha=1 - D["rolls"]["ewma"], adjust=False, min_periods=63).mean() * 252
    t["negvar"] = r.clip(upper=0).pow(2).rolling(21).mean() * 252
    t["drawdown"] = np.exp(p - p.rolling(126).max()) - 1
    t["bank"] = np.log(z.BANKNIFTY).diff(21) - np.log(z.NIFTY).diff(21)
    t["VIX"] = z.INDIA_VIX.div(100.0).pow(2).where(z.INDIA_VIX.between(1.0, 200.0))
    # A full extra trading session lag for sources with different settlement clocks.
    for col in ["USDINR", "GOLDBEES"]:
        t[col] = np.log(z[col].ffill(limit=3)).diff(21).shift(1)
    ds = (z.index.to_series().shift(1) - z.index.to_series().shift(22)).dt.days
    t["r_proxy"] = np.log(z.cash).diff(21).shift(1).mul(365.25).div(ds).clip(-0.02, 0.20)
    t["ret"] = r
    return t


def targets(ret, h):
    # At t, label covers t+1 through t+h. Calendar endpoints are recorded.
    return pd.DataFrame(
        {
            "rv": ret.pow(2).rolling(h).mean().shift(-h) * 252,
            "sumret": ret.rolling(h).sum().shift(-h),
            "maturity": ret.index.to_series().shift(-h),
        },
        index=ret.index,
    )


def design(f):
    x = f[
        [
            "log1",
            "log5",
            "log21",
            "log63",
            "log126",
            "negvar",
            "drawdown",
            "bank",
            "USDINR",
            "GOLDBEES",
        ]
    ].copy()
    for name in ["var1", "var5", "var21", "var63", "ewma", "VIX"]:
        x[name] = np.log(f[name].clip(0.00001, 5))
    x["down"] = f.log1.clip(upper=0).abs()
    return x.replace([np.inf, -np.inf], np.nan)


def forecast(z, first, last, h, tree_count=48):
    f = indicators(z)
    x = design(f)
    y = targets(f.ret, h)
    out = f[["var21", "ewma", "VIX"]].copy()
    for name in ["har", "ridge", "trees", "freq", "logit", "forest_p", "n_train"]:
        out[name] = np.nan
    out["last_label"] = pd.NaT
    out["start_fit"] = pd.NaT
    eligible = (x.notna().all(axis=1) & y.rv.notna() & y.sumret.notna()).values
    for boundary in [START - pd.Timedelta(days=1), DEV, VALID]:
        eligible &= ~((x.index <= boundary) & (y.maturity > boundary).to_numpy())
    xok = x.notna().all(axis=1).values
    dates = f.index
    # Quarterly refits. The first label of the present quarter is never used.
    qs = dates.to_period("Q")
    har_feats = ["var1", "var5", "var21"]
    for quarter in qs[(dates >= first) & (dates <= last)].unique():
        j = int(np.flatnonzero(qs == quarter)[0])
        cutoff = j - h - 1  # max origin is j-h-2, at least one full session embargo
        if cutoff < 252:
            continue
        train = np.flatnonzero(eligible[:cutoff])
        use = np.flatnonzero((qs == quarter) & xok & (dates >= first) & (dates <= last))
        if len(use) == 0 or len(train) < 252:
            continue
        stamp = dates[train[-1] + h]
        if not (stamp < dates[j - 1] and stamp == y.iloc[train[-1]].maturity):
            raise ValueError("Training label violated forecast embargo")
        xs = x.iloc[train]
        xu = x.iloc[use]
        a = y.rv.iloc[train].to_numpy()
        b = (y.sumret.iloc[train].to_numpy() > 0).astype(float)
        if b.min() == b.max():
            continue
        preds = {}
        # Log HAR with training-only smearing correction, compare level and nonlinear fits.
        model = make_pipeline(StandardScaler(), Ridge(alpha=1.0)).fit(
            xs[har_feats], np.log(np.maximum(a, 1e-6))
        )
        adjust = np.mean(a / np.exp(model.predict(xs[har_feats])))
        preds["har"] = np.clip(adjust * np.exp(model.predict(xu[har_feats])), 1e-5, 4.0)
        preds["ridge"] = np.clip(
            make_pipeline(StandardScaler(), Ridge(alpha=50.0)).fit(xs, a).predict(xu), 1e-5, 4.0
        )
        tree = ExtraTreesRegressor(
            n_estimators=tree_count,
            min_samples_leaf=35,
            max_depth=6,
            max_features=0.7,
            random_state=rng_id("forecast", h, str(quarter)) % 2**31,
            n_jobs=1,
        )
        pair = tree.fit(xs, np.c_[a, b]).predict(xu)
        preds["trees"] = np.clip(pair[:, 0], 1e-5, 4.0)
        preds["forest_p"] = np.clip(pair[:, 1], 0.01, 0.99)
        preds["logit"] = (
            make_pipeline(StandardScaler(), LogisticRegression(C=0.05, max_iter=300))
            .fit(xs, b)
            .predict_proba(xu)[:, 1]
        )
        preds["freq"] = b.mean()
        preds["n_train"] = len(train)
        preds["last_label"] = stamp
        preds["start_fit"] = dates[j]
        for col, val in preds.items():
            out.loc[dates[use], col] = val
    out = out.loc[first:last].join(y)
    return out


def score(x, h, split):
    rows = []
    calibration = []
    for family, models in [
        ("variance", ["var21", "ewma", "VIX", "har", "ridge", "trees"]),
        ("direction", ["freq", "logit", "forest_p"]),
    ]:
        c = x.dropna(subset=models + ["rv", "sumret"])
        if len(c) == 0:
            continue
        losses = {}
        for m in models:
            y = c.rv.to_numpy() if family == "variance" else (c.sumret.to_numpy() > 0).astype(float)
            p = c[m].to_numpy()
            if family == "variance":
                # Excess relative to the oracle. Floor only in the logarithm if y is zero.
                rr = np.maximum(y, 1e-12) / np.maximum(p, 1e-12)
                losses[m] = rr - np.log(rr) - 1
            else:
                losses[m] = (p - y) ** 2
            # Equal count bins for diagnosis only, never trading.
            for ib, idx in enumerate(np.array_split(np.argsort(p, kind="stable"), 5)):
                if len(idx):
                    calibration.append(
                        dict(
                            split=split,
                            horizon=h,
                            model=m,
                            bin=ib + 1,
                            n=len(idx),
                            prediction=p[idx].mean(),
                            observed=y[idx].mean(),
                        )
                    )
        ref = "ewma" if family == "variance" else "freq"
        for m in models:
            delta = losses[m] - losses[ref]
            centered = delta - delta.mean()
            n = len(c)
            icov = centered @ centered / n
            lag = min(2 * h, n // 4)
            for k in range(1, lag + 1):
                icov += 2 * (1 - k / (lag + 1)) * centered[:-k] @ centered[k:] / n
            rows.append(
                dict(
                    split=split,
                    horizon=h,
                    task=family,
                    model=m,
                    n=n,
                    first=c.index.min(),
                    last=c.index.max(),
                    mean_loss=losses[m].mean(),
                    loss_delta=delta.mean(),
                    hac_se=np.sqrt(max(0.0, icov) / n),
                    mean_prediction=c[m].mean(),
                    mean_actual=c.rv.mean() if family == "variance" else (c.sumret > 0).mean(),
                    n_nonoverlap=len(c.iloc[::h]),
                    direct_hit=((c[m] > 0.5) == (c.sumret > 0)).mean()
                    if family == "direction"
                    else np.nan,
                )
            )
    return rows, calibration


def run(split):
    guard(split)
    z = load_reference(split)
    folder = EXP / split
    rows = []
    cal = []
    for h in (5, 21):
        path = folder / f"forecast_{h}.parquet"
        df = forecast(z, *SPLITS[split], h)
        parquet(df.reset_index(), path)
        r, c = score(df, h, split)
        rows += r
        cal += c
    csv(pd.DataFrame(rows), folder / "forecast_scores.csv")
    csv(pd.DataFrame(cal), folder / "calibration.csv")
    return z
