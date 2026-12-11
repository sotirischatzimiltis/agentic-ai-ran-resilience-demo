"""
Structured agent-event stream for the dashboard (architecture panel, decision cards, chart markers).

The framework is never modified. Events are captured from the outside:

  - ToolTapMiddleware   a FastMCP middleware added to the in-process MCP server; records every
                        tool the Non-RT judge calls (name, latency, a one-line result summary).
  - TappedAgent         a thin proxy around the judge Agent; marks when an assessment starts,
                        finishes or fails (run_assessment_loop only ever calls agent.run).
  - watch_session()     a per-session task that diffs stats.traces (the judge's structured
                        decisions) and the sim actuators (c_target, malicious_drop_prob).
  - app.session         emits operator-intent / orchestrator-directive events directly.

Every event has a `src` and optional `dst` tier so the UI can draw it as an arrow:
    operator, orchestrator, nonrt, mcp, nearrt, sim
Clients read the stream with a cursor (bus.since(cursor)), like the log feed, so a window that
joins mid-episode (e.g. the audience monitor) still receives the whole episode so far.

Hub keeps every connected websocket so session-level messages (started, stopped, directives,
errors) reach all windows, not only the one that sent the command (two-monitor setup).
"""
from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections import deque
from typing import Any

from fastmcp.server.middleware import Middleware

from runtime import host as sim_host

_MAX = 2000


def sim_t() -> float | None:
    sim = sim_host.sim
    if sim is not None and sim.telemetry:
        return round(sim.telemetry[-1].t, 1)
    return None


# ----------------------------------------------------------------------------- event bus
class EventBus:
    def __init__(self):
        self._lock = threading.Lock()
        self._events: deque[dict] = deque(maxlen=_MAX)
        self._seq = 0
        self.episode = 0

    def reset(self) -> None:
        """New episode: drop the old events (seq keeps counting so cursors stay valid)."""
        with self._lock:
            self._events.clear()
            self.episode += 1
        self.emit("episode", "sys", label="episode start")

    def emit(self, kind: str, src: str, dst: str | None = None, label: str = "", **data: Any) -> dict:
        with self._lock:
            self._seq += 1
            ev = {"seq": self._seq, "ep": self.episode, "ts": round(time.time(), 3), "t": sim_t(),
                  "kind": kind, "src": src, "dst": dst, "label": label, "data": data}
            self._events.append(ev)
        return ev

    def replay(self, ev: dict) -> None:
        """Re-insert a RECORDED event (offline replay): new seq/episode, original sim time kept."""
        with self._lock:
            self._seq += 1
            self._events.append({**ev, "seq": self._seq, "ep": self.episode, "ts": round(time.time(), 3)})

    def since(self, cursor: int) -> tuple[int, list[dict]]:
        with self._lock:
            new = [e for e in self._events if e["seq"] > cursor]
        if not new:
            return cursor, []
        return new[-1]["seq"], new


bus = EventBus()


# ----------------------------------------------------------------------------- websocket hub
class Hub:
    def __init__(self):
        self.clients: set = set()

    def add(self, sock) -> None:
        self.clients.add(sock)

    def discard(self, sock) -> None:
        self.clients.discard(sock)

    async def broadcast(self, msg: dict) -> None:
        dead = []
        for s in list(self.clients):
            try:
                await s.send_json(msg)
            except Exception:
                dead.append(s)
        for s in dead:
            self.clients.discard(s)


hub = Hub()


# ----------------------------------------------------------------------------- MCP tool tap
def _summarize_tool(name: str, payload: Any) -> str:
    """One short line describing what the tool returned, for the arrow label / decision card."""
    if not isinstance(payload, dict):
        return ""
    if "error" in payload or "disabled" in payload:
        return str(payload.get("error") or payload.get("disabled"))[:80]
    if name == "get_episode_stats":
        return (f"absorption {payload.get('absorption')}, "
                f"benign ok {payload.get('benign_success_rate')}, "
                f"mal blocked {payload.get('malicious_blocked_rate')}")
    if name == "get_forecast":
        return str(payload.get("headline") or payload.get("summary", ""))[:160]
    if name == "get_lessons":
        ls = payload.get("lessons") or []
        if not ls:
            return str(payload.get("note", "no matching lesson"))[:100]
        tags = ",".join(str(x.get("verdict") or x.get("kind")) for x in ls)
        return f"{len(ls)} lesson(s) ({tags}) — " + str(ls[0].get("lesson", ""))[:150]
    if name == "get_calendar":
        cal = payload.get("calendar")
        if isinstance(cal, str):
            return cal.splitlines()[0][:140] if cal.strip() else "no events"
        if isinstance(cal, list):
            return f"{len(cal)} event(s)"
    return ""


def _payload(result: Any) -> Any:
    for attr in ("structured_content", "structuredContent"):
        v = getattr(result, attr, None)
        if isinstance(v, dict):
            return v.get("result", v) if set(v) == {"result"} else v
    return None


class ToolTapMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        name = context.message.name
        t0 = time.monotonic()
        try:
            result = await call_next(context)
        except Exception as e:
            bus.emit("tool_call", "nonrt", "mcp", label=name, ok=False,
                     latency_ms=round((time.monotonic() - t0) * 1000), summary=f"{type(e).__name__}")
            raise
        summary = ""
        with contextlib.suppress(Exception):
            summary = _summarize_tool(name, _payload(result))
        bus.emit("tool_call", "nonrt", "mcp", label=name, ok=True,
                 latency_ms=round((time.monotonic() - t0) * 1000), summary=summary)
        return result


_tap_installed = False


def install_tool_tap() -> None:
    global _tap_installed
    if _tap_installed:
        return
    from mcp_server.server import mcp
    mcp.add_middleware(ToolTapMiddleware())
    _tap_installed = True


# ----------------------------------------------------------------------------- judge proxy
class TappedAgent:
    """Delegates everything to the wrapped pydantic-ai Agent; brackets each run() with events."""

    def __init__(self, agent, model: str, note_fn=None):
        self._agent = agent
        self._model = model
        self._n = 0
        self._note_fn = note_fn      # optional extra context appended to the judge's prompt

    def __getattr__(self, name):
        return getattr(self._agent, name)

    async def run(self, *args, **kwargs):
        self._n += 1
        n = self._n
        bus.emit("assess_start", "nonrt", None, label=f"assessment #{n}", n=n, model=self._model)
        t0 = time.monotonic()
        note = None
        if self._note_fn is not None:
            with contextlib.suppress(Exception):
                note = self._note_fn()
        if note and args and isinstance(args[0], str):
            args = (args[0] + "\n" + note,) + tuple(args[1:])
        try:
            return await self._agent.run(*args, **kwargs)
        except Exception as e:
            bus.emit("assess_error", "nonrt", None, label=f"assessment #{n} failed", n=n,
                     error=f"{type(e).__name__}: {e}"[:200],
                     latency_s=round(time.monotonic() - t0, 2))
            raise


# ----------------------------------------------------------------------------- session watcher
async def watch_session(stats, period: float = 0.5) -> None:
    """Turn new judge traces into `decision` events and actuator changes into `actuation` events.

    Runs until cancelled (session.stop()), so the judge's final post-episode assessment is caught."""
    n_traces = len(stats.traces)
    last_c = last_drop = None
    while True:
        with contextlib.suppress(Exception):
            traces = stats.traces
            while n_traces < len(traces):
                tr = dict(traces[n_traces])
                n_traces += 1
                verdict = "storm" if tr.get("storm_active") else "clear"
                bus.emit("decision", "nonrt", "nearrt",
                         label=f"#{tr.get('assessment')} {verdict}"
                               + (f", drop {tr.get('malicious_drop_prob', 0):.2f}" if tr.get("storm_active") else ""),
                         trace=tr)
            sim = sim_host.sim
            if sim is not None:
                c, drop = int(sim.c_target), round(float(sim.malicious_drop_prob), 2)
                if last_c is not None and (c != last_c or drop != last_drop):
                    parts = []
                    if c != last_c:
                        parts.append(f"servers {last_c}→{c}")
                    if drop != last_drop:
                        parts.append(f"drop {last_drop:.2f}→{drop:.2f}")
                    bus.emit("actuation", "nearrt", "sim", label=", ".join(parts),
                             c_from=last_c, c_to=c, drop_from=last_drop, drop_to=drop)
                last_c, last_drop = c, drop
        await asyncio.sleep(period)
