"""Pricing under a forward risk-neutral convention. No simulated trade marks."""

from __future__ import annotations

from math import exp, log, pi, sqrt

import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr


def intrinsic(spot, strike, right):
    if right not in ("PE", "CE"):
        raise ValueError("Unknown option")
    return max((spot - strike) * (1 if right == "CE" else -1), 0.0)


def black(f, k, t, sigma, discount=1.0, right="CE"):
    if min(f, k, discount) <= 0 or t < 0 or sigma < 0 or right not in ("CE", "PE"):
        raise ValueError("Invalid Black parameters")
    if t * sigma == 0:
        return discount * intrinsic(f, k, right)
    h = sigma * sqrt(t)
    d1 = log(f / k) / h + h * 0.5
    w = 1 if right == "CE" else -1
    return float(discount * w * (f * ndtr(w * d1) - k * ndtr(w * (d1 - h))))


def iv(price, f, k, t, discount=1.0, right="CE"):
    if not np.isfinite([price, f, k, t, discount]).all() or min(price, f, k, t, discount) <= 0:
        return np.nan
    if not discount * intrinsic(f, k, right) < price < discount * (f if right == "CE" else k):
        return np.nan
    try:
        return brentq(lambda s: black(f, k, t, s, discount, right) - price, 1e-7, 5.0, xtol=1e-10)
    except ValueError:
        return np.nan


def parity_forward(call, put, k, discount):
    if min(call, put, k, discount) <= 0:
        return np.nan
    return k + (call - put) / discount


def bsm(s, k, t, sigma, r=0.06, q=0.015, right="CE"):
    return black(s * exp((r - q) * t), k, t, sigma, exp(-r * t), right)


def greeks(s, k, t, sigma, r=0.06, q=0.015, right="CE"):
    """Delta per point, gamma per point², vega per +1.00, theta per year, plus vanna and vomma."""
    if t <= 0 or sigma <= 0:
        raise ValueError("Positive time/vol required")
    d1 = (log(s / k) + (r - q + sigma * sigma / 2) * t) / (sigma * sqrt(t))
    d2 = d1 - sigma * sqrt(t)
    pdf = exp(-d1 * d1 / 2) / sqrt(2 * pi)
    w = 1 if right == "CE" else -1
    dq = exp(-q * t)
    dr = exp(-r * t)
    delta = w * dq * ndtr(w * d1)
    gamma = dq * pdf / (s * sigma * sqrt(t))
    vega = s * dq * pdf * sqrt(t)
    theta = (
        -s * dq * pdf * sigma / (2 * sqrt(t))
        + w * q * s * dq * ndtr(w * d1)
        - w * r * k * dr * ndtr(w * d2)
    )
    return dict(
        delta=delta,
        gamma=gamma,
        vega=vega,
        theta=theta,
        vanna=-dq * pdf * d2 / sigma,
        vomma=vega * d1 * d2 / sigma,
    )


def crr(s, k, t, sigma, r=0.06, q=0.015, right="CE", steps=600):
    """Cox-Ross-Rubinstein terminal distribution, exact binomial expectation."""
    from scipy.stats import binom

    if t <= 0 or sigma <= 0 or steps < 1:
        raise ValueError("Bad tree")
    dt = t / steps
    u = exp(sigma * sqrt(dt))
    d = 1 / u
    p = (exp((r - q) * dt) - d) / (u - d)
    if not 0 <= p <= 1:
        raise ValueError("Unstable tree")
    n = np.arange(steps + 1)
    terminal = s * np.exp((2 * n - steps) * np.log(u))
    payoff = np.maximum((1 if right == "CE" else -1) * (terminal - k), 0)
    return float(exp(-r * t) * np.dot(binom.pmf(n, steps, p), payoff))


def jump_mixture(s, k, t, sigma, r, q, right, intensity, mu_j, sd_j):
    """Merton's risk-neutral compound-Poisson mixture, compensated drift."""
    from scipy.stats import poisson

    if intensity == 0:
        return bsm(s, k, t, sigma, r, q, right)
    kappa = exp(mu_j + sd_j * sd_j / 2) - 1
    top = max(10, int(poisson.ppf(1 - 1e-13, intensity * t)))
    return sum(
        poisson.pmf(n, intensity * t)
        * black(
            s * exp((r - q - intensity * kappa) * t + n * (mu_j + sd_j**2 / 2)),
            k,
            t,
            sqrt(sigma**2 + n * sd_j**2 / t),
            exp(-r * t),
            right,
        )
        for n in range(top + 1)
    )
