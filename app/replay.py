"""
Offline replay: record a live episode once, play it back later with no internet and no LLM.

Recording captures exactly what every window receives from a live run (the session snapshot
stream, the agent-event bus, the log feed, and the session-level broadcasts), so playback feeds
the same pipes and EVERY window (audience view, console, a window opened mid-replay) shows it.

  Recorder        armed by the console's "record" box at Start; samples the live session every
                  0.5 s; saved only when the episode COMPLETES (a stopped run is discarded) to
                  data/recordings/<preset>.json.gz.
  ReplaySession   stands in for EpisodeSession: snapshot()/history()/baselines replayed on the
                  recorded clock; events and log lines re-enter the bus/feed as they happen.

Lookup prefers a recording made at this site (data/recordings) over the bundled one
(app/recordings) — re-record at the booth to refresh a story's fallback.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import os
import time
from pathlib import Path

from app import logtap
from app.events import bus, hub

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("RAN_RECORDINGS_PATH", APP_ROOT / "data" / "recordings"))
BUNDLED_DIR = Path(__file__).resolve().parent / "recordings"
TICK = 0.5
# session-level broadcasts that are part of the story (not settings changes or errors)
_KEEP = {"computing_baselines", "baseline_progress", "started", "intent_pending", "directive_proposed",
         "intent_result", "directive_rejected", "injected", "baselines_updated"}


def _path(preset: str, bundled: bool = False) -> Path:
    return (BUNDLED_DIR if bundled else DATA_DIR) / f"{preset}.json.gz"


def find(preset: str) -> Path | None:
    for p in (_path(preset), _path(preset, bundled=True)):
        if p.exists():
            return p
    return None


def load(preset: str) -> dict | None:
    p = find(preset)
    if p is None:
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        rec = json.load(f)
    rec["_source"] = "site" if p.parent == DATA_DIR else "bundled"
    return rec


def catalog(presets: list[dict]) -> dict:
    """{preset_id: {recorded_at, duration_s, source}} for the console's Replay button."""
    out = {}
    for pr in presets:
        p = find(pr["id"])
        if p is None:
            continue
        try:
            with gzip.open(p, "rt", encoding="utf-8") as f:
                meta = json.load(f).get("meta", {})
        except Exception:
            continue
        out[pr["id"]] = {**meta, "source": "site" if p.parent == DATA_DIR else "bundled"}
    return out


# ----------------------------------------------------------------------------- recorder
class Recorder:
    def __init__(self):
        self.rec: dict | None = None
        self._t0 = 0.0
        self._task: asyncio.Task | None = None

    @property
    def active(self) -> bool:
        return self.rec is not None

    def begin(self, preset: str, scenario: str, get_session, label: str = "") -> None:
        self.abort()
        self._t0 = time.monotonic()
        self.rec = {"meta": {"preset": preset, "scenario": scenario, "label": label,
                             "recorded_at": time.strftime("%Y-%m-%d %H:%M")},
                    "broadcasts": [], "frames": []}
        self._task = asyncio.create_task(self._poll(get_session))
        print(f"[Replay] recording this episode ({label or preset}) — saved if it runs to the end")

    def abort(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._task, self.rec = None, None

    def on_broadcast(self, msg: dict) -> None:
        if self.rec is not None and msg.get("type") in _KEEP:
            self.rec["broadcasts"].append({"dt": round(time.monotonic() - self._t0, 2), "m": msg})

    async def _poll(self, get_session) -> None:
        from app.session import EpisodeSession
        feed_cur, _ = logtap.feed_since(0)          # only what happens from now on
        ev_cur, _ = bus.since(0)
        done_at = None
        sess = None
        try:
            while self.rec is not None:
                await asyncio.sleep(TICK)
                s = get_session()
                if isinstance(s, EpisodeSession):
                    sess = s
                if sess is None:
                    continue
                if s is not sess:                    # replaced or stopped -> not a complete episode
                    self.rec = None
                    return
                feed_cur, lines = logtap.feed_since(feed_cur)
                ev_cur, events = bus.since(ev_cur)
                snap = sess.snapshot()
                self.rec["frames"].append({"dt": round(time.monotonic() - self._t0, 2), "snap": snap,
                                           "feed": lines, "events": [e for e in events if e["kind"] != "episode"]})
                if sess.started and not snap.get("running") and snap.get("metrics"):
                    done_at = done_at or time.monotonic()
                    if time.monotonic() - done_at > 4.0:       # catch the post-episode Evolve review
                        self._save(sess)
                        return
        except asyncio.CancelledError:
            pass

    def _save(self, sess) -> None:
        rec, self.rec = self.rec, None
        rec["history"] = sess.history()
        rec["baselines"] = getattr(sess, "baselines", None)
        rec["meta"]["duration_s"] = rec["frames"][-1]["dt"] if rec["frames"] else 0
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        p = _path(rec["meta"]["preset"])
        tmp = p.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(rec, f, separators=(",", ":"))
        tmp.replace(p)
        meta = {**rec["meta"], "source": "site"}
        asyncio.get_running_loop().create_task(
            hub.broadcast({"type": "recording_saved", "preset": meta["preset"], "meta": meta}))
        print(f"[Replay] saved recording '{rec['meta']['preset']}' ({rec['meta']['duration_s']:.0f} s, "
              f"{p.stat().st_size // 1024} KB) — Replay now plays this run")


recorder = Recorder()


# ----------------------------------------------------------------------------- player
class ReplaySession:
    """Plays a recording through the same interface the websocket pusher reads from EpisodeSession."""
    is_replay = True

    def __init__(self, rec: dict):
        self.rec = rec
        self.meta = rec.get("meta", {})
        self.scenario = self.meta.get("scenario", "")
        self.desk = None
        self.started = False
        self._snap: dict = {"running": False, "scenario": self.scenario}
        self._hist = rec.get("history") or []
        self._task: asyncio.Task | None = None

    # pusher interface ----------------------------------------------------------
    @property
    def baselines(self):
        return self.rec.get("baselines") if self.started else None

    def accepting_intents(self) -> bool:
        return False

    def history(self) -> list[dict]:
        tel = self._snap.get("telemetry")
        if not tel:
            return []
        t = tel["t"]
        return [h for h in self._hist if h["t"] <= t]

    def snapshot(self) -> dict:
        return {**self._snap, "replay": {"preset": self.meta.get("preset"), "label": self.meta.get("label"),
                                         "recorded_at": self.meta.get("recorded_at")}}

    # playback -------------------------------------------------------------------
    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        items = [(b["dt"], 0, b) for b in self.rec.get("broadcasts", [])] + \
                [(f["dt"], 1, f) for f in self.rec.get("frames", [])]
        items.sort(key=lambda x: (x[0], x[1]))
        logtap.push(f"[Replay] playing the recorded '{self.meta.get('label') or self.meta.get('preset')}' run "
                    f"({self.meta.get('recorded_at', '')}) — offline, no LLM calls")
        t0 = time.monotonic()
        try:
            for dt, kind, item in items:
                wait = dt - (time.monotonic() - t0)
                if wait > 0:
                    await asyncio.sleep(wait)
                if kind == 0:
                    m = item["m"]
                    if m.get("type") == "started":
                        self.started = True
                    await hub.broadcast(m)
                else:
                    self.started = self.started or bool(item["snap"].get("running"))
                    self._snap = item["snap"]
                    for e in item.get("events", []):
                        bus.replay(e)
                    for line in item.get("feed", []):
                        if not line.startswith("[Replay]"):
                            logtap.push(line)
            logtap.push("[Replay] recorded episode complete")
        except asyncio.CancelledError:
            pass

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
