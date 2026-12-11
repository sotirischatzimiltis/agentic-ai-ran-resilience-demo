"""
Live side of the learned forecaster: replaces the judge's get_forecast MCP tool from the app
(framework untouched). DEMO EXTENSION, agentic judge only: the rule-based baseline and the
near-RT reflex import shared.forecast directly and keep the paper's linear fit.

  mode "learned" (default) — arrival rate from the quantile model (median + 80% band at
                             +5/+10/+20 s); retry/fail/queue still from the linear fit.
  mode "linear"            — exactly the framework's tool (the paper's setting).

Each call also emits a "forecast" bus event (path + what the linear fit would have said) so the
dashboard can draw the fan on the load chart.
"""
from __future__ import annotations

import logging
import pickle
from pathlib import Path

import numpy as np

from app.forecaster.features import HORIZONS, WINDOW, features, linear_forecast

log = logging.getLogger("app.forecaster")
MODEL_PATH = Path(__file__).parent / "model.pkl"


class Forecaster:
    def __init__(self):
        self.mode = "learned"
        self.bundle = None
        self.error = None

    def load(self) -> None:
        try:
            with open(MODEL_PATH, "rb") as f:
                self.bundle = pickle.load(f)
        except Exception as e:                       # missing file / sklearn mismatch -> linear
            self.bundle, self.error = None, f"{type(e).__name__}: {e}"
            log.warning("learned forecaster unavailable (%s); get_forecast stays linear", self.error)

    @property
    def available(self) -> bool:
        return self.bundle is not None

    @property
    def active(self) -> bool:
        return self.available and self.mode == "learned"

    def view(self) -> dict:
        meta = (self.bundle or {}).get("meta", {})
        return {"mode": self.mode, "available": self.available, "error": self.error,
                "train_traces": meta.get("train_traces"), "summary": (self.bundle or {}).get("summary")}

    def predict(self, hist) -> dict:
        """{h: (p10, p50, p90)} absolute arrival rate, sorted and clamped >= 0."""
        x = features(hist)[None, :]
        c = float(hist[-1])
        models = self.bundle["models"]
        out = {}
        for h in HORIZONS:
            q = sorted(float(models[(h, qq)].predict(x)[0]) for qq in (0.1, 0.5, 0.9))
            out[h] = tuple(max(0.0, c + v) for v in q)
        return out


forecaster = Forecaster()


def _learned_lam(hist) -> tuple[dict, str, str, str | None]:
    c = float(hist[-1])
    p = forecaster.predict(hist)
    lo20, med10, med20, hi20 = p[20][0], p[10][1], p[20][1], p[20][2]
    change = med20 - c
    trend = "rising" if change > 15 else "falling" if change < -15 else "flat"
    rest = float(np.min(hist))
    # a surge at a plateau: the band spans "it holds" and "it ends" -> the median is meaningless
    # (it lands wherever the training surges' durations put it), so say exactly that
    holding = c > rest + 30 and hi20 >= c - 10 and lo20 <= rest + 0.3 * (c - rest) and abs(p[5][1] - c) < 0.35 * (c - rest) and med20 <= c + 10
    if holding:
        trend = "flat"
    levelling = trend == "rising" and (med20 - med10) < 0.35 * change
    # confidence in the DIRECTION (not band width: a rise of uncertain size is still a rise)
    if trend == "rising":
        conf = "high" if lo20 > 1.1 * c else "medium"
    elif trend == "falling":
        conf = "high" if hi20 < 0.9 * c else "medium"
    else:
        conf = "high" if hi20 - lo20 < 0.5 * max(c, 20.0) else "medium"
    sig = {"current": round(c, 2), "predicted": round(c if holding else med20, 2), "holding": holding,
           "slope_per_s": round(change / 20.0, 3), "trend": trend, "confidence": conf,
           "p10": round(lo20, 1), "p90": round(hi20, 1),
           "path": [{"h": h, "p10": round(p[h][0], 1), "p50": round(p[h][1], 1), "p90": round(p[h][2], 1)}
                    for h in HORIZONS],
           "levelling_off": levelling}
    shape = f"{trend}{', levelling off' if levelling else ''}"
    if holding:
        shape = (f"holding at ~{c:.0f} for now; it may end within 20 s or continue — the model cannot "
                 f"tell when a surge ends, so do not act on an expected drop")
    elif trend == "flat" and abs(p[5][1] - c) < 5 and hi20 > c + 30:
        shape = "flat; nothing in the telemetry points to a rise (the band's upper end is only the chance an unannounced surge starts)"
    if holding:
        line = f"  lam: {c:.0f} now (80% band at +20 s: {lo20:.0f}-{hi20:.0f}; {shape})"
        headline = f"learned: lam {c:.0f}, holding [{lo20:.0f}-{hi20:.0f} at +20 s] — end time unknown"
    else:
        line = (f"  lam: {c:.0f} -> ~{p[5][1]:.0f} / ~{med10:.0f} / ~{med20:.0f} at +5/+10/+20 s "
                f"(80% band at +20 s: {lo20:.0f}-{hi20:.0f}; {shape})")
        headline = f"learned: lam {c:.0f} -> ~{med20:.0f} at +20 s [{lo20:.0f}-{hi20:.0f}], {shape.split(';')[0]}"
    alert = None
    if trend == "rising" and med20 > 1.5 * max(c, 1.0) and lo20 > 1.1 * c:
        alert = ("  ALERT: arrival rate ramping — even the low end of the band rises; consider "
                 "pre-provisioning (tighten=true, raise lyapunov_V) ahead of confirmation.")
    elif levelling:
        alert = (f"  NOTE: the ramp is likely levelling off near ~{med20:.0f} UEs/s — size headroom "
                 f"for the plateau, not for a straight-line extrapolation.")
    return sig, line, headline + ("" if alert is None else " · " + alert.split(":")[0].strip()), alert


def install_forecast_tool() -> None:
    """Swap the framework's get_forecast for the learned/linear switchable version (same name, so the
    framework's ablation gate and the judge's prompt keep working unchanged)."""
    from mcp_server.server import mcp
    from runtime import host
    from shared.forecast import forecast_signals, summarize_forecast
    from app.events import bus

    forecaster.load()
    getattr(mcp, "local_provider", mcp).remove_tool("get_forecast")

    @mcp.tool(name="get_forecast")
    def get_forecast() -> dict:
        """Short-term forecast of where the telemetry is HEADING (next ~20 s).

        Arrival rate (lam): a model learned from thousands of simulated load traces gives a
        median forecast at +5/+10/+20 s with an 80% band (p10-p90) — it knows staircase ramps
        level off at a plateau, so it does not extrapolate a ramp forever. Retry-rate, fail-rate
        and queue: least-squares trend over the last 30 s. Use a rising arrival-rate forecast to
        PRE-PROVISION (raise lyapunov_V, tighten=true) before a storm is confirmed; a wide band
        means the outcome is uncertain."""
        if not host.forecast_enabled:
            return {"disabled": "forecast unavailable at this site (ablation)"}
        if host.sim is None or len(host.sim.telemetry) < 3:
            return {"error": "insufficient data — episode may not have started yet"}
        tel = host.sim.telemetry
        out = forecast_signals(tel)
        hist = np.array([s.lam_current for s in tel[-WINDOW:]], dtype=float)
        lin = {h: round(linear_forecast(hist, h), 1) for h in HORIZONS}
        if not forecaster.active:
            out["summary"] = summarize_forecast(tel)
            out["model"] = "linear least-squares fit"
            bus.emit("forecast", "mcp", "nonrt", label="linear", mode="linear", t_now=out.get("t_now"),
                     current=float(hist[-1]), linear=lin)
            return out
        sig, line, headline, alert = _learned_lam(hist)
        holding = sig["holding"]
        out["signals"]["lam"] = sig
        out["model"] = "learned quantile model (arrival rate) + linear fit (other signals)"
        lines = [f"FORECAST (arrival rate: learned model, 80% band; others: linear fit over "
                 f"{out['window_s']:.0f}s):", line]
        if alert:
            lines.insert(1, alert)
        for name in ("retry_rate", "fail_rate", "queue_len"):
            s = out["signals"].get(name)
            if s:
                lines.append(f"  {name}: {s['current']:.0f} -> ~{s['predicted']:.0f} "
                             f"({s['trend']}, {s['slope_per_s']:+.1f}/s, {s['confidence']} conf)")
        out["summary"] = "\n".join(lines)
        out["headline"] = headline
        bus.emit("forecast", "mcp", "nonrt", label="learned", mode="learned", t_now=out.get("t_now"),
                 current=float(hist[-1]), path=sig["path"], linear=lin, levelling_off=sig["levelling_off"],
                 holding=holding)
        return out
