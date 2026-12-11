"""
Training traces for the learned forecaster: arrival-rate timelines sampled at the 1 s telemetry
cadence from the SIMULATOR'S OWN traffic builders (sim.config) with randomised parameters, plus
generic random staircases and visitor-style bumps so the model is not tied to one storyline.

The arrival rate the judge sees (TelemetrySample.lam_current) is exactly the traffic schedule's
rate at that second, so sampling TrafficConfig.rates_at() reproduces the telemetry signal without
running the full discrete-event simulation (milliseconds per trace instead of seconds).
"""
from __future__ import annotations

import random

import numpy as np

from sim.config import (
    TrafficConfig, TrafficPhase, single_storm_traffic, single_ramp_traffic, event_surge_traffic,
    botnet_event_traffic, multi_storm_ramp_traffic, multi_storm_flat_traffic, mixed_storm_traffic,
)

MAX_LEN = 320          # seconds per trace (demo episodes are ~2-4 min)


def sample(tc: TrafficConfig, length: float | None = None) -> np.ndarray:
    """Arrival rate (benign + botnet) at t = 0, 1, 2, ... like the telemetry stream."""
    n = int(min(length or tc.horizon(), tc.horizon(), MAX_LEN))
    return np.array([sum(tc.rates_at(float(t))) for t in range(n)], dtype=float)


def _bumps(lam: np.ndarray, rng: random.Random) -> np.ndarray:
    """Visitor-style additive disturbances (small crowds, short spikes, a slow drift)."""
    lam = lam.copy()
    for _ in range(rng.choice([0, 0, 1, 1, 2, 3])):
        a = rng.randrange(0, max(1, len(lam) - 10))
        dur = rng.choice([3, 5, 8, 12, 20, 30])
        lam[a:a + dur] += rng.uniform(8, 90)
    return lam


def _staircase(rng: random.Random) -> np.ndarray:
    """A generic random episode: calm, then 1-3 events of random shape, gaps between."""
    base = rng.uniform(10, 40)
    lam: list[float] = [base] * int(rng.uniform(8, 50) if rng.random() < 0.5 else rng.uniform(50, 160))
    for _ in range(rng.choice([1, 1, 2, 2, 3])):
        peak = base + rng.uniform(25, 320)
        kind = rng.choice(["step", "ramp", "ramp", "slow", "spike", "irregular", "double"])
        if kind == "step":
            lam += [peak] * int(rng.uniform(6, 50))
        elif kind == "spike":
            lam += [peak] * int(rng.uniform(2, 7))
        elif kind in ("ramp", "slow", "irregular", "double"):
            steps = rng.randint(2, 7) if kind != "slow" else rng.randint(5, 12)
            for k in range(1, steps + 1):
                frac = k / steps
                if kind == "irregular":
                    frac = min(1.0, frac * rng.uniform(0.7, 1.3))
                dur = rng.uniform(2, 8) if kind != "slow" else rng.uniform(4, 12)
                lam += [base + (peak - base) * frac] * max(1, int(round(dur)))
            lam += [peak] * int(rng.uniform(4, 45))
            if kind == "double":                          # a second leg up after a pause
                peak2 = peak + rng.uniform(20, 150)
                for k in range(1, rng.randint(2, 5) + 1):
                    lam += [peak + (peak2 - peak) * k / 4] * int(rng.uniform(2, 6))
                lam += [peak2] * int(rng.uniform(4, 30))
        # come down: instantly or as a short staircase
        if rng.random() < 0.6:
            pass
        else:
            top = lam[-1]
            for k in range(1, rng.randint(2, 4) + 1):
                lam += [top - (top - base) * k / 4] * int(rng.uniform(2, 6))
        lam += [base] * int(rng.uniform(8, 120))
    return np.array(lam[:MAX_LEN], dtype=float)


def _builder(rng: random.Random) -> np.ndarray:
    """One of the simulator's scenario families with randomised parameters."""
    normal = rng.uniform(12, 35)
    peak = normal + rng.uniform(40, 300)
    U = rng.uniform
    # calm leads mostly short (the demo's ~20 s) but often long: calm must NOT mean "a surge is due"
    lead = lambda: U(10, 40) if rng.random() < 0.5 else U(40, 160)
    k = rng.choice(["single_storm", "single_ramp", "event", "botnet_event", "multi_ramp",
                    "multi_flat", "mixed", "crowd"])
    if k == "single_storm":
        tc = single_storm_traffic(normal=normal, storm=peak, t_pre=lead(), t_storm=U(15, 70),
                                  t_post=U(20, 60))
    elif k == "single_ramp":
        tc = single_ramp_traffic(normal=normal, peak=peak, t_pre=lead(), ramp=U(8, 40),
                                 hold=U(8, 50), t_post=U(20, 60), ramp_steps=rng.randint(2, 8))
    elif k == "event":
        tc = event_surge_traffic(surge_rate=peak, normal=normal, lead=lead(), surge_dur=U(15, 60),
                                 post=U(20, 60))
    elif k == "botnet_event":
        tc = botnet_event_traffic(event_surge=peak, normal=normal, benign_during_botnet=normal + U(0, 20),
                                  botnet_peak=U(60, 300), lead=lead(), ramp=U(8, 36), hold=U(8, 30),
                                  gap=U(10, 90), ramp_steps=rng.randint(2, 8))
    elif k == "multi_ramp":
        tc = multi_storm_ramp_traffic(peak_benign=peak, peak_botnet=U(0, 120), normal=normal,
                                      lead=lead(), ramp=U(8, 30), hold=U(8, 30), gap=U(10, 90),
                                      n_storms=rng.randint(1, 3), ramp_steps=rng.randint(2, 8))
    elif k == "multi_flat":
        tc = multi_storm_flat_traffic(benign=peak, botnet=U(0, 120), normal=normal, lead=lead(),
                                      storm=U(10, 50), gap=U(10, 90), n_storms=rng.randint(1, 3))
    elif k == "mixed":
        ramp = U(8, 30)
        tc = mixed_storm_traffic(ramped=rng.random() < 0.6, increasing=rng.random() < 0.5, normal=normal,
                                 storm=ramp + U(8, 30), gap=U(10, 90), lead=lead(), ramp=ramp,
                                 ramp_steps=rng.randint(2, 8))
    else:   # the unannounced-crowd shape (app/inject.py) with random sizes and timings
        t, ph = lead(), []
        ph.append(TrafficPhase(0.0, t, normal, 0.0))
        steps, dt = rng.randint(2, 6), U(2, 6)
        for i in range(1, steps + 1):
            ph.append(TrafficPhase(t, t + dt, normal + (peak - normal) * i / steps, 0.0)); t += dt
        hold = U(10, 60)
        ph.append(TrafficPhase(t, t + hold, peak, 0.0)); t += hold
        ph.append(TrafficPhase(t, t + U(20, 40), normal, 0.0))
        tc = TrafficConfig(phases=ph, baseline_rate=normal)
    return sample(tc)


def _quiet(rng: random.Random) -> np.ndarray:
    """A calm stretch with no event at all (most of a real network's day)."""
    return np.full(int(rng.uniform(60, MAX_LEN)), rng.uniform(10, 40))


def random_trace(rng: random.Random) -> np.ndarray:
    r = rng.random()
    lam = _quiet(rng) if r < 0.12 else _builder(rng) if r < 0.65 else _staircase(rng)
    return _bumps(lam, rng) if rng.random() < 0.4 else lam


def demo_traces() -> dict[str, np.ndarray]:
    """The demo's actual scenarios (app/scenarios.py), for the held-out showcase evaluation."""
    from app.scenarios import _scenario_traffic
    out = {}
    for name in ("single_storm", "single_ramp", "event_heavy", "llm_compare", "multi_storm_ramp",
                 "crowd_story"):
        out[name] = sample(_scenario_traffic(name))
    return out
