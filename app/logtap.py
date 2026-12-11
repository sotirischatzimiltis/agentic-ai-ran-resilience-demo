"""
A tiny stdout tap.

The framework's agents narrate what they do with plain print() calls tagged
``[Orchestrator]`` and ``[Non-RT]``. Rather than change any framework code, we
wrap sys.stdout once at app start and keep the tagged lines in an in-memory ring
buffer. The websocket streams the new lines to the browser as the live agent feed.

Nothing here is framework-specific beyond the two tag strings, so the framework
tree stays completely untouched.
"""
from __future__ import annotations

import sys
import threading
from collections import deque

# Only these tagged lines are surfaced to the UI feed.
_TAGS = ("[Orchestrator]", "[Non-RT]", "[Near-RT]", "[Visitor]", "[Manual]", "[Evolve]", "[Forecast]", "[Replay]")
_MAX = 500


class _Tap:
    def __init__(self, wrapped):
        self._wrapped = wrapped
        self._lock = threading.Lock()
        self._lines: deque[tuple[int, str]] = deque(maxlen=_MAX)
        self._seq = 0

    # stdout interface ------------------------------------------------------
    def write(self, s: str):
        self._wrapped.write(s)
        for line in s.splitlines():
            if any(t in line for t in _TAGS):
                self._push(line.strip())
        return len(s)

    def flush(self):
        self._wrapped.flush()

    def __getattr__(self, name):
        # delegate isatty(), fileno(), encoding, etc. to the real stream
        return getattr(self._wrapped, name)

    # feed interface --------------------------------------------------------
    def _push(self, line: str):
        with self._lock:
            self._seq += 1
            self._lines.append((self._seq, line))

    def since(self, cursor: int) -> tuple[int, list[str]]:
        """Return (new_cursor, lines) for everything after `cursor`."""
        with self._lock:
            new = [(seq, ln) for seq, ln in self._lines if seq > cursor]
        if not new:
            return cursor, []
        return new[-1][0], [ln for _, ln in new]


_tap: _Tap | None = None


def install() -> None:
    """Wrap sys.stdout once. Safe to call repeatedly."""
    global _tap
    if _tap is None:
        _tap = _Tap(sys.stdout)
        sys.stdout = _tap  # type: ignore[assignment]


def push(line: str) -> None:
    """Add a line to the feed directly (offline replay re-plays recorded agent lines)."""
    if _tap is not None:
        _tap._push(line)


def feed_since(cursor: int) -> tuple[int, list[str]]:
    if _tap is None:
        return cursor, []
    return _tap.since(cursor)
