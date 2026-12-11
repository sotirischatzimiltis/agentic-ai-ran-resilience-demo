"""
FastAPI web dashboard for the AI-for-RAN resilience framework.

One process runs three things in the same asyncio loop:
  - the FastMCP tool server (the judge's read-only state/forecast/calendar tools),
  - a live agentic episode (orchestrator + Non-RT judge + Near-RT fast loop + sim),
  - this web app, which streams telemetry + the judge's verdict to the browser and
    routes operator intents the user types in.

The framework is vendored under ./framework (PYTHONPATH -> /app/framework) and
nothing in it is modified. The OpenRouter API key is supplied by whoever runs the app, either as
an environment variable or typed into the dashboard (a password field; it is never
logged nor sent back to any client).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import logtap
from app.events import bus, hub, install_tool_tap
from app.memory import memory, install_lessons_tool
from app.forecaster.tool import forecaster, install_forecast_tool
from app import replay
from app.inject import portfolio
from app.session import EpisodeSession, SCENARIOS
from app.manual import ManualSession

logtap.install()  # tap stdout before any framework narration happens
# The MCP client closes its SSE stream after every judge run; the server logs that benign
# disconnect as an ERROR traceback. Silence it so the booth terminal stays readable.
logging.getLogger("mcp.server.streamable_http").setLevel(logging.CRITICAL)

_STATIC = Path(__file__).parent / "static"

# Judge/orchestrator model options offered in the dashboard (capable -> small). All run through
# OpenRouter. Edit this one list to change the menu; verify each slug is on your OpenRouter account.
MODELS = [
    {"label": "Gemini 3.1 Flash Lite · fast (default)", "value": "openrouter:google/gemini-3.1-flash-lite"},
    {"label": "GPT-5.4 Mini · reasoning ON (ceiling)",  "value": "openrouter:openai/gpt-5.4-mini"},
    {"label": "GPT-5.4 Mini · reasoning OFF", "value": "openrouter:openai/gpt-5.4-mini::reasoning=off"},
    {"label": "Claude Haiku 4.5 · small",   "value": "openrouter:anthropic/claude-haiku-4.5"},
    {"label": "GPT-4o Mini · small",        "value": "openrouter:openai/gpt-4o-mini"},
    {"label": "Llama 3.1 8B · tiny",        "value": "openrouter:meta-llama/llama-3.1-8b-instruct"},
]
_DEFAULT_MODEL = os.environ.get("DASHBOARD_MODEL", MODELS[0]["value"])

# Demo presets: each is a scenario, optionally with a scripted operator intent auto-injected a few
# seconds in (intent_at, wall-seconds after the agentic run starts). "reactive" = no operator; the
# "+ operator" twin sends an intent so the demonstrator can compare with/without the SMO tier. All
# run the live agentic loop (judge + fast loop) at the selected speed.
PRESETS = [
    # --- the four booth stories (each has captions on the audience view + a presenter script) ---
    {"id": "botnet", "group": "story", "story": "botnet", "scenario": "llm_compare", "intent": None,
     "label": "★ Botnet attack + stadium event",
     "subtitle": "Reflex filters the botnet in about a second; the judge reads the calendar and books servers for the crowd."},
    {"id": "event", "group": "story", "story": "event", "scenario": "event_heavy", "intent": None,
     "label": "Scheduled stadium event",
     "subtitle": "The judge estimates the crowd from the event name alone and provisions before it arrives."},
    {"id": "crowd", "group": "story", "story": "crowd", "scenario": "crowd_story", "intent": None,
     "label": "Unannounced crowd — operator in the loop",
     "subtitle": "No calendar entry: the system mistakes a legitimate crowd for an attack until the operator steps in."},
    {"id": "free", "group": "story", "story": "free", "scenario": "free_play", "intent": None,
     "label": "Free play — visitors trigger events",
     "subtitle": "A calm 4-minute network. Launch a botnet, a flash crowd or announce a real event."},
    # --- more scenarios ---
    {"id": "ramp", "group": "more", "scenario": "single_ramp", "intent": None, "label": "Benign surge (ramp)",
     "subtitle": "A gradual, legitimate surge with no calendar entry."},
    {"id": "step", "group": "more", "scenario": "single_storm", "intent": None, "label": "Benign surge (step)",
     "subtitle": "A sudden, short legitimate surge with no calendar entry."},
    {"id": "multi", "group": "more", "scenario": "multi_storm_ramp", "intent": None, "label": "Multi-storm",
     "subtitle": "Three ramped surges with a malicious share."},
]

# Near-RT reflex (demo extension, app/reflex.py): on by default; the console toggle sets it for the
# running session and for every episode started after.
_reflex_on = True

# The single live session (single-user dashboard).
_session: EpisodeSession | None = None
_session_lock = asyncio.Lock()


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI):
    # Start the MCP tool server the judge connects to (same host/port the framework expects).
    from mcp_server.server import mcp, MCP_HOST, MCP_PORT
    install_tool_tap()   # record every judge tool call as a structured event (app-side middleware)
    install_lessons_tool()   # Evolve: cross-episode memory as one more read-only MCP tool
    install_forecast_tool()  # judge's get_forecast -> learned quantile model (rule arm keeps linear)
    task = asyncio.create_task(
        mcp.run_http_async(host=MCP_HOST, port=MCP_PORT, show_banner=False, log_level="warning"))
    await asyncio.sleep(1.5)
    print(f"[Near-RT] MCP tool server up on {MCP_HOST}:{MCP_PORT}")
    try:
        yield
    finally:
        logging.getLogger("uvicorn.error").setLevel(logging.CRITICAL)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="AI-for-RAN Resilience Dashboard", lifespan=_lifespan)

# every session-level broadcast also goes to the replay recorder (when a recording is armed)
_hub_broadcast = hub.broadcast


async def _broadcast_and_record(msg: dict) -> None:
    replay.recorder.on_broadcast(msg)
    await _hub_broadcast(msg)


hub.broadcast = _broadcast_and_record


@app.get("/")
async def index():
    return FileResponse(_STATIC / "index.html")      # launcher: opens the two windows


# Two-monitor setup: the same page in two roles, both on the same live session.
#   /view    audience monitor (no controls)      /console  presenter + visitor controls
@app.get("/view")
async def view_page():
    return FileResponse(_STATIC / "view.html")


@app.get("/console")
async def console_page():
    return FileResponse(_STATIC / "console.html")


@app.get("/api/config")
async def config():
    """Non-sensitive bootstrap info for the UI. Never returns the key itself."""
    return {
        "presets": PRESETS,
        "models": MODELS,
        "default_model": _DEFAULT_MODEL,
        "key_from_env": bool(os.environ.get("OPENROUTER_API_KEY")),
    }


def _build_session(cfg: dict) -> EpisodeSession:
    # The OpenRouter key comes only from the environment (.env / shell) — never from the UI.
    return EpisodeSession(
        model_str=cfg.get("model") or _DEFAULT_MODEL,
        scenario=cfg.get("scenario") or "single_storm",
        rt_factor=float(cfg.get("rt_factor", 1.0)),
        assessment_interval_s=float(cfg.get("assessment_interval_s", 8.0)),
        poll_interval_s=1.0,
        window_s=float(cfg.get("window_s", 30.0)),
        reflex=_reflex_on,
    )


async def _propose(session, text: str, auto_approve: bool, sock) -> None:
    """Ground an operator intent; broadcast the proposal, and apply it at once if auto-approved."""
    await hub.broadcast({"type": "intent_pending", "intent": text})
    try:
        d = await session.desk.propose(text, review=not auto_approve)
        await hub.broadcast({"type": "directive_proposed", "directive": d})
        if auto_approve and session is _session:
            d = session.desk.approve(d["id"])
            if d is not None:
                await hub.broadcast({"type": "intent_result", "directive": d})
    except Exception as e:
        with contextlib.suppress(Exception):
            await sock.send_json({"type": "error", "message": f"intent failed: {type(e).__name__}: {e}"})


async def _rebaseline(session) -> None:
    """Recompute the baseline arms with the visitor's injection and push them to every window."""
    try:
        b = await session.rebaseline()
        if b is not None and session is _session:
            await hub.broadcast({"type": "baselines_updated", "baselines": b})
    except Exception as e:
        print(f"[Orchestrator] re-baseline failed: {type(e).__name__}: {e}")


@app.websocket("/ws")
async def ws(sock: WebSocket):
    global _session, _reflex_on
    await sock.accept()
    hub.add(sock)
    await sock.send_json({"type": "scenarios", "presets": PRESETS, "models": MODELS, "portfolio": portfolio(),
                          "reflex": _reflex_on, "memory": memory.view(),
                          "forecaster": forecaster.view(), "recordings": replay.catalog(PRESETS),
                          "default_model": _DEFAULT_MODEL,
                          "key_from_env": bool(os.environ.get("OPENROUTER_API_KEY"))})
    cursor = 0
    ev_cursor = 0

    async def _pusher():
        nonlocal cursor, ev_cursor
        cur = None
        base_sent = False
        while True:
            await asyncio.sleep(0.25)
            if _session is None:
                continue
            if _session is not cur:          # new episode -> (re)send the baselines for this socket
                cur, base_sent = _session, False
            cursor, lines = logtap.feed_since(cursor)
            ev_cursor, events = bus.since(ev_cursor)
            frame = {"type": "snapshot", **_session.snapshot(), "feed": lines, "events": events}
            if not base_sent:
                # first frame of this episode for this window: send the history + baselines once
                if hasattr(_session, "history"):
                    frame["history"] = _session.history()
                if getattr(_session, "baselines", None) is not None:  # demo only
                    frame["baselines"] = _session.baselines
                base_sent = True
            try:
                await sock.send_json(frame)
            except Exception:
                return

    pusher = asyncio.create_task(_pusher())
    try:
        while True:
            msg = json.loads(await sock.receive_text())
            kind = msg.get("type")
            if kind == "start":
                if not os.environ.get("OPENROUTER_API_KEY"):
                    await sock.send_json({"type": "error", "message":
                        "Live runs need an OpenRouter API key: put OPENROUTER_API_KEY in the .env file "
                        "and restart (docker compose up -d). Recorded replays (▶ Replay) work without a key."})
                    continue
                try:
                    async with _session_lock:
                        if _session is not None:
                            await _session.stop()
                            _session = None
                        s = _build_session(msg)
                        bus.reset()
                        replay.recorder.abort()
                        if msg.get("record") and msg.get("preset"):
                            pr = next((p for p in PRESETS if p["id"] == msg["preset"]), {})
                            replay.recorder.begin(msg["preset"], s.scenario, lambda: _session,
                                                  label=pr.get("label", ""))
                    # Phase 1: baselines first (headless, no LLM), streamed arm-by-arm.
                    await hub.broadcast({"type": "computing_baselines"})

                    async def _prog(key, arm, done, total, label):
                        await hub.broadcast({"type": "baseline_progress", "key": key, "arm": arm,
                                              "done": done, "total": total, "label": label})

                    await s.compute_baselines(progress=_prog)
                    # Phase 2: the live agentic run.
                    await s.start_agentic()
                    _session = s
                    await hub.broadcast({"type": "started", "scenario": msg.get("scenario")})
                except Exception as e:  # missing key, bad model, client vanished mid-phase, etc.
                    with contextlib.suppress(Exception):
                        await hub.broadcast({"type": "error",
                                             "message": f"{type(e).__name__}: {e}"})
            elif kind == "replay":
                rec = replay.load(str(msg.get("preset") or ""))
                if rec is None:
                    await sock.send_json({"type": "error", "message": "No recording for this story yet — "
                                          "tick 'record' and run it live once."})
                    continue
                async with _session_lock:
                    if _session is not None:
                        await _session.stop()
                        _session = None
                    replay.recorder.abort()
                    bus.reset()
                    r = replay.ReplaySession(rec)
                    _session = r
                await hub.broadcast({"type": "replay_started", "preset": rec["meta"].get("preset"),
                                     "scenario": r.scenario, "source": rec.get("_source")})
                r.start()
            elif kind == "manual_start":
                try:
                    async with _session_lock:
                        if _session is not None:
                            await _session.stop()
                            _session = None
                        m = ManualSession(reflex=_reflex_on)
                        bus.reset()
                    await m.start(benign=float(msg.get("benign", 20)), botnet=float(msg.get("botnet", 0)),
                                  t300=int(msg.get("t300", 1000)), rt_factor=float(msg.get("rt_factor", 1.0)))
                    _session = m
                    await hub.broadcast({"type": "manual_started"})
                except Exception as e:
                    with contextlib.suppress(Exception):
                        await sock.send_json({"type": "error", "message": f"{type(e).__name__}: {e}"})
            elif kind == "manual_set":
                if isinstance(_session, ManualSession):
                    _session.set_control(msg.get("key"), msg.get("value"))
            elif kind == "manual_spawn":
                if isinstance(_session, ManualSession):
                    try:
                        await _session.spawn_agents(msg.get("model") or _DEFAULT_MODEL)
                        await hub.broadcast({"type": "agents_spawned"})
                    except Exception as e:
                        with contextlib.suppress(Exception):
                            await sock.send_json({"type": "error", "message": f"spawn failed: {e}"})
            elif kind == "intent":
                text = (msg.get("text") or "").strip()
                if _session is None or not _session.accepting_intents():
                    await sock.send_json({"type": "error", "message": "Start an episode first."})
                    continue
                if text:
                    # grounding is an LLM call (seconds): run it off the receive loop so this window
                    # can still approve/reject/stop meanwhile.
                    asyncio.create_task(_propose(_session, text, bool(msg.get("auto_approve", True)), sock))
            elif kind == "reflex":
                _reflex_on = bool(msg.get("enabled", True))
                if _session is not None and getattr(_session, "reflex", None) is not None:
                    _session.reflex.enabled = _reflex_on
                print(f"[Near-RT] reflex {'ENABLED' if _reflex_on else 'DISABLED'} by the operator")
                await hub.broadcast({"type": "reflex_state", "enabled": _reflex_on})
            elif kind == "memory":
                memory.enabled = bool(msg.get("enabled", True))
                memory.save()
                print(f"[Evolve] cross-episode memory {'ON' if memory.enabled else 'OFF'} "
                      f"(takes effect at the next episode)")
                await hub.broadcast({"type": "memory_state", "memory": memory.view()})
            elif kind == "forecaster":
                if msg.get("mode") in ("learned", "linear"):
                    forecaster.mode = msg["mode"]
                print(f"[Forecast] judge's get_forecast now {forecaster.mode.upper()}"
                      + ("" if forecaster.available else " (model unavailable -> linear)"))
                await hub.broadcast({"type": "forecaster_state", "forecaster": forecaster.view()})
            elif kind == "memory_clear":
                memory.clear()
                print("[Evolve] memory cleared — the judge starts from scratch next episode")
                await hub.broadcast({"type": "memory_state", "memory": memory.view()})
            elif kind == "inject":
                if not isinstance(_session, EpisodeSession):
                    await sock.send_json({"type": "error", "message": "Visitor actions need a running demo preset (use the sliders in Manual)."})
                    continue
                try:
                    item = _session.inject(msg.get("kind", ""), msg.get("event"))
                except Exception as e:
                    await sock.send_json({"type": "error", "message": str(e)})
                    continue
                await hub.broadcast({"type": "injected", "injection": item})
                asyncio.create_task(_rebaseline(_session))
            elif kind in ("approve", "reject"):
                desk = getattr(_session, "desk", None)
                did = msg.get("id")
                d = (desk.approve(did) if kind == "approve" else desk.reject(did)) if desk else None
                if d is None:
                    await sock.send_json({"type": "error", "message": "That directive is no longer pending."})
                else:
                    await hub.broadcast({"type": "intent_result" if kind == "approve" else "directive_rejected",
                                         "directive": d})
            elif kind == "stop":
                replay.recorder.abort()
                async with _session_lock:
                    if _session is not None:
                        await _session.stop()
                        _session = None
                await hub.broadcast({"type": "stopped"})
    except WebSocketDisconnect:
        pass
    except Exception as e:   # newer Starlette raises WebSocketDisconnected/RuntimeError on a closed tab
        if "WebSocket" not in type(e).__name__ and "not connected" not in str(e):
            raise
    finally:
        hub.discard(sock)
        pusher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pusher


app.mount("/static", StaticFiles(directory=_STATIC), name="static")
