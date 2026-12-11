"""
EpisodeSession — drives one live agentic episode and exposes its state.

This mirrors the framework's ``agents.orchestrator.run_episode`` but keeps live
references to the shared policy, the run stats and the sim host, so the web
dashboard can (a) stream telemetry + the judge's current verdict in real time and
(b) inject an operator intent on demand and watch the orchestrator ground it.

It imports the framework as-is (vendored under ./framework, on PYTHONPATH) and
changes nothing in it.
"""
from __future__ import annotations

import asyncio
import os
import time

# --- framework (read-only import; PYTHONPATH points at the framework root) ---
from scripts.run import resolve_model
from agents.near_rt_control_loop import run_control_loop
from agents.non_rt_agent import (
    build_non_rt_agent, compose_system_prompt, run_assessment_loop,
)
from agents.orchestrator import build_orchestrator_agent, PRIORITY_VW
from shared.policy import SharedPolicy, RunStats
from shared.event_calendar import ScheduledEvent
from runtime import host as sim_host, UP
from sim.metrics import (
    utility, benign_success_rate, benign_false_positive_rate, malicious_blocked_rate, malicious_filtered_rate,
    resilience_multi, resilience_efficiency, avg_servers,
)
from app.scenarios import run_one_arm, event_times, ARM_ORDER, GHOST_ARM, mal_outcomes
from app.events import bus, TappedAgent, watch_session
from app import inject as inj
from app.reflex import NearRTReflex
from app.memory import memory, LESSONS_TOOL_DOC


# ---------------------------------------------------------------------------------------------
# Stoppable scenario run. SimHost.start() runs the episode as env.run(until=horizon) in a thread,
# which nothing can interrupt — so Stop left the old sim running and the next Start was silently
# ignored ("episode already running"). We swap the host's thread target (instance attribute, the
# framework file is untouched) for a stepping loop that honours the host's existing _stop_flag,
# exactly like the manual sandbox's _run_manual.
def _stoppable_run():
    sim = sim_host.sim
    traffic = sim.cfg.traffic
    try:
        # horizon re-read every step: free play swaps in its own (longer) phase list after start
        while not sim_host._stop_flag and sim.env.peek() < traffic.horizon():
            sim.env.step()
        if not sim_host._stop_flag:
            sim._check_invariants()
    except Exception as e:  # never let the sim thread die silently
        print(f"[Orchestrator] sim thread ended: {type(e).__name__}: {e}")
    finally:
        sim_host._done.set()


sim_host._run = _stoppable_run


async def stop_sim_thread(timeout: float = 3.0) -> None:
    """Ask the running sim thread to end and wait (off the event loop) until it has."""
    sim_host.stop_sim()
    th = getattr(sim_host, "_thread", None)
    if th is not None and th.is_alive():
        await asyncio.to_thread(th.join, timeout)


# The SMO orchestrator (intent grounding) is always this capable model, regardless of the judge
# model picked in the UI. Reasoning is OFF for snappy live grounding (~3-5s vs ~15-20s); grounding
# is usually unambiguous. Flip _ORCH_REASONING_OFF to False to match the paper's grounding experiment.
_ORCH_MODEL = "openrouter:openai/gpt-5.4-mini"
_ORCH_REASONING_OFF = True


def orchestrator_settings() -> dict | None:
    return _model_settings(_ORCH_MODEL, _ORCH_REASONING_OFF)


def _parse_model(model_str: str) -> tuple[str, bool]:
    """Split an optional '::reasoning=off' marker from the slug. Returns (clean_slug, reasoning_off)."""
    if "::reasoning=off" in model_str:
        return model_str.split("::", 1)[0], True
    return model_str, False


def _model_settings(slug: str, reasoning_off: bool) -> dict | None:
    """Per-model LLM settings mirroring the paper's judge_settings():
      gpt-5.4-mini, reasoning ON  -> {max_tokens, extra_body:{reasoning:{effort:high}}}, no temperature
      gpt-5.4-mini, reasoning OFF -> {temperature:0, extra_body:{reasoning:{enabled:False}}}
      every other model           -> framework default (timeout + temperature 0)."""
    if "gpt-5.4-mini" in slug:
        if reasoning_off:
            return {"timeout": 60.0, "temperature": 0.0,
                    "extra_body": {"reasoning": {"enabled": False}}}
        return {"timeout": 60.0, "max_tokens": 8000,
                "extra_body": {"reasoning": {"effort": "high"}}}
    return None


# ---------------------------------------------------------------------------------------------
# Operator intent -> orchestrator directive, with a human-in-the-loop (HITL) approval step.
#   propose : the SMO orchestrator (LLM) grounds the free-text intent into a directive; nothing is
#             applied yet, the UI shows the planned changes.
#   approve : the planned changes are applied to the shared policy / calendar.
#   reject  : discarded.
# Default: propose + apply in one go. Approval is optional (console "review before applying").
_DUP_EVENT_TOL_S = 15.0   # an orchestrator event this close to a scheduled one is the SAME event


def _plan(d, policy) -> tuple[list[str], dict, list]:
    """Turn an OperatorDirective into (action strings, applied-dict, deferred ops). Nothing mutates
    until the ops are run, so the same plan serves as the preview and as the approved change."""
    actions, applied, ops = [], {}, []

    posture_changed = (d.priority != "balanced" or d.lyapunov_V is not None
                       or d.lyapunov_W is not None or d.min_servers is not None)
    if posture_changed:
        base_v, base_w = PRIORITY_VW.get(d.priority, PRIORITY_VW["balanced"])
        v = d.lyapunov_V if d.lyapunov_V is not None else base_v
        w = d.lyapunov_W if d.lyapunov_W is not None else base_w
        ops.append(lambda: policy.set_operator(lyapunov_V=v, lyapunov_W=w, min_servers=d.min_servers))
        applied.update(priority=d.priority, lyapunov_V=v, lyapunov_W=w)
        if d.min_servers:
            applied["min_servers"] = d.min_servers
        floor = f", min_servers={d.min_servers}" if d.min_servers else ""
        actions.append(f"policy(priority={d.priority}, V={v:.0f}, W={w:.2f}{floor})")

    if d.schedule_event_name and d.schedule_event_t is not None:
        same = [e for e in (sim_host.calendar or [])
                if abs(e.t_start - d.schedule_event_t) <= _DUP_EVENT_TOL_S]
        if same:   # the operator is describing an event already on the calendar: don't duplicate it
            e = same[0]
            applied["event_matched"] = {"name": e.name, "t": round(e.t_start, 1)}
            actions.append(f"matches calendar event '{e.name}'@t={e.t_start:.0f}s (not re-added)")
        else:
            ev = ScheduledEvent(t_start=d.schedule_event_t, name=d.schedule_event_name,
                                venue=d.schedule_event_venue or "", sold_out=d.schedule_event_sold_out)
            ops.append(lambda: sim_host.calendar.append(ev))
            applied["event"] = {"name": d.schedule_event_name, "t": d.schedule_event_t}
            actions.append(f"scheduled '{d.schedule_event_name}'@t={d.schedule_event_t:.0f}s")

    if d.nonrt_instruction:
        ops.append(lambda: policy.set_operator_note(d.nonrt_instruction))
        applied["nonrt_instruction"] = d.nonrt_instruction
        actions.append(f"delegated to Non-RT: \"{d.nonrt_instruction}\"")
    return actions, applied, ops


class IntentDesk:
    """Pending orchestrator directives awaiting operator approval (one per session)."""

    def __init__(self, orchestrator, orch_settings, policy, stats=None):
        self.orchestrator = orchestrator
        self.orch_settings = orch_settings
        self.policy = policy
        self.stats = stats
        self._pending: dict[int, tuple] = {}
        self.history: list[dict] = []        # every directive with its final status (for the UI)
        self._next = 0

    async def propose(self, text: str, review: bool = True) -> dict:
        if self.stats:
            self.stats.intents_routed += 1
        print(f"[Orchestrator] Operator intent: {text}")
        bus.emit("intent", "operator", "orchestrator", label=text)
        t0 = time.monotonic()
        result = await self.orchestrator.run(
            f"Operator intent: {text}\nCurrent {self.policy.context_str()}",
            model_settings=self.orch_settings)
        d = result.output
        actions, applied, ops = _plan(d, self.policy)
        self._next += 1
        did = self._next
        directive = {"id": did, "intent": text, "summary": "; ".join(actions) if actions else "no-op",
                     "reasoning": d.reasoning, "applied": applied, "status": "pending",
                     "latency_s": round(time.monotonic() - t0, 2)}
        self._pending[did] = (directive, ops)
        self.history.append(directive)
        if review:   # with the default no-review flow, approve() logs the applied directive instead
            print(f"[Orchestrator] proposed #{did}: {directive['summary']}  — awaiting operator approval")
        bus.emit("proposal", "orchestrator", "operator", label=directive["summary"], directive=directive)
        return directive

    def approve(self, did: int) -> dict | None:
        item = self._pending.pop(did, None)
        if item is None:
            return None
        directive, ops = item
        for op in ops:
            op()
        directive["status"] = "applied"
        d_applied = directive["applied"]
        print(f"[Orchestrator] {directive['summary']}  — {directive['reasoning']}")
        # a standing instruction / new event goes to the Non-RT judge; posture/floor to the fast loop
        dst = "nonrt" if (d_applied.get("nonrt_instruction") or d_applied.get("event")) else "nearrt"
        bus.emit("directive", "orchestrator", dst, label=directive["summary"], directive=directive)
        return directive

    def reject(self, did: int) -> dict | None:
        item = self._pending.pop(did, None)
        if item is None:
            return None
        directive = item[0]
        directive["status"] = "rejected"
        print(f"[Orchestrator] operator rejected #{did}: {directive['summary']}")
        bus.emit("rejected", "operator", "orchestrator", label=directive["summary"], directive=directive)
        return directive

    def pending(self) -> list[dict]:
        return [d for d, _ in self._pending.values()]

    def drop_all(self) -> None:
        for did in list(self._pending):
            self._pending[did][0]["status"] = "expired"
        self._pending.clear()

def _truth(name: str) -> dict:
    """Ground truth for a portfolio event (hidden from the judge; the dashboard reveals it)."""
    from shared.events import PORTFOLIO
    for ev in PORTFOLIO:
        if ev.name == name:
            return {"attendance": ev.attendance, "ideal_reserve": ev.ideal_reserve()}
    return {}


# Scenarios we expose in the UI (label -> runtime.start scenario key).
SCENARIOS = {
    "single_storm":     "Benign surge (step onset)",   # benign only, no botnet
    "single_ramp":      "Benign surge (ramp onset)",   # benign only, no botnet
    "llm_compare":      "Botnet storm + scheduled event",
    "event_heavy":      "Scheduled event only",
    "multi_storm_ramp": "Multi-storm (botnet, ramped)",
    "free_play":        "Free play (calm; visitors trigger events)",
    "crowd_story":      "Unannounced legitimate crowd (no calendar entry)",
}


class EpisodeSession:
    """One running episode. Single-user: the app holds at most one live session."""

    def __init__(self, *, model_str: str, scenario: str, rt_factor: float,
                 assessment_interval_s: float, poll_interval_s: float, window_s: float,
                 reflex: bool = True):
        slug, reasoning_off = _parse_model(model_str)        # strip '::reasoning=off' marker
        self.model_str = slug                                 # clean slug for the Non-RT JUDGE
        self.model_settings = _model_settings(slug, reasoning_off)         # judge settings
        self.orch_settings = orchestrator_settings()                       # orchestrator = gpt-5.4-mini
        self.scenario = scenario if scenario in SCENARIOS else "single_storm"
        self.rt_factor = rt_factor
        self.assessment_interval_s = assessment_interval_s
        self.poll_interval_s = poll_interval_s
        self.window_s = window_s

        self.policy = SharedPolicy()
        self.stats = RunStats()
        self._orchestrator = None
        self.desk: IntentDesk | None = None
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task] = []
        self._t0 = time.monotonic()
        self.error: str | None = None
        self.started = False
        # Non-agentic reference arms (static / lyapunov / rule), computed headless at start.
        self.baselines: dict | None = None
        self._baseline_task: asyncio.Task | None = None
        # Visitor-triggered disturbances (booth free play) — see app/inject.py.
        self.injections: list[dict] = []
        self._segments: list[tuple] = []
        self._base_phases: list = []
        self._baseline_rate = 20.0
        self._rebase_gen = 0
        self._scenario_events: list[float] = []
        self.reflex = NearRTReflex(self.policy, self.stats, enabled=reflex, rt_factor=rt_factor)
        self._initial_events: set[str] = set()   # calendar names the scenario itself scheduled
        self.evolved: dict | None = None         # the post-episode Evolve review's result
        self.mem_on = memory.enabled             # memory state for THIS episode (fixed at start)

    # ------------------------------------------------------------------ start
    async def compute_baselines(self, progress=None) -> None:
        """Phase 1: run the non-agentic reference arms headless (no LLM), one at a time.

        `progress` (optional async callback) is invoked after each arm as
        progress(key, arm, done, total, label) so the UI can fill the comparison rows live.
        """
        arms: dict = {}
        for i, (key, label) in enumerate(ARM_ORDER):
            arm = None
            try:
                arm = await asyncio.to_thread(
                    run_one_arm, self.scenario, 3, key, self.assessment_interval_s)
                arms[key] = arm
            except Exception as e:  # one arm failing must not break the demo
                print(f"[Orchestrator] baseline '{key}' failed ({type(e).__name__}: {e})")
            self.baselines = {"arms": dict(arms), "ghost": GHOST_ARM}
            if progress is not None:
                await progress(key, arm, i + 1, len(ARM_ORDER), label)

    async def start_agentic(self) -> None:
        """Phase 2: build the agents, start the sim, and launch the two autonomous loops."""
        # Non-RT judge uses the model picked in the UI; the SMO orchestrator is always gpt-5.4-mini.
        non_rt_prompt = compose_system_prompt(None, calendar_enabled=True, forecast_enabled=True)
        memory.begin_episode()
        self.mem_on = memory.enabled
        if self.mem_on:   # Evolve (demo extension): one more read tool, named in the tool list
            non_rt_prompt += "\n  - " + LESSONS_TOOL_DOC
        non_rt = TappedAgent(build_non_rt_agent(resolve_model(self.model_str), system_prompt=non_rt_prompt),
                             self.model_str, note_fn=self.reflex.judge_note)
        self._orchestrator = build_orchestrator_agent(resolve_model(_ORCH_MODEL))
        self.desk = IntentDesk(self._orchestrator, self.orch_settings, self.policy, self.stats)

        # Fresh calendar/ablation gates for this episode (scenario owns its own events).
        sim_host.calendar = []
        sim_host.forecast_enabled = True
        sim_host.calendar_enabled = True

        from app.scenarios import PROVISION_DELAY
        await stop_sim_thread()          # make sure no previous sim is still alive
        sim_host._stop_flag = False
        # free play runs a calm single_storm-shaped start, then swaps in its own calm phase list
        # (the first 20 s of single_storm are the same calm baseline, so nothing differs).
        rt_scenario = "single_storm" if self.scenario in inj.APP_SCENARIOS else self.scenario
        msg = sim_host.start(scenario=rt_scenario, seed=3, rt_factor=self.rt_factor,
                             provision_delay=PROVISION_DELAY)
        traffic = sim_host.sim.cfg.traffic
        if self.scenario in inj.APP_SCENARIOS:
            traffic.phases = inj.APP_SCENARIOS[self.scenario](baseline=traffic.baseline_rate)
            sim_host.calendar = []
            msg = msg.replace("scenario=single_storm", f"scenario={self.scenario}")
        self._base_phases = list(traffic.phases)
        self._baseline_rate = traffic.baseline_rate
        self._scenario_events = event_times(self.scenario, traffic)   # before any injection shifts windows
        self._initial_events = {e.name for e in (sim_host.calendar or [])}
        print(f"[Orchestrator] {msg}")

        async def _watch():
            while not sim_host.is_done:
                await asyncio.sleep(0.5)
            self._stop.set()
            print("[Orchestrator] Episode complete - loops stopping.")
            await asyncio.sleep(0.6)      # let watch_session publish the last decisions first
            try:
                self._evolve()
            except Exception as e:        # the review must never break the demo
                print(f"[Evolve] review failed ({type(e).__name__}: {e})")

        self._tasks = [
            asyncio.create_task(_watch()),
            asyncio.create_task(watch_session(self.stats)),
            asyncio.create_task(self.reflex.run()),
            asyncio.create_task(
                run_control_loop(self.policy, self._stop, self.poll_interval_s, self.stats, None)),
            asyncio.create_task(
                # The loop sleeps in WALL seconds; divide by the speed so the judge looks every
                # assessment_interval_s of SIM time at any speed (the rule baseline does the same).
                run_assessment_loop(non_rt, self.policy, self._stop,
                                    self.assessment_interval_s / max(self.rt_factor, 1e-6),
                                    self.stats, window_s=self.window_s,
                                    model_settings=self.model_settings)),
        ]
        self._t0 = time.monotonic()   # wall clock counts from the agentic start, not baseline compute
        self.started = True

    # ----------------------------------------------------------------- intent
    def accepting_intents(self) -> bool:
        return self.desk is not None and not self._stop.is_set()

    # ----------------------------------------------------------- visitor actions
    def inject(self, kind: str, event_idx: int | None = None) -> dict:
        """Add a visitor-triggered disturbance to the live run (see app/inject.py)."""
        sim = sim_host.sim
        if not self.started or self.is_done or sim is None:
            raise RuntimeError("Start an episode first.")
        t_now = sim.telemetry[-1].t if sim.telemetry else 0.0
        segs, t0, t1, extra = inj.segments_for(kind, t_now, self._baseline_rate, event_idx)
        horizon = sim.cfg.traffic.horizon()
        if t1 > horizon - inj.END_MARGIN:
            raise RuntimeError(f"Too late in the episode for that (it would run to t={t1:.0f}s, "
                               f"the episode ends at t={horizon:.0f}s). Start a new episode — Free play runs 4 minutes.")
        self._segments.extend(segs)
        sim.cfg.traffic.phases = inj.overlay(self._base_phases, self._segments, self._baseline_rate)
        if kind == "event":
            sim_host.calendar.append(ScheduledEvent(t_start=t0, name=extra["label"], severity="high",
                                                    venue=extra["venue"], sold_out=extra["sold_out"]))
        item = {"id": len(self.injections) + 1, "kind": kind, "t_start": round(t0, 1),
                "t_end": round(t1, 1), "t_click": round(t_now, 1), **extra}
        self.injections.append(item)
        if kind == "event":
            what = f"announced '{extra['label']}' at {extra['venue']} for t={t0:.0f}s"
        else:
            what = "launched a botnet attack" if kind == "botnet" else "sent an unannounced flash crowd"
        print(f"[Visitor] {what} (t={t0:.0f}-{t1:.0f}s)")
        # a disturbance hits the network (sim); an announced event also lands on the calendar (MCP)
        bus.emit("visitor", "world", "mcp" if kind == "event" else "sim", label=what, injection=item)
        return item

    async def rebaseline(self, progress=None) -> dict | None:
        """Re-run the baseline arms with the same injections so the comparison stays fair.
        Returns the new baselines, or None if a newer injection superseded this run."""
        self._rebase_gen += 1
        gen, segs = self._rebase_gen, list(self._segments)
        arms = dict((self.baselines or {}).get("arms", {}))
        for key, _ in ARM_ORDER:
            try:
                arms[key] = await asyncio.to_thread(
                    run_one_arm, self.scenario, 3, key, self.assessment_interval_s, segs)
            except Exception as e:
                print(f"[Orchestrator] re-baseline '{key}' failed ({type(e).__name__}: {e})")
            if gen != self._rebase_gen:
                return None
        self.baselines = {"arms": arms, "ghost": GHOST_ARM}
        return self.baselines

    def _injection_view(self) -> list[dict]:
        """Injections for the UI; announced events carry the judge's crowd estimate vs the truth."""
        out = []
        for it in self.injections:
            v = dict(it)
            if it["kind"] == "event":
                est = [tr for tr in self.stats.traces
                       if tr.get("expected_attendance", 0) > 0
                       and abs(float(tr.get("event_time", 0)) - it["t_start"]) <= 15.0]
                if est:
                    v["judge_estimate"] = est[0]["expected_attendance"]
                    v["judge_reasoning"] = est[0].get("attendance_reasoning", "")
                    v["held_reserve"] = est[0].get("held_reserve")
            out.append(v)
        return out

    # ----------------------------------------------------------------- evolve
    def _evolve(self) -> None:
        """Post-episode review -> lessons for later episodes (app/memory.py). Only a COMPLETED
        episode is reviewed (a stopped one is not), and only when memory is on."""
        if not self.mem_on or not memory.enabled:
            return
        sim = sim_host.sim
        if sim is None:
            return
        snap = self.snapshot()
        injected = {it.get("label") for it in self.injections if it["kind"] == "event"}
        operator = {e.name for e in (sim_host.calendar or [])
                    if e.name not in self._initial_events and e.name not in injected}
        res = memory.evolve(scenario=self.scenario, tel=list(sim.telemetry), traffic=sim.cfg.traffic,
                            calendar=list(sim_host.calendar or []), traces=list(self.stats.traces),
                            operator_events=operator, metrics=snap.get("metrics", {}), P=snap.get("P"),
                            directives=self.desk.history if self.desk else [])
        self.evolved = res
        ids = set(res["new"]) | set(res["updated"])
        saved = [l for l in memory.lessons if l["id"] in ids]
        print(f"[Evolve] review: {len(res['new'])} new lesson(s), {len(res['updated'])} updated "
              f"(memory holds {len(memory.lessons)})")
        for l in saved:
            print(f"[Evolve]   #{l['id']} {l['text']}")
        n_new, n_upd = len(res["new"]), len(res["updated"])
        label = (", ".join(x for x in (f"{n_new} new lesson{'s' if n_new != 1 else ''}" if n_new else "",
                                       f"{n_upd} lesson{'s' if n_upd != 1 else ''} updated" if n_upd else "") if x)
                 or "no new lessons")
        bus.emit("evolve", "nonrt", "memory", label=label,
                 lessons=[{"id": l["id"], "kind": l["kind"], "text": l["text"],
                           "new": l["id"] in res["new"]} for l in saved])

    def memory_view(self) -> dict:
        v = memory.view()
        v.update(on_this_episode=self.mem_on, recalled=sorted(memory.recalled),
                 evolved=self.evolved,
                 previous=memory.previous(self.scenario, skip_last=self.evolved is not None))
        return v

    # ------------------------------------------------------------------- stop
    async def stop(self) -> None:
        self._stop.set()
        tasks = list(self._tasks)
        if self._baseline_task is not None:
            tasks.append(self._baseline_task)
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks = []
        if self.desk:
            self.desk.drop_all()
        await stop_sim_thread()

    @property
    def is_done(self) -> bool:
        return self._stop.is_set() or sim_host.is_done

    # -------------------------------------------------------------- snapshot
    def history(self) -> list[dict]:
        """Full telemetry so far, so a window that opens mid-episode can draw the whole timeline."""
        sim = sim_host.sim
        if sim is None:
            return []
        tr = sim.cfg.traffic
        out = []
        for s in list(sim.telemetry):
            b, m = tr.rates_at(s.t)
            out.append({"t": round(s.t, 1), "lam": round(s.lam_current, 1), "benign_rate": round(b, 1),
                        "malicious_rate": round(m, 1), "queue_len": s.queue_len, "c_online": s.c_online,
                        "c_target": s.c_target, "utility": round(utility(s, sim.mu_single, UP), 3)})
        return out

    def snapshot(self) -> dict:
        """One frame of live state for the browser: telemetry + policy + metrics."""
        sim = sim_host.sim
        p = self.policy
        pv = p.snapshot()   # EFFECTIVE view: an operator posture override wins over the judge's V/W
        frame: dict = {
            "running": self.started and not self.is_done,
            "wall_s": round(time.monotonic() - self._t0, 1),
            "scenario": self.scenario,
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
            "stats": {
                "assessments": self.stats.non_rt_assessments,
                "intents_routed": self.stats.intents_routed,
                "near_rt_steps": self.stats.near_rt_steps,
            },
            "directives": self.desk.history[-10:] if self.desk else [],
            "injections": self._injection_view(),
            "reflex": self.reflex.view(),
            "memory": self.memory_view(),
            "calendar": [
                {"t": round(e.t_start, 1), "name": e.name,
                 "committed": round(e.t_start, 1) in sim_host.calendar_committed, **_truth(e.name)}
                for e in (sim_host.calendar or [])
            ],
        }
        if sim is not None and sim.telemetry:
            s = sim.telemetry[-1]
            traffic = sim.cfg.traffic
            benign_rate, malicious_rate = traffic.rates_at(s.t)
            frame["telemetry"] = {
                "t": round(s.t, 1),
                "lam": round(s.lam_current, 1),
                "benign_rate": round(benign_rate, 1),
                "malicious_rate": round(malicious_rate, 1),
                "queue_len": s.queue_len,
                "c_online": s.c_online,
                "c_target": s.c_target,
                "utility": round(utility(s, sim.mu_single, UP), 3),
            }
            st = sim.stats
            # Timeline meta (storm windows + scheduled-event marks), live resilience P, avg capacity.
            storms = traffic.storm_windows()
            frame["meta"] = {
                "storms": [[round(a, 1), round(b, 1)] for a, b in storms],
                "events": list(self._scenario_events)
                          + [it["t_start"] for it in self.injections if it["kind"] == "event"],
                "horizon": round(traffic.horizon(), 1),
            }
            P = None
            if len(sim.telemetry) >= 4:
                try:
                    P = resilience_multi(sim.telemetry, sim.mu_single, UP, storms)["P_episode"]
                except Exception:
                    P = None
            frame["P"] = round(P, 4) if P is not None else None
            servers = avg_servers(sim.telemetry)
            frame["metrics"] = {
                "benign_served": round(benign_success_rate(st), 3),
                "benign_fp": round(benign_false_positive_rate(st), 3),
                "malicious_blocked": round(malicious_blocked_rate(st), 3),
                "malicious_filtered": round(malicious_filtered_rate(st), 3),
                "mal_outcomes": mal_outcomes(st),
                "servers": round(servers, 2),
                "eff": round(resilience_efficiency(P if P is not None else 0.0, servers, 16), 3),
            }

        return frame
