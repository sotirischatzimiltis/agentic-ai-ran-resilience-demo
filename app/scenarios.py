"""
Baseline arms + chart metadata for the demo.

We reproduce the Exp 2 comparison live: the same scenario+seed is run through the non-agentic
controllers HEADLESS and non-realtime (a fraction of a second each, no LLM), so the dashboard can
show the full Agentic vs Static vs Lyapunov vs Rule-based table plus each arm's average capacity
and resilience efficiency. Same seed + same traffic => identical arrival realisation, fair compare.

  Static (c=8)  FixedController      — fixed mid capacity, no filter, no anticipation
  Lyapunov      LyapunovController   — reactive drift-plus-penalty capacity, no filter
  Rule-based    RuleBasedController  — the agentic decision tree hardcoded: reactive capacity +
                                       malicious filter + forecast, but calendar-free (no LLM)

Everything imports the framework read-only; nothing in it is modified.
"""
from __future__ import annotations

from sim.config import (
    SimConfig, open_ran_arch, RRCConfig,
    single_storm_traffic, single_ramp_traffic, botnet_event_traffic,
    event_surge_traffic, multi_storm_ramp_traffic,
)
from sim.simulator import StormSim
from sim.controllers import FixedController, LyapunovController
from sim.metrics import (
    resilience_multi, resilience_efficiency, avg_servers,
    benign_success_rate, benign_false_positive_rate, malicious_blocked_rate, utility,
    malicious_filtered_rate,
)
from agents.rule_based_controller import RuleBasedController
from shared.events import EXP1_EVENT
from runtime import UP
from app.inject import overlay, APP_SCENARIOS
from sim.config import TrafficConfig

C_MAX = 16
GHOST_ARM = "rule"   # which baseline is drawn as the ghost line on the charts


# Provisioning delay used across the demo. Short (2s) so pre-provisioning ramps fit inside the
# compact leads below, keeping each episode ~2 min. MUST match session.start_agentic's value.
PROVISION_DELAY = 2.0


def _traffic_for(scenario: str, segments: list | None = None):
    """Scenario traffic (+ any visitor-injected segments, so every arm sees the same disturbance)."""
    tr = _scenario_traffic(scenario)
    if segments:
        tr = TrafficConfig(phases=overlay(tr.phases, segments, tr.baseline_rate),
                           baseline_rate=tr.baseline_rate)
    return tr


def _scenario_traffic(scenario: str):
    """Mirror runtime.start's DEMO-compact scenario -> traffic map (keep in sync with runtime.py)."""
    if scenario in APP_SCENARIOS:
        return TrafficConfig(phases=APP_SCENARIOS[scenario](), baseline_rate=20.0)
    if scenario == "llm_compare":
        return botnet_event_traffic(EXP1_EVENT.surge_peak(),
                                    lead=20.0, ramp=12.0, hold=12.0, gap=20.0)
    if scenario == "single_ramp":
        return single_ramp_traffic(t_pre=20.0, ramp=20.0, hold=20.0, t_post=30.0, ramp_steps=4)
    if scenario == "event_heavy":
        return event_surge_traffic(surge_rate=EXP1_EVENT.surge_peak(),
                                   lead=50.0, surge_dur=30.0, post=20.0)
    if scenario == "multi_storm_ramp":
        return multi_storm_ramp_traffic(lead=20.0, ramp=12.0, hold=12.0, gap=12.0)
    return single_storm_traffic(t_pre=20.0, t_storm=40.0, t_post=30.0)


def event_times(scenario: str, traffic) -> list[float]:
    """Scheduled-event onset times to mark on the timeline (the benign surge each scenario carries)."""
    sw = traffic.storm_windows()
    if scenario == "llm_compare" and len(sw) >= 2:
        return [sw[1][0]]
    if scenario == "event_heavy" and sw:
        return [sw[0][0]]
    return []


def mal_outcomes(stats) -> dict:
    """Botnet UE outcomes, split: filtered at admission / failed (starved) / attached (got through)."""
    return {"filtered": stats.malicious_dropped, "failed": stats.malicious_failed,
            "attached": max(0, stats.completed - stats.benign_completed)}


def _downsample(rows: list[dict], target: int = 200) -> list[dict]:
    if len(rows) <= target:
        return rows
    k = len(rows) / target
    return [rows[int(i * k)] for i in range(target)]


def _run_arm(scenario, seed, factory, c0, assessment_interval, want_series, segments=None) -> dict:
    traffic = _traffic_for(scenario, segments)
    cfg = SimConfig(arch=open_ran_arch(), rrc=RRCConfig(t300_ms=1000, max_attempts=5),
                    traffic=traffic, c0=c0, c_max=C_MAX, seed=seed, realtime=False,
                    server_provision_delay_s=PROVISION_DELAY)
    sim = StormSim(cfg)
    sim.run(controller=factory())

    storms = traffic.storm_windows()
    P = 0.0
    if len(sim.telemetry) >= 4:
        try:
            P = round(resilience_multi(sim.telemetry, sim.mu_single, UP, storms)["P_episode"], 4)
        except Exception:
            P = 0.0
    servers = avg_servers(sim.telemetry)
    out = {
        "P": P,
        "benign_served": round(benign_success_rate(sim.stats), 3),
        "benign_fp": round(benign_false_positive_rate(sim.stats), 3),
        "malicious_blocked": round(malicious_blocked_rate(sim.stats), 3),
        "malicious_filtered": round(malicious_filtered_rate(sim.stats), 3),
        "mal_outcomes": mal_outcomes(sim.stats),
        "servers": round(servers, 2),
        "eff": round(resilience_efficiency(P, servers, C_MAX), 3),
    }
    if want_series:
        out["series"] = _downsample([{
            "t": round(s.t, 1), "lam": round(s.lam_current, 1), "q": s.queue_len,
            "c": s.c_online, "u": round(utility(s, sim.mu_single, UP), 3),
        } for s in sim.telemetry])
    return out


# Display order + labels for the comparison arms (streamed one at a time during phase 1).
ARM_ORDER = [("static", "Static (c=8)"), ("lyapunov", "Lyapunov"), ("rule", "Rule-based")]


def _arm_factory(key: str, assessment_interval: float):
    """(label, c0, controller-factory) for one arm key."""
    if key == "static":
        return "Static (c=8)", 8, lambda: FixedController(8)
    if key == "lyapunov":
        return "Lyapunov", 1, lambda: LyapunovController(V=1, W=1, util_p=UP)
    return "Rule-based", 2, lambda: RuleBasedController(
        assessment_interval=assessment_interval, util_p=UP)


def run_one_arm(scenario: str, seed: int, key: str, assessment_interval: float = 8.0,
                segments: list | None = None) -> dict:
    """Run a single baseline arm headless (series only for the ghost arm)."""
    label, c0, factory = _arm_factory(key, assessment_interval)
    r = _run_arm(scenario, seed, factory, c0, assessment_interval, want_series=(key == GHOST_ARM),
                 segments=segments)
    r["label"] = label
    return r


def run_baselines(scenario: str, seed: int = 3, assessment_interval: float = 8.0) -> dict:
    """Run all non-agentic arms and return the full comparison payload."""
    arms = {key: run_one_arm(scenario, seed, key, assessment_interval) for key, _ in ARM_ORDER}
    return {"arms": arms, "ghost": GHOST_ARM}
