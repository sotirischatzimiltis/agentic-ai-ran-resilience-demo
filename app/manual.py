"""
ManualSession — the sandbox tab.

Starts a BARE free-running sim (runtime.SimHost.start_manual), lets the operator drive the traffic
(benign + botnet rates) and, until agents are spawned, the actuators (servers + drop) directly.
"Spawn agents" attaches the Non-RT judge + fast loop, which then own servers + drop; the operator
keeps driving traffic and can send operator intents (posture, and — the point — scheduling an event
on the calendar so the judge pre-provisions for it).

Uses the same runtime.host as the demo tab, so only one sim runs at a time (single-user dashboard).
"""
from __future__ import annotations

import asyncio
import time

from agents.near_rt_control_loop import run_control_loop
from agents.non_rt_agent import build_non_rt_agent, compose_system_prompt, run_assessment_loop
from agents.orchestrator import build_orchestrator_agent
from shared.policy import SharedPolicy, RunStats
from runtime import host as sim_host, UP
from scripts.run import resolve_model
from sim.metrics import (
    utility, benign_success_rate, benign_false_positive_rate, malicious_blocked_rate, malicious_filtered_rate, avg_servers,
)
from app.events import TappedAgent, watch_session
from app.scenarios import mal_outcomes
from app.reflex import NearRTReflex
from app.session import stop_sim_thread, IntentDesk, _ORCH_MODEL, _parse_model, _model_settings, orchestrator_settings


class ManualSession:
    """One manual sandbox: bare sim + optional agent loops + operator intents."""

    def __init__(self, reflex: bool = True):
        self.policy = SharedPolicy()
        self.stats = RunStats()
        self.reflex = NearRTReflex(self.policy, self.stats, enabled=reflex)
        self._orchestrator = None
        self.orch_settings = None
        self.desk: IntentDesk | None = None
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task] = []
        self.agents_on = False
        self.started = False
        self._t0 = time.monotonic()
        # Live control state driven from the UI sliders.
        self.state = {"benign": 20.0, "botnet": 0.0, "servers": 2, "drop": 0.0, "t300": 1000}
        self.rt_factor = 1.0

    # ------------------------------------------------------------------ start
    async def start(self, benign: float, botnet: float, t300: int, rt_factor: float) -> None:
        self.state.update(benign=float(benign), botnet=float(botnet), t300=int(t300), servers=2, drop=0.0)
        self.rt_factor = rt_factor
        # Orchestrator is available immediately so intents (posture + calendar) work before/without agents.
        self._orchestrator = build_orchestrator_agent(resolve_model(_ORCH_MODEL))
        self.orch_settings = orchestrator_settings()
        self.desk = IntentDesk(self._orchestrator, self.orch_settings, self.policy, self.stats)
        await stop_sim_thread()          # a previous demo/manual sim must be gone first
        msg = sim_host.start_manual(benign=benign, botnet=botnet, t300_ms=int(t300),
                                    rt_factor=rt_factor, provision_delay=2.0)
        print(f"[Manual] {msg}")
        self._t0 = time.monotonic()
        self.started = True

    # ---------------------------------------------------------------- control
    def set_control(self, key: str, value) -> None:
        sim = sim_host.sim
        if sim is None:
            return
        if key in ("benign", "botnet"):
            self.state[key] = max(0.0, float(value))
            sim.live_rate_override = (self.state["benign"], self.state["botnet"])
        elif key == "t300":
            self.state["t300"] = int(value)
            sim.cfg.rrc.t300_ms = int(value)
        elif key == "servers" and not self.agents_on:   # manual actuation only until agents take over
            self.state["servers"] = int(value)
            sim.set_servers(int(value))
        elif key == "drop" and not self.agents_on:
            self.state["drop"] = max(0.0, min(1.0, float(value)))
            sim.set_malicious_drop_prob(self.state["drop"])

    # ---------------------------------------------------------------- agents
    async def spawn_agents(self, model_str: str) -> None:
        if self.agents_on:
            return
        slug, reasoning_off = _parse_model(model_str)
        judge = TappedAgent(build_non_rt_agent(
            resolve_model(slug),
            system_prompt=compose_system_prompt(None, calendar_enabled=True, forecast_enabled=True)), slug)
        js = _model_settings(slug, reasoning_off)
        self._stop.clear()
        self._tasks = [
            asyncio.create_task(run_control_loop(self.policy, self._stop, 1.0, self.stats, None)),
            asyncio.create_task(watch_session(self.stats)),
            asyncio.create_task(self.reflex.run()),
            asyncio.create_task(run_assessment_loop(judge, self.policy, self._stop, 8.0, self.stats,
                                                    window_s=30.0, model_settings=js)),
        ]
        self.agents_on = True
        print("[Manual] agents spawned - judge + fast loop now own servers + drop")

    # ---------------------------------------------------------------- intent
    def accepting_intents(self) -> bool:
        return self.desk is not None and self.started

    # ------------------------------------------------------------------- stop
    async def stop(self) -> None:
        self._stop.set()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks = []
        if self.desk:
            self.desk.drop_all()
        await stop_sim_thread()
        self.agents_on = False
        self.started = False

    @property
    def is_done(self) -> bool:
        return sim_host.is_done

    # -------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        sim = sim_host.sim
        p = self.policy
        pv = p.snapshot()   # EFFECTIVE view (operator override wins)
        frame: dict = {
            "mode": "manual",
            "running": self.started and sim is not None and not sim_host.is_done,
            "agents_on": self.agents_on,
            "manual": dict(self.state),
            "meta": {"sliding": True, "window": 120},   # free-running -> sliding window on the charts
            "policy": {
                "storm_active": pv.storm_active,
                "malicious_drop_prob": round(pv.malicious_drop_prob, 3),
                "lyapunov_V": round(pv.lyapunov_V, 2),
                "lyapunov_W": round(pv.lyapunov_W, 2),
                "min_servers": pv.min_servers,
                "reserve_servers": pv.reserve_servers,
                "event_time": round(pv.event_time, 1),
                "operator_note": p.operator_note,
                "operator_override": (p.operator_V is not None or p.operator_W is not None),
            },
            "stats": {"assessments": self.stats.non_rt_assessments,
                      "intents_routed": self.stats.intents_routed,
                      "near_rt_steps": self.stats.near_rt_steps},
            "directives": self.desk.history[-10:] if self.desk else [],
            "reflex": self.reflex.view(),
            "calendar": [
                {"t": round(e.t_start, 1), "name": e.name,
                 "committed": round(e.t_start, 1) in sim_host.calendar_committed}
                for e in (sim_host.calendar or [])
            ],
        }
        if sim is not None and sim.telemetry:
            s = sim.telemetry[-1]
            frame["telemetry"] = {
                "t": round(s.t, 1),
                "lam": round(s.lam_current, 1),
                "benign_rate": round(self.state["benign"], 1),
                "malicious_rate": round(self.state["botnet"], 1),
                "queue_len": s.queue_len,
                "c_online": s.c_online,
                "c_target": s.c_target,
                "utility": round(utility(s, sim.mu_single, UP), 3),
            }
            st = sim.stats
            frame["metrics"] = {
                "benign_served": round(benign_success_rate(st), 3),
                "benign_fp": round(benign_false_positive_rate(st), 3),
                "malicious_blocked": round(malicious_blocked_rate(st), 3),
                "malicious_filtered": round(malicious_filtered_rate(st), 3),
                "mal_outcomes": mal_outcomes(st),
                "servers": round(avg_servers(sim.telemetry), 2),
            }
        return frame
