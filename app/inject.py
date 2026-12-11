"""
Visitor-triggered disturbances for a LIVE demo episode (booth free play).

A scenario's traffic is a piecewise-constant list of TrafficPhases (sim.cfg.traffic.phases), which
the sim's arrival process reads every arrival via traffic.rates_at(t). An injection is a set of
additive rate segments; overlay() rebuilds the phase list = scenario phases + all injections, and
the session swaps it in atomically (a list assignment). The framework is not modified.

Because storm_windows() is computed from the phases, injected surges automatically count in the
resilience score P and show as storm shading on the charts. The same overlay is applied to the
headless baseline arms, so the comparison strip stays fair (every arm sees the same disturbance).

Kinds
  botnet  malicious attach flood, ramped in 3 steps (so the forecast can catch the onset)
  crowd   UNANNOUNCED benign flash crowd: legit load the judge may mistake for an attack
  event   a real scheduled event from the reserve-sizing portfolio: put on the calendar ~40 s ahead
          (name + venue only; the judge must estimate the crowd), and its hidden TRUE attendance
          drives the actual surge at that time
"""
from __future__ import annotations

from sim.config import TrafficConfig, TrafficPhase
from shared.events import PORTFOLIO, surge_peak

# Disturbance shapes (sim seconds / UEs/s). Sized like the paper's compact demo scenarios.
BOTNET_STEPS = [(4.0, 80.0), (4.0, 160.0), (14.0, 220.0)]   # (duration, malicious rate) ramp + hold
CROWD_RATE, CROWD_DUR = 160.0, 20.0                          # extra benign UEs/s for an unannounced crowd
EVENT_LEAD, EVENT_DUR = 40.0, 25.0                           # calendar lead time, surge duration
START_DELAY = 2.0                                            # an action lands this long after the click
END_MARGIN = 5.0                                             # must finish this long before the episode ends


def portfolio() -> list[dict]:
    """The events a visitor can announce (attendance is NOT sent to the browser before the run)."""
    return [{"idx": i, "name": e.name, "venue": e.venue, "sold_out": e.sold_out}
            for i, e in enumerate(PORTFOLIO)]


def segments_for(kind: str, t_now: float, baseline: float, event_idx: int | None = None):
    """(segments, t_start, t_end, extra) for one injection. segment = (t0, t1, benign_add, botnet_add)."""
    t0 = t_now + START_DELAY
    if kind == "botnet":
        segs, t = [], t0
        for dur, rate in BOTNET_STEPS:
            segs.append((t, t + dur, 0.0, rate))
            t += dur
        return segs, t0, t, {"label": "Botnet attack", "peak": BOTNET_STEPS[-1][1]}
    if kind == "crowd":
        return ([(t0, t0 + CROWD_DUR, CROWD_RATE, 0.0)], t0, t0 + CROWD_DUR,
                {"label": "Unannounced flash crowd", "peak": baseline + CROWD_RATE})
    if kind == "event":
        ev = PORTFOLIO[int(event_idx or 0)]
        t_ev = t_now + EVENT_LEAD
        add = max(0.0, surge_peak(ev.attendance) - baseline)   # same law as event_surge_traffic
        return ([(t_ev, t_ev + EVENT_DUR, add, 0.0)], t_ev, t_ev + EVENT_DUR,
                {"label": ev.name, "venue": ev.venue, "sold_out": ev.sold_out,
                 "attendance": ev.attendance, "ideal_reserve": ev.ideal_reserve(),
                 "peak": baseline + add})
    raise ValueError(f"unknown injection kind '{kind}'")


def overlay(base: list[TrafficPhase], segments: list[tuple], baseline: float) -> list[TrafficPhase]:
    """Scenario phases + additive segments -> a new contiguous phase list (adjacent equal rates merged)."""
    if not base:
        return list(base)
    horizon = max(p.t_end for p in base)
    cuts = {p.t_start for p in base} | {p.t_end for p in base}
    for a, b, _, _ in segments:
        cuts.update(x for x in (a, b) if 0.0 < x < horizon)
    cuts = sorted(cuts)
    tc = TrafficConfig(phases=list(base), baseline_rate=baseline)
    out: list[TrafficPhase] = []
    for a, b in zip(cuts, cuts[1:]):
        if b - a <= 1e-9:
            continue
        mid = (a + b) / 2
        ben, bot = tc.rates_at(mid)
        label = next((p.label for p in base if p.t_start <= mid < p.t_end), "")
        for s0, s1, bad, mad in segments:
            if s0 <= mid < s1:
                ben, bot = ben + bad, bot + mad
                label = "visitor"
        if out and abs(out[-1].benign_rate - ben) < 1e-9 and abs(out[-1].botnet_rate - bot) < 1e-9:
            out[-1] = TrafficPhase(out[-1].t_start, b, ben, bot, out[-1].label)
        else:
            out.append(TrafficPhase(a, b, ben, bot, label))
    return out


def free_play_phases(horizon: float = 240.0, baseline: float = 20.0) -> list[TrafficPhase]:
    """Free-play scenario: a calm network for `horizon` seconds; visitors supply every disturbance."""
    return [TrafficPhase(0.0, horizon, baseline, 0.0, "calm")]


def crowd_story_phases(baseline: float = 20.0, peak: float = 160.0) -> list[TrafficPhase]:
    """Unannounced-crowd story: a legitimate crowd with NO calendar entry, ramping to `peak` over 16 s
    and held to t=90 s, long enough for the full human-in-the-loop arc: reflex/judge mistake it for an
    attack -> operator says it is legitimate -> the judge releases the filter while the crowd is there.
    A fast RAMP, not a step: a step this size collapses every reactive controller (serial server
    boot + retry amplification), which would make the story about capacity instead of false positives."""
    ph, t = [TrafficPhase(0.0, 20.0, baseline, 0.0, "calm")], 20.0
    for i in range(1, 5):
        end = t + 4.0 if i < 4 else 90.0
        ph.append(TrafficPhase(t, end, baseline + (peak - baseline) * i / 4, 0.0, "unannounced crowd"))
        t = end
    ph.append(TrafficPhase(90.0, 120.0, baseline, 0.0, "recover"))
    return ph


# Scenarios defined by the app (not in runtime.start): they start as runtime's calm-onset
# single_storm and swap in these phases at t~0 (the first 20 s of single_storm are calm baseline).
APP_SCENARIOS = {"free_play": free_play_phases, "crowd_story": crowd_story_phases}
