"""
Train + evaluate the learned load forecaster (run inside the app image so the scikit-learn version
matches the one that serves it):

    docker compose run --rm -v "$PWD/app:/app/app" dashboard python -m app.forecaster.train

Model: gradient-boosted trees with the quantile (pinball) loss — one small regressor per
(horizon, quantile): +5/+10/+20 s x p10/p50/p90, i.e. a median forecast with an 80% band.
Target: the CHANGE in arrival rate over the horizon (so one model serves any load level).

Evaluation is against the framework's linear forecast (OLS over 30 s, projected from now) on
  * held-out random traces (generated with a different seed than training), and
  * the demo's own scenarios (fixed parameters, never seen as such in training).
Writes model.pkl (the bundle the live tool loads) and eval.json (numbers for the paper/README).
"""
from __future__ import annotations

import json
import pickle
import random
import time
from pathlib import Path

import numpy as np
import sklearn
from sklearn.ensemble import HistGradientBoostingRegressor

from app.forecaster.features import FEATURE_NAMES, HORIZONS, QUANTILES, features, linear_forecast
from app.forecaster.traces import demo_traces, random_trace

HERE = Path(__file__).parent
N_TRAIN, N_TEST = 3000, 600


def rows(trace: np.ndarray, stride: int = 1):
    """(X, Y, hists) for every time step with a full horizon ahead. Y[:, j] = lam(t+h_j) - lam(t)."""
    X, Y, H = [], [], []
    hmax = max(HORIZONS)
    for t in range(2, len(trace) - hmax, stride):
        hist = trace[max(0, t - 59):t + 1]
        X.append(features(hist))
        Y.append([trace[t + h] - trace[t] for h in HORIZONS])
        H.append(hist)
    return X, Y, H


def build(traces):
    X, Y, H = [], [], []
    for tr in traces:
        x, y, h = rows(tr)
        X += x; Y += y; H += h
    return np.array(X), np.array(Y), H


def predict(models, X: np.ndarray, lam_now: np.ndarray) -> dict:
    """{h: (p10, p50, p90) arrays of absolute arrival rate}, quantiles sorted, clamped >= 0."""
    out = {}
    for h in HORIZONS:
        q = np.stack([models[(h, qq)].predict(X) for qq in QUANTILES], axis=1)
        q = np.sort(q, axis=1) + lam_now[:, None]
        out[h] = np.clip(q, 0.0, None)
    return out


def evaluate(models, X, Y, H) -> dict:
    lam_now = X[:, 0]
    pred = predict(models, X, lam_now)
    res = {}
    for j, h in enumerate(HORIZONS):
        truth = lam_now + Y[:, j]
        lin = np.array([linear_forecast(hh, h) for hh in H])
        p10, p50, p90 = pred[h][:, 0], pred[h][:, 1], pred[h][:, 2]
        moving = (np.abs(Y[:, j]) > 5) | (X[:, FEATURE_NAMES.index("since_change")] < 30)
        res[f"+{h}s"] = {
            "mae_learned":        round(float(np.abs(p50 - truth).mean()), 2),
            "mae_linear":         round(float(np.abs(lin - truth).mean()), 2),
            "mae_learned_moving": round(float(np.abs(p50 - truth)[moving].mean()), 2),
            "mae_linear_moving":  round(float(np.abs(lin - truth)[moving].mean()), 2),
            "coverage_p10_p90":   round(float(((truth >= p10) & (truth <= p90)).mean()), 3),
            "band_width":         round(float((p90 - p10).mean()), 1),
            "n": int(len(truth)), "n_moving": int(moving.sum()),
        }
    return res


def main() -> None:
    t0 = time.time()
    rng_tr, rng_te = random.Random(0), random.Random(1)
    train = [random_trace(rng_tr) for _ in range(N_TRAIN)]
    test = [random_trace(rng_te) for _ in range(N_TEST)]
    Xtr, Ytr, _ = build(train)
    Xte, Yte, Hte = build(test)
    print(f"rows: train {len(Xtr)}, test {len(Xte)}  ({time.time() - t0:.0f}s)")

    models = {}
    for j, h in enumerate(HORIZONS):
        for q in QUANTILES:
            m = HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=250,
                                              learning_rate=0.08, max_leaf_nodes=31,
                                              min_samples_leaf=40, random_state=0)
            m.fit(Xtr, Ytr[:, j])
            models[(h, q)] = m
            print(f"  fit +{h}s q{q:.1f}  ({time.time() - t0:.0f}s)")

    report = {"held_out_random": evaluate(models, Xte, Yte, Hte), "demo_scenarios": {}}
    showcase = {}
    for name, tr in demo_traces().items():
        X, Y, H = build([tr])
        report["demo_scenarios"][name] = evaluate(models, np.array(X), np.array(Y), H)
        # per-second series for a figure: truth, linear and learned at +10 s
        p = predict(models, X, X[:, 0])
        showcase[name] = {"t": list(range(2, 2 + len(X))), "lam": tr.tolist(),
                          "linear_10": [round(linear_forecast(hh, 10), 1) for hh in H],
                          "learned_10": [[round(float(v), 1) for v in r] for r in p[10]]}
    report["meta"] = {"model": "HistGradientBoostingRegressor, quantile loss",
                      "horizons_s": list(HORIZONS), "quantiles": list(QUANTILES),
                      "features": list(FEATURE_NAMES), "train_traces": N_TRAIN,
                      "test_traces": N_TEST, "train_rows": int(len(Xtr)),
                      "sklearn": sklearn.__version__, "train_seconds": round(time.time() - t0)}

    with open(HERE / "model.pkl", "wb") as f:
        pickle.dump({"models": models, "meta": report["meta"],
                     "summary": {k: report["held_out_random"][k] for k in report["held_out_random"]}}, f)
    (HERE / "eval.json").write_text(json.dumps(report, indent=1))
    (HERE / "showcase.json").write_text(json.dumps(showcase))
    print(json.dumps({k: report[k] for k in ("held_out_random",)}, indent=1))
    for name, r in report["demo_scenarios"].items():
        print(name, {h: (v["mae_learned"], v["mae_linear"], v["coverage_p10_p90"]) for h, v in r.items()})


if __name__ == "__main__":
    main()
