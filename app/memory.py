"""
Cross-episode memory: the EVOLVE stage of the resilience lifecycle (demo extension).

Inside one episode the agents anticipate / absorb / adapt / recover. EVOLVE is what carries
over to the NEXT episode: when an episode completes, a post-episode review (deterministic, no
LLM, so every number is reproducible) turns what happened into short LESSONS, and saves them to
disk. In later episodes the Non-RT judge reads the lessons that match the situation through one
more read-only MCP tool, get_lessons, so the recall is visible as a tool call like the others.

Lesson kinds
  event   per-venue crowd calibration: the judge's attendance estimate vs the crowd implied by
          the load actually MEASURED at the event (peak arrival rate x the system's load-per-person
          law, shared.events.SURGE_DIVISOR). Next time the same event (or venue) is on the
          calendar, the judge sizes the reserve from the measured crowd, not a fresh guess.
  surge   an unscheduled surge, labelled in HINDSIGHT (the review sees which UEs were bots, as an
          operator's post-mortem would) or by the operator's own correction during the episode,
          plus how the response worked (time to confirm, filter strength, users served). Stored
          with its SHAPE (height above rest, rise time), the only label-free signature: in this
          simulator retries-per-attempt depend on capacity, not on bot vs crowd, so they are not
          used. A matching surge lesson is a PRIOR for the judge, never proof.
  record  one row per completed episode (resilience P, users served, filter collateral), so the
          dashboard can show "last run of this story -> this run".

Not part of the paper's evaluated system (like the Near-RT reflex): toggle it in the console;
"Clear memory" restores the paper's memoryless judge.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path

from shared.events import SURGE_DIVISOR
from sim.metrics import resting_lam

MEM_PATH = Path(os.environ.get("RAN_MEMORY_PATH",
                               Path(__file__).resolve().parent.parent / "data" / "memory.json"))
SURGE_MIN = 15.0          # UEs/s above rest that counts as a surge
BOT_SHARE = 0.3           # hindsight: a surge whose new UEs are >=30% bots was an attack
MAX_LESSONS, MAX_RECORDS = 40, 60

LESSONS_TOOL_DOC = (
    "get_lessons — MEMORY from earlier episodes at this site, written by the post-episode Evolve "
    "review: per-venue crowd calibration (an earlier estimate vs the crowd the measured load "
    "implied) and past unscheduled surges with what they turned out to be (attack or legitimate) "
    "and how the response worked. Call it when an event is on the calendar or when load surges. "
    "A lesson is a strong prior, not proof: for a calendar event with a measured crowd, base "
    "expected_attendance on the measured figure; if a surge matches a past ATTACK, confirm and "
    "filter at the strength that worked; if it matches a past LEGITIMATE crowd, do not filter "
    "unless other evidence says attack.")


def _r(x, n=1):
    return round(float(x), n)


def _at(tel, t):
    """Last telemetry sample at/before t (first sample if t precedes it)."""
    best = tel[0]
    for s in tel:
        if s.t <= t:
            best = s
        else:
            break
    return best


# ----------------------------------------------------------------------------- signatures
def shape(tel, t0: float, t1: float, rest: float) -> dict:
    """Label-free shape of a surge in [t0, t1]: height above rest, rise time, duration."""
    win = [s for s in tel if t0 <= s.t <= t1]
    if not win:
        return {}
    peak = max(s.lam_current for s in win)
    above = peak - rest
    rise = next((s.t for s in win if s.lam_current - rest >= 0.9 * above), win[-1].t) - t0
    return {"peak_above_rest": _r(above), "rise_s": _r(max(rise, 0.0)), "duration_s": _r(t1 - t0),
            "onset_t": _r(t0), "rest": _r(rest)}


def current_surge(tel) -> dict | None:
    """The surge in progress right now (online — no labels, no traffic ground truth)."""
    if not tel or len(tel) < 5:
        return None
    rest = resting_lam(tel)
    if tel[-1].lam_current - rest < SURGE_MIN:
        return None
    i = len(tel) - 1
    while i > 0 and tel[i - 1].lam_current - rest >= SURGE_MIN:
        i -= 1
    sig = shape(tel, tel[i].t, tel[-1].t, rest)
    peak_t = max((s for s in tel[i:]), key=lambda s: s.lam_current).t
    sig["still_rising"] = tel[-1].t - peak_t < 3.0
    sig["elapsed_s"] = sig.pop("duration_s")
    return sig


def similarity(cur: dict, past: dict) -> float:
    """0..1 shape match. While a surge is still rising only its ramp RATE is comparable."""
    def rate(s):
        return s["peak_above_rest"] / max(s["rise_s"], 1.0)
    r = math.exp(-abs(math.log(max(rate(cur), 1e-3) / max(rate(past), 1e-3))) / 0.5)
    if cur.get("still_rising"):
        if cur["peak_above_rest"] > 1.3 * past["peak_above_rest"]:   # already far taller
            r *= 0.5
        return round(r, 2)
    h = math.exp(-abs(math.log(max(cur["peak_above_rest"], 1) / max(past["peak_above_rest"], 1))) / 0.35)
    return round(0.5 * r + 0.5 * h, 2)


# ----------------------------------------------------------------------------- store
class Memory:
    def __init__(self, path: Path = MEM_PATH):
        self.path = path
        self._lock = threading.Lock()
        self.enabled = True
        self.lessons: list[dict] = []
        self.records: list[dict] = []
        self._next = 1
        self.recalled: set[int] = set()      # lesson ids read in the CURRENT episode
        self.new: list[int] = []             # ids written by the last Evolve review
        self.updated: list[int] = []
        self.load()

    # persistence ---------------------------------------------------------------
    def load(self) -> None:
        try:
            d = json.loads(self.path.read_text())
            self.enabled = bool(d.get("enabled", True))
            self.lessons, self.records = d.get("lessons", []), d.get("records", [])
            self._next = 1 + max([l["id"] for l in self.lessons] + [0])
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[Evolve] memory file unreadable ({type(e).__name__}) - starting empty")

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"enabled": self.enabled, "lessons": self.lessons,
                                       "records": self.records}, indent=1))
            tmp.replace(self.path)

    def clear(self) -> None:
        self.lessons, self.records, self._next = [], [], 1
        self.recalled, self.new, self.updated = set(), [], []
        self.save()

    def begin_episode(self) -> None:
        self.recalled, self.new, self.updated = set(), [], []

    def _add_or_update(self, lesson: dict, match) -> int:
        old = next((l for l in self.lessons if match(l)), None)
        if old:
            seen = old.get("seen", 1) + 1
            old.update(lesson, id=old["id"], seen=seen, created=old.get("created"), recalled=old.get("recalled", 0))
            self.updated.append(old["id"])
            return old["id"]
        lesson.update(id=self._next, seen=1, recalled=0, created=time.strftime("%Y-%m-%d %H:%M"))
        self._next += 1
        self.lessons.append(lesson)
        self.new.append(lesson["id"])
        self.lessons = self.lessons[-MAX_LESSONS:]
        return lesson["id"]

    # recall (the get_lessons tool) -------------------------------------------------
    def recall(self, tel, calendar, t_now: float) -> dict:
        if not self.enabled:
            return {"disabled": "memory is switched off at this site"}
        out = []
        for ev in calendar or []:
            same = [l for l in self.lessons if l["kind"] == "event" and l["name"] == ev.name]
            venue = [l for l in self.lessons if l["kind"] == "event" and l["name"] != ev.name
                     and getattr(ev, "venue", None) and l.get("venue") == ev.venue]
            for l in same:
                out.append((1.0, "same event", l))
            for l in venue[-2:]:
                out.append((0.6, f"same venue as '{ev.name}'", l))
        cur = current_surge(tel)
        if cur and cur["elapsed_s"] >= 4.0:    # the first seconds of any surge look alike: no shape match yet
            scored = sorted(((similarity(cur, l["shape"]), l) for l in self.lessons
                             if l["kind"] == "surge"), key=lambda x: -x[0])
            for sc, l in scored[:3]:
                if sc >= 0.4:
                    out.append((sc, "surge shape", l))
        seen, lessons = set(), []
        for sc, why, l in sorted(out, key=lambda x: -x[0]):
            if l["id"] in seen:
                continue
            seen.add(l["id"])
            lessons.append({"id": l["id"], "kind": l["kind"], "verdict": l.get("verdict"), "match": why, "similarity": sc,
                            "lesson": l["text"], "seen_in_episodes": l.get("seen", 1)})
        for x in lessons:
            if x["id"] not in self.recalled:
                self.recalled.add(x["id"])
                for l in self.lessons:
                    if l["id"] == x["id"]:
                        l["recalled"] = l.get("recalled", 0) + 1
        res = {"t_now": _r(t_now), "lessons": lessons[:5],
               "memory_size": len(self.lessons)}
        if cur:
            res["current_surge"] = {k: cur[k] for k in ("peak_above_rest", "rise_s", "elapsed_s", "still_rising")}
        if not lessons:
            res["note"] = "no lesson matches the current situation" if self.lessons else "memory is empty (first episode at this site)"
        return res

    # evolve (post-episode review) ------------------------------------------------------
    def evolve(self, *, scenario: str, tel, traffic, calendar, traces, operator_events: set,
               metrics: dict, P: float | None, directives: list) -> dict:
        """Write lessons from one completed episode. Returns {new, updated, record}."""
        if not tel or len(tel) < 10:
            return {"new": [], "updated": [], "record": None}
        rest = resting_lam(tel)
        storm_traces = [t for t in traces if t.get("storm_active")]
        cal = list(calendar or [])
        explained = set()

        # 1. event calibration — every calendar event with an estimate
        for ev in cal:
            if ev.name in operator_events:
                continue
            est = next((t for t in traces if t.get("expected_attendance", 0) > 0
                        and abs(float(t.get("held_event_time") or t.get("event_time") or 0) - ev.t_start) <= 15), None)
            win = [s for s in tel if ev.t_start - 2 <= s.t <= ev.t_start + 30]
            if not win:
                continue
            peak = max(s.lam_current for s in win)
            measured = int(round(peak * SURGE_DIVISOR, -2))
            explained.add(round(ev.t_start))
            e_att = int(est["expected_attendance"]) if est else None
            err = (e_att - measured) / measured if (e_att and measured) else None
            if e_att:
                adj = ("about right" if abs(err) < 0.08 else
                       f"{'too high' if err > 0 else 'too low'} by {abs(err) * 100:.0f}%")
                text = (f"'{ev.name}' at {getattr(ev, 'venue', '?')}: you estimated {e_att:,} people; "
                        f"the measured load (peak {peak:.0f} UEs/s) implied about {measured:,} — the estimate was {adj}. "
                        f"Use ~{measured:,} for this event.")
            else:
                text = (f"'{ev.name}' at {getattr(ev, 'venue', '?')}: the measured load (peak {peak:.0f} UEs/s) "
                        f"implied about {measured:,} people.")
            self._add_or_update({"kind": "event", "name": ev.name, "venue": getattr(ev, "venue", None),
                                 "sold_out": getattr(ev, "sold_out", None), "estimate": e_att,
                                 "measured": measured, "err": _r(err, 3) if err is not None else None,
                                 "text": text, "scenario": scenario},
                                lambda l, n=ev.name: l["kind"] == "event" and l["name"] == n)

        # 2. unscheduled surges, labelled in hindsight (+ operator corrections)
        for (a, b) in traffic.storm_windows():
            if any(a - 10 <= t <= a + 15 for t in explained):
                continue                                            # a calendar event: handled above
            sh = shape(tel, a, b, rest)
            if not sh:
                continue
            s0, s1 = _at(tel, a), _at(tel, b)
            new_ue = (s1.benign_arrivals - s0.benign_arrivals) + (s1.malicious_arrivals - s0.malicious_arrivals)
            bots = s1.malicious_arrivals - s0.malicious_arrivals
            share = bots / new_ue if new_ue else 0.0
            ben_served = ((s1.benign_completed - s0.benign_completed) / max(s1.benign_arrivals - s0.benign_arrivals, 1))
            filt = (s1.malicious_dropped - s0.malicious_dropped) / bots if bots else None
            in_win = [t for t in traces if a <= float(t.get("t", -1)) <= b + 8]
            first_storm = next((t for t in in_win if t.get("storm_active")), None)
            op = next((n for n in operator_events
                       if any(abs(e.t_start - a) <= 20 for e in cal if e.name == n)), None)
            attack = share >= BOT_SHARE
            label = "an ATTACK" if attack else "a LEGITIMATE crowd"
            prior = next((l for l in self.lessons if l["kind"] == "surge" and (l["verdict"] == "attack") == attack
                          and similarity(dict(sh), l["shape"]) >= 0.75), None)
            op = op or (prior or {}).get("operator")     # keep who first labelled it across updates
            how = f"hindsight: {share * 100:.0f}% of new UEs were bots"
            if op and not attack:
                how = f"first labelled by the operator as '{op}'; " + how
            desc = (f"An unscheduled surge rose +{sh['peak_above_rest']:.0f} UEs/s above rest in "
                    f"{sh['rise_s']:.0f} s (onset t={a:.0f} s, lasted {sh['duration_s']:.0f} s) and was {label} ({how}).")
            if attack:
                drops = [float(t.get("malicious_drop_prob", 0)) for t in in_win if t.get("storm_active")]
                lag = (float(first_storm["t"]) - a) if first_storm else None
                resp = (f" The judge first confirmed it {lag:.0f} s after onset" if lag is not None else " The judge never confirmed it")
                if drops:
                    resp += f"; a drop of {max(drops):.2f} filtered {(filt or 0) * 100:.0f}% of the bots"
                resp += f", {ben_served * 100:.0f}% of legitimate users in the surge were served."
                advice = " Next time this shape appears: confirm on the first look and filter at that strength."
            else:
                wrong = [t for t in in_win if t.get("storm_active")]
                release = next((t for t in in_win if wrong and not t.get("storm_active")
                                and float(t["t"]) > float(wrong[0]["t"])), None)
                if wrong:
                    resp = (f" The filter was wrongly kept ON (first judged a storm at t={float(wrong[0]['t']):.0f} s"
                            + (f", released at t={float(release['t']):.0f} s" if release else ", never released") + ")")
                else:
                    resp = " The judge correctly left the filter off"
                resp += f"; {ben_served * 100:.0f}% of legitimate users in the surge were served."
                advice = (" Next time a surge of this shape appears with nothing on the calendar: do not filter it "
                          "unless other evidence says attack; protect service (raise V).")
            self._add_or_update(
                {"kind": "surge", "verdict": "attack" if attack else "legitimate", "shape": sh,
                 "bot_share": _r(share, 2), "operator": op, "served": _r(ben_served, 3),
                 "filtered": _r(filt, 3) if filt is not None else None,
                 "text": desc + resp + advice, "scenario": scenario},
                lambda l, sh=sh, att=attack: (l["kind"] == "surge" and (l["verdict"] == "attack") == att
                                              and similarity(dict(sh), l["shape"]) >= 0.75))

        # 3. the episode record
        ests = [l for l in self.lessons if l["kind"] == "event" and l["id"] in (self.new + self.updated)
                and l.get("err") is not None]
        rec = {"scenario": scenario, "time": time.strftime("%Y-%m-%d %H:%M"), "P": P,
               "benign": metrics.get("benign_served"), "fp": metrics.get("benign_fp"),
               "filtered": metrics.get("malicious_filtered"), "servers": metrics.get("servers"),
               "est_err": (max(abs(l["err"]) for l in ests) if ests else None),
               "recalled": len(self.recalled), "decisions": len(traces),
               "directives": sum(1 for d in directives if d.get("status") == "applied")}
        self.records = (self.records + [rec])[-MAX_RECORDS:]
        self.save()
        return {"new": list(self.new), "updated": list(self.updated), "record": rec}

    # views -------------------------------------------------------------------------
    def previous(self, scenario: str, skip_last: bool) -> dict | None:
        recs = [r for r in self.records if r["scenario"] == scenario]
        if skip_last:
            recs = recs[:-1]
        return recs[-1] if recs else None

    def view(self) -> dict:
        def title(l):
            if l["kind"] == "event":
                return f"{l['name']} — ~{l['measured']:,} people"
            return f"{'Attack' if l['verdict'] == 'attack' else 'Legitimate crowd'}: +{l['shape']['peak_above_rest']:.0f} UEs/s in {l['shape']['rise_s']:.0f} s"
        return {"enabled": self.enabled, "n": len(self.lessons), "episodes": len(self.records),
                "lessons": [{"id": l["id"], "kind": l["kind"], "title": title(l), "text": l["text"],
                             "seen": l.get("seen", 1), "recalled": l.get("recalled", 0),
                             "verdict": l.get("verdict")} for l in reversed(self.lessons)][:20]}


memory = Memory()


# ----------------------------------------------------------------------------- MCP tool
_tool_installed = False


def install_lessons_tool() -> None:
    """Register get_lessons on the framework's MCP server from the app (framework untouched)."""
    global _tool_installed
    if _tool_installed:
        return
    from mcp_server.server import mcp
    from runtime import host as sim_host

    @mcp.tool()
    def get_lessons() -> dict:
        """MEMORY from earlier episodes at this site (the post-episode Evolve review).

        Returns the lessons that match NOW: crowd calibration for events on the calendar
        (an earlier estimate vs the crowd the measured load implied) and past unscheduled surges
        whose shape matches the current one, with what they turned out to be (attack or
        legitimate, in hindsight) and how the response worked. A lesson is a strong prior, not
        proof. Empty on a site's first episode."""
        sim = sim_host.sim
        tel = list(sim.telemetry) if sim is not None else []
        t_now = tel[-1].t if tel else 0.0
        return memory.recall(tel, sim_host.calendar, t_now)

    from fastmcp.server.middleware import Middleware

    class _MemoryGate(Middleware):
        """Memory switched off -> the judge never sees get_lessons (same idea as the framework's
        ablation gate), so a memory-off run is exactly the paper's memoryless judge."""
        async def on_list_tools(self, context, call_next):
            tools = await call_next(context)
            return [t for t in tools if t.name != "get_lessons" or memory.enabled]

    mcp.add_middleware(_MemoryGate())
    _tool_installed = True
