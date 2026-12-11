"""
Near-RT reflex — a demo extension (not part of the evaluated framework; toggle in the console).

Problem it addresses: the malicious-UE filter waits for the LLM judge to say "storm", so the start
of a botnet is met an assessment or two late. The rule-based baseline reacts at once because it is a
fixed threshold, but it is calendar-blind and filters every surge, legitimate event crowds included.

The reflex keeps both properties:
  1. FAST     every tick it runs the SAME elevated-load test as the rule-based arm
              (RuleBasedController.assess). If load is elevated and the judge has not called a storm,
              it engages the filter immediately at the rule's drop strength and adds the rule's capacity
              headroom (Lyapunov V grows with severity). No LLM involved.
  2. CONTEXT  it stays out of a surge a scheduled calendar event explains (which the rule cannot).
  3. JUDGE OVERRULES  the judge's next FRESH verdict (an assessment that started after the reflex
              fired) confirms or releases it. After that the judge owns the filter, and the reflex
              re-arms only once load is calm again, so it never fights the judge.

It acts through the shared policy (storm_active + malicious_drop_prob), the same blackboard the judge
writes and the Near-RT fast loop reads, so actuation still goes through the framework's own clamps
(apply_decision). The framework itself is not modified.

States: armed -> engaged -> judge -> (calm for REARM_CALM_S) -> armed
"""
from __future__ import annotations

import asyncio
import contextlib

from agents.rule_based_controller import RuleBasedController
from runtime import host as sim_host, UP

from app.events import bus

EVENT_PRE_S = 10.0     # a surge starting this long BEFORE a calendar event counts as that event
EVENT_POST_S = 45.0    # ... and up to this long after its start (event surges last 25-30 s)
REARM_CALM_S = 5.0     # sim seconds of calm load before the reflex re-arms after a storm
MIN_SAMPLES = 6        # telemetry samples needed before the rule test is meaningful


class NearRTReflex:
    def __init__(self, policy, stats, enabled: bool = True, rt_factor: float = 1.0, period_s: float = 0.5):
        self.policy = policy
        self.stats = stats
        self.enabled = enabled
        self.rt_factor = rt_factor
        self.period_s = period_s
        self.state = "armed"
        self.engagements = 0
        self.last: dict | None = None          # last engagement (for the UI)
        self._rule = RuleBasedController(util_p=UP)
        self._engaged_t = 0.0
        self._engaged_drop = 0.0
        self._n_traces = 0
        self._calm_since: float | None = None

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _explained(t: float) -> str | None:
        """Name of a calendar event that explains a surge at sim time t, else None."""
        for e in (sim_host.calendar or []):
            if e.t_start - EVENT_PRE_S <= t <= e.t_start + EVENT_POST_S:
                return e.name
        return None

    def _fresh_verdict(self) -> dict | None:
        """First judge trace whose assessment STARTED after the reflex engaged (not a stale one)."""
        traces = self.stats.traces
        for tr in traces[self._n_traces:]:
            started = float(tr.get("t", 0.0)) - float(tr.get("latency_s", 0.0)) * self.rt_factor
            if started >= self._engaged_t:
                return tr
        return None

    def judge_note(self) -> str | None:
        """Appended to the judge's prompt while the reflex holds the filter, so the judge knows the
        current 'storm_active=True' is a context-free threshold guess, not its own verdict."""
        if self.state != "engaged":
            return None
        return ("NOTE: the malicious-UE filter is currently ON because the Near-RT reflex - a fast "
                "load-threshold rule with no context - engaged it at t=%.0fs. It is a provisional guess, "
                "not your verdict. Judge storm-vs-legitimate-load independently from the telemetry, "
                "tools and calendar; set storm_active=false if this load is not an attack." % self._engaged_t)

    def view(self) -> dict:
        return {"enabled": self.enabled, "state": self.state if self.enabled else "off",
                "engagements": self.engagements, "last": self.last}

    # -------------------------------------------------------------- one tick
    def tick(self) -> None:
        sim = sim_host.sim
        if sim is None or len(sim.telemetry) < MIN_SAMPLES:
            return
        tel = sim.telemetry
        t = tel[-1].t
        elevated, drop, v_head = self._rule.assess(tel, sim.mu_single)   # the rule arm's own test

        if self.state == "armed":
            if self.policy.storm_active:
                # the judge called this storm itself: it owns the filter (and its release)
                self.state, self._calm_since = "judge", None
                return
            if not (self.enabled and elevated):
                return
            why = self._explained(t)
            if why:
                return   # a scheduled event explains it: leave it to the judge (it pre-provisions)
            # filter + the rule's capacity headroom (V grows with severity); other slow knobs untouched
            self.policy.update(storm_active=True, malicious_drop_prob=drop, lyapunov_V=v_head, tighten=True)
            self.state, self._engaged_t, self._engaged_drop = "engaged", t, drop
            self._n_traces = len(self.stats.traces)
            self.engagements += 1
            lam = tel[-1].lam_current
            self.last = {"t": round(t, 1), "drop": round(drop, 2), "lam": round(lam), "outcome": "pending"}
            msg = f"reflex: filter ON (drop {drop:.2f}) - load {lam:.0f} UEs/s, unexplained by the calendar"
            print(f"[Near-RT] {msg}")
            bus.emit("reflex", "nearrt", "sim", label=f"reflex filter ON, drop {drop:.2f}",
                     drop=round(drop, 2), lam=round(lam))
            return

        if self.state == "engaged":
            tr = self._fresh_verdict()
            if tr is None:
                # Until the judge speaks the reflex holds the filter: escalate with the rule's own
                # strength as the attack grows (never weaken it), and re-assert it if a stale,
                # pre-engagement verdict switched it off.
                if elevated and drop > self._engaged_drop + 1e-9:
                    self._engaged_drop = drop
                    if v_head > self.policy.lyapunov_V:
                        self.policy.update(storm_active=True, malicious_drop_prob=drop, lyapunov_V=v_head, tighten=True)
                    if self.last:
                        self.last["drop"] = round(drop, 2)
                    bus.emit("reflex", "nearrt", "sim", label=f"reflex escalates, drop {drop:.2f}",
                             drop=round(drop, 2), lam=round(tel[-1].lam_current))
                if (not self.policy.storm_active
                        or abs(self.policy.malicious_drop_prob - self._engaged_drop) > 1e-9):
                    self.policy.update(storm_active=True, malicious_drop_prob=self._engaged_drop)
                return
            confirmed = bool(tr.get("storm_active"))
            self.state = "judge"
            self._calm_since = None
            if self.last:
                self.last["outcome"] = "confirmed" if confirmed else "released"
            verdict = (f"judge confirmed storm (drop {float(tr.get('malicious_drop_prob', 0)):.2f})"
                       if confirmed else "judge released the filter")
            print(f"[Near-RT] reflex: {verdict} at t={t:.0f}s")
            bus.emit("reflex_review", "nonrt", "nearrt", label=verdict, confirmed=confirmed,
                     assessment=tr.get("assessment"))
            return

        # state == "judge": the judge owns the filter until load is calm again
        if elevated:
            self._calm_since = None
        else:
            self._calm_since = self._calm_since if self._calm_since is not None else t
            if t - self._calm_since >= REARM_CALM_S:
                self.state = "armed"

    async def run(self) -> None:
        while True:
            with contextlib.suppress(Exception):
                self.tick()
            await asyncio.sleep(self.period_s)
