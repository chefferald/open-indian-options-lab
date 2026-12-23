"""Paired calendar inference and cash-account performance. No i.i.d. trade counts."""

import math

import numpy as np
import pandas as pd
from scipy.special import ndtr, ndtri

from .rules import D
from .shared import rng


def ratio(a, b):
    return a / b if np.isfinite(b) and abs(b) > 1e-13 else np.nan


def tailmean(x, p=0.05):
    """Positive loss, exact fractional mass in the empirical lower tail."""
    v = np.sort(np.array(x))
    n = len(v) * p
    k = int(n)
    return -(v[:k].sum() + (n - k) * v[min(k, len(v) - 1)]) / n


def underwater(levels):
    levels = np.asarray(levels, dtype=float)
    highs = np.maximum.accumulate(levels)
    draw = levels / highs - 1
    j = int(draw.argmin())
    i = int(np.where(levels[: j + 1] == highs[j])[0][-1])
    recovered = np.where(levels[j:] >= highs[j])[0]
    end = j + int(recovered[0]) if len(recovered) else len(levels) - 1
    rec = draw >= -1.0e-12
    idx = np.flatnonzero(rec)
    longest = int(max(np.diff(np.r_[idx, len(levels)])) - 1)
    return dict(
        max_dd=-draw[j],
        peak_i=i,
        trough_i=j,
        recovery_i=end,
        days_under=longest,
        drawdown_length=end - i,
        unrecovered=int(len(recovered) == 0),
        loss_peak=highs[j] - levels[j],
        final_dd=-draw[-1],
    )


def streaks(b):
    b = np.asarray(b, bool)
    return np.diff(np.flatnonzero(~np.r_[False, b, False])) - 1


def moments(x):
    x = np.asarray(x, float)
    sd = x.std(ddof=1)
    if sd < 1e-12:
        return np.nan, np.nan
    a = (x - x.mean()) / x.std()
    return np.mean(a**3), np.mean(a**4) - 3


def describe(rep, ret, bench):
    r = ret.to_numpy()
    cash = bench.cash.to_numpy()
    stock = bench.passive.to_numpy()
    ex = r - cash
    active = r - stock
    n = len(r)
    an = n >= 24
    d = rep.daily
    nav = d.equity.to_numpy()
    uw = underwater(np.r_[rep.start, nav])
    filled = [e for e in rep.events if e.get("filled", 0) > 0]
    v = np.array([e["pnl"] for e in filled])
    reserve = d.reserve.to_numpy()
    t = rep.start
    lev = np.r_[t, nav]
    prior = lev[:-1]

    def amount(field):
        return sum(q.get(field, 0) for q in filled)

    valid = (lev > 0).all()
    rate = np.log1p(r) if valid else np.full(n, np.nan)
    g = np.expm1(rate.mean() * 12) if an else np.nan
    ec = rate - np.log1p(cash)
    sr = ratio(ex.mean(), ex.std(ddof=1))
    skew, kurt = moments(ex)
    denom = 1 - skew * sr + (kurt + 2) * sr**2 / 4
    zfac = np.sqrt((n - 1) / denom) if denom > 0 else np.nan
    adj = sr * (1 + skew * sr / 6 - kurt * sr**2 / 24)
    downside = np.sqrt(np.mean(np.minimum(ex, 0) ** 2))
    roll = np.expm1(np.convolve(rate, np.ones(12), "valid")) if n >= 12 else np.array([np.nan])
    dd0 = uw["peak_i"]
    dd1 = uw["trough_i"]
    dd2 = uw["recovery_i"]

    def when(i):
        return d.index[i - 1].strftime("%Y-%m-%d") if i > 0 else "inception"

    vol = r.std(ddof=1)
    # Ex post, diagnostic, capped at full equity exposure.
    w = min(1.0, max(0.0, ratio(ex.std(ddof=1), (stock - cash).std(ddof=1))))
    rm = cash + (stock - cash) * w
    return dict(
        months=n,
        start_inr=t,
        final_inr=nav[-1],
        net_inr=nav[-1] - t,
        total=nav[-1] / t - 1,
        cagr=g,
        monthly_return=r.mean(),
        geo_month=np.expm1(rate.mean()),
        log_growth=rate.mean(),
        log_excess=ec.mean(),
        vol=vol * np.sqrt(12) if an else np.nan,
        sharpe=sr * np.sqrt(12) if an else np.nan,
        s_month=sr,
        sr_scale=zfac,
        psr=ndtr(sr * zfac),
        adj_sharpe=adj * np.sqrt(12) if an else np.nan,
        sortino=ratio(ex.mean(), downside) * np.sqrt(12) if an else np.nan,
        calmar=ratio(g, uw["max_dd"]),
        omega=ratio(ex.clip(min=0).sum(), -ex.clip(max=0).sum()),
        info=ratio(active.mean(), active.std(ddof=1)) * np.sqrt(12) if an else np.nan,
        downside_month=downside,
        skew=skew,
        excess_kurt=kurt,
        **uw,
        dd_peak=when(dd0),
        dd_trough=when(dd1),
        dd_recovery=when(dd2) if not uw["unrecovered"] else "open",
        var95=-np.quantile(r, 0.05),
        es95=tailmean(r),
        es99=tailmean(r, 0.01),
        worst_month=r.min(),
        best_month=r.max(),
        pos_month=(r > 0).mean(),
        worst12=roll.min(),
        best12=roll.max(),
        median12=np.median(roll),
        trades=len(v),
        active_cohorts=len({str(e["signal"])[:7] for e in filled}),
        attempts=len(rep.events),
        orders=sum(e.get("intent", 0) > 0 for e in rep.events),
        partly_filled=sum(e.get("status") == "partial" for e in rep.events),
        wins=(v > 0).sum(),
        win_rate=(v > 0).mean() if len(v) else np.nan,
        profit_factor=ratio(v[v > 0].sum(), -v[v < 0].sum()),
        ev_inr=v.mean() if len(v) else np.nan,
        worst_trade=v.min() if len(v) else np.nan,
        loss_run=streaks(v < 0).max(),
        month_loss_run=streaks(r < 0).max(),
        option_pnl=v.sum(),
        gross_inr=amount("pre_cost"),
        fee_inr=amount("fee"),
        stt_inr=amount("stt"),
        slip_inr=amount("slippage"),
        carry_inr=nav[-1] - t - v.sum(),
        dne_bound=amount("dne_bound"),
        employed_return=ratio(v.sum(), amount("peak_reserve")),
        mean_reserve=np.mean(reserve / prior),
        max_reserve=max(reserve / prior),
        max_notional=max(d.notional.to_numpy() / prior),
        time_in=d.exposed.mean(),
        avg_units=ratio(amount("contract_units"), len(v)),
        mark_faults=int((d.stale > 0).sum()),
        shortfalls=sum(e.get("shortfall", 0) > 0 for e in filled),
        stress_shortfalls=sum(e.get("stress_shortfall", 0) > 0 for e in filled),
        max_shortfall=max((e["stress_shortfall"] for e in filled), default=0),
        ruin=int(not valid),
        beta=ratio(np.cov(ex, stock - cash)[0, 1], (stock - cash).var(ddof=1)),
        volmatch_stock=w,
        volmatch_log_gap=(rate - np.log1p(rm)).mean(),
        cash_end=t * np.prod(1 + cash),
        passive_end=t * np.prod(1 + stock),
        trim_best=(ec.sum() - ec.max()) / (n - 1),
        breakeven_extra_point=ratio(v.sum() + t - t * np.prod(1 + cash), amount("contract_units")),
    )


def holm(p):
    p = np.asarray(p).astype(float)
    p = np.where(np.isfinite(p), p, 1.0)
    order = np.argsort(p, kind="stable")
    out = np.empty(len(p))
    out[order] = np.minimum(1, np.maximum.accumulate(p[order] * np.arange(len(p), 0, -1)))
    return out


def circular(n, block, reps, g):
    k = (n + block - 1) // block
    a = g.integers(0, n, size=(reps, k, 1), dtype=np.int32)
    return ((a + np.arange(block, dtype=np.int32)) % n).reshape(reps, -1)[:, :n]


def hac(x, lag=2):
    x = np.asarray(x)
    dev = x - x.mean()
    n = len(x)
    v = dev @ dev / n
    lr = v + sum(2 * (1 - j / (lag + 1)) * (dev[j:] @ dev[:-j]) / n for j in range(1, lag + 1))
    return math.sqrt(max(lr, 0) / n), min(n, n * v / lr) if lr > 1e-18 else 0.0


def inference(month, bench, summ, split):
    """Shape: monthly returns DataFrame with twelve strategy columns."""
    panel = month[D["primary"]]
    x = np.log1p(panel).sub(np.log1p(bench.cash), axis=0)
    n, m = x.shape
    reps = D["bootstrap_n"]
    records = []
    a = summ.set_index("strategy").loc[x.columns]
    dispersion = max(a.s_month.std(ddof=1), 1 / math.sqrt(n - 1))
    cutoff = dispersion * (
        (1 - 0.5772156649) * ndtri(1 - 1 / m) + 0.5772156649 * ndtri(1 - 1 / (math.e * m))
    )
    for k in [D["block_months"]] + D["block_checks"]:
        ix = circular(n, k, reps, rng("inference", split, k))
        # Identical sampled months across strategies, no pseudo-replication.
        weights = np.zeros((reps, n), dtype=np.int16)
        np.add.at(weights, (np.arange(reps)[:, None], ix), 1)
        mu = x.mean().values
        dif = (weights.astype(float) @ x.to_numpy()) / n - mu
        p = (1 + (dif >= mu - 1e-15).sum(axis=0)) / (reps + 1)
        ok = (a.active_cohorts >= 12) & (a.ruin == 0) & (x.std() > 1e-10) & (n >= 24)
        ok = (
            ok.reindex(x.columns)
            & np.isfinite(x).all()
            & (np.isfinite(dif).all(axis=0))
            & (dif.std(axis=0) > 1e-12)
        )
        p = np.where(ok.loc[x.columns], p, 1.0)
        adj = holm(p)
        for j, name in enumerate(x.columns):
            lo, hi = np.quantile(dif[:, j], [0.025, 0.975])
            se, ne = hac(x[name].values)
            records.append(
                dict(
                    split=split,
                    block=k,
                    strategy=name,
                    n=n,
                    eligible=bool(ok[name]),
                    log_excess=mu[j],
                    ci_low=mu[j] - hi,
                    ci_high=mu[j] - lo,
                    p=float(p[j]),
                    p_holm=float(adj[j]),
                    se_hac=se,
                    n_eff=ne,
                    mde_month=(ndtri(1 - 0.05 / m) + ndtri(0.80)) * se,
                    dsr=ndtr((a.at[name, "s_month"] - cutoff) * a.at[name, "sr_scale"]),
                    dsr_threshold_month=cutoff,
                    block_se=dif[:, j].std(ddof=1),
                )
            )
    return pd.DataFrame(records)
