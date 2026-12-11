"""
Features for the learned load forecaster — shared by training (train.py) and the live tool.

Input is the arrival-rate history at the telemetry cadence (1 s), newest last. Everything is
computable online from telemetry the judge already sees: no scenario labels, no future, no
episode clock (so the model cannot memorise "the surge starts at t=20").
"""
from __future__ import annotations

import numpy as np

WINDOW = 60                       # seconds of history the features look at
HORIZONS = (5, 10, 20)            # seconds ahead we forecast
QUANTILES = (0.1, 0.5, 0.9)       # p10 / median / p90 -> an 80% band
_LAGS = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 45, 59)
_EPS = 1e-6

FEATURE_NAMES = (
    ["lam", "rest", "above_rest", "below_peak"]
    + [f"d{k}" for k in _LAGS]
    + ["since_change", "last_jump", "ups_20", "downs_20", "up_interval", "up_mean_size",
       "onset_age", "slope_30", "ols_pred_20"]
)


def _pad(hist) -> np.ndarray:
    h = np.asarray(hist, dtype=float)[-WINDOW:]
    if h.size == 0:
        h = np.zeros(1)
    if h.size < WINDOW:
        h = np.concatenate([np.full(WINDOW - h.size, h[0]), h])
    return h


def features(hist) -> np.ndarray:
    """One feature vector from the arrival-rate history (len >= 1, newest last)."""
    h = _pad(hist)
    c = h[-1]
    rest = float(h.min())
    peak = float(h.max())
    d = [c - h[-1 - k] for k in _LAGS]

    diffs = np.diff(h)
    changes = np.nonzero(np.abs(diffs) > _EPS)[0]          # index i: h[i] -> h[i+1]
    if changes.size:
        i = changes[-1]
        since_change = float(WINDOW - 1 - (i + 1))
        last_jump = float(diffs[i])
    else:
        since_change, last_jump = float(WINDOW), 0.0

    rec = diffs[-20:]
    ups = np.nonzero(rec > _EPS)[0]
    ups_20, downs_20 = float(ups.size), float((rec < -_EPS).sum())
    up_interval = float(np.diff(ups).mean()) if ups.size >= 2 else 20.0
    up_mean_size = float(rec[ups].mean()) if ups.size else 0.0

    calm = np.nonzero(h <= rest + 5.0)[0]
    onset_age = float(WINDOW - 1 - calm[-1]) if calm.size else float(WINDOW)

    # the same least-squares slope the linear tool uses (last 30 s) — the model may lean on it
    y = h[-31:]
    x = np.arange(y.size, dtype=float)
    xm = x - x.mean()
    slope = float((xm * (y - y.mean())).sum() / (xm ** 2).sum())
    return np.array([c, rest, c - rest, c - peak, *d, since_change, last_jump, ups_20, downs_20,
                     up_interval, up_mean_size, onset_age, slope, max(0.0, c + 20 * slope)],
                    dtype=float)


def linear_forecast(hist, horizon: float) -> float:
    """What the framework's get_forecast says (OLS over the last 30 s, projected from now)."""
    h = np.asarray(hist, dtype=float)[-31:]          # unpadded: exactly the samples the tool sees
    if h.size < 3:
        return float(h[-1]) if h.size else 0.0
    x = np.arange(h.size, dtype=float)
    xm = x - x.mean()
    slope = float((xm * (h - h.mean())).sum() / (xm ** 2).sum())
    return max(0.0, float(h[-1] + slope * horizon))
