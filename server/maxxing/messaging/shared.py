"""What Telegram (telegram/gateway.py) and the other apps (core.py, sync.py) share: the live status of a turn (which
steps it made, from its events, and which lines the status message shows - each side keeps its own markup, escaping
and length limits), which sessions get a thread/place, the wait for a new session's short title, and the file name a
received attachment is saved under."""
from __future__ import annotations

import os
import re
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator

STATUS_STEPS = 3               # last steps shown while running
STATUS_STEPS_FINAL = 12        # in the final summary
STEP_CHARS = 42                # each step is cut to its first characters
TITLE_WAIT = 60.0              # a new session's thread / place waits (at most) this long for its short title


def is_human(s: dict) -> bool:
    """Sessions mirrored on Telegram and given a place in the apps: not started by a scheduled job."""
    return s.get("source") != "cron" and not s.get("cron")


def title_wait(s: dict) -> float:
    """Seconds to wait before opening the thread / place of a new session whose short title is not known yet
    (0 = now): it is named once instead of renamed right after."""
    try:
        left = TITLE_WAIT - (time.time() - float(s.get("created") or 0))
    except (TypeError, ValueError):
        return 0
    if left <= 0:
        return 0
    try:
        from ..sessions import titles
        return left if titles.pending(s["id"]) else 0
    except Exception:  # noqa: BLE001 - never blocks a thread
        return 0


def safe_name(name: str, default: str, strip: str = " .") -> str:
    """The file name a received attachment is saved under: its base name with odd characters replaced, at most 120
    characters and 200 bytes (Linux allows 255 per name, minus "-N" and ".part"; 120 CJK characters are 360 bytes),
    the extension kept. `strip`: characters removed from both ends."""
    name = re.sub(r"[^\w.\- ]+", "_", os.path.basename(name or "")).strip(strip)
    if len(name) > 120 or len(name.encode()) > 200:
        stem, dot, ext = name.rpartition(".")
        if not dot or not stem or len(ext) > 16:
            stem, ext = name, ""
        room = 200 - (len(ext.encode()) + 1 if ext else 0)
        stem = stem[:120 - (len(ext) + 1 if ext else 0)].encode()[:room].decode("utf-8", "ignore").rstrip(" .")
        name = f"{stem}.{ext}" if ext and stem else stem
    return name or default


def clock(secs: float) -> str:
    s = int(secs)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def cut(text: str) -> str:
    """One step on one line, cut to STEP_CHARS."""
    text = " ".join(str(text).split())
    return text if len(text) <= STEP_CHARS else text[:STEP_CHARS - 1].rstrip() + "…"


class Trail:
    """The steps of a turn {id, state: run|ok|error, text}: only the last STATUS_STEPS_FINAL are kept (the most a
    status shows), len() is the count of every step."""
    __slots__ = ("kept", "total")

    def __init__(self, steps: Iterable[dict] = ()) -> None:
        self.kept: deque[dict] = deque(maxlen=STATUS_STEPS_FINAL)
        self.total = 0
        for st in steps:
            self.append(st)

    def append(self, st: dict) -> None:
        self.kept.append(st)
        self.total += 1

    def __len__(self) -> int:
        return self.total

    def __iter__(self) -> Iterator[dict]:
        return iter(self.kept)

    def __reversed__(self) -> Iterator[dict]:
        return reversed(self.kept)

    def finish(self, failed: bool) -> None:
        """The turn ended: its steps still running are done (or failed with it)."""
        for st in self.kept:
            if st["state"] == "run":
                st["state"] = "error" if failed else "ok"


def note(trail: Trail, events: Iterable[dict], todo_steps: bool = False, text_max: int | None = None) -> list | None:
    """Add the steps of `events` to `trail` and mark the results -> the new to-do list (TodoWrite) or None.
    todo_steps: a "todo" event without a list counts as a step (Telegram's rule); text_max: cut the step text."""
    todos = None
    for ev in events:
        kind = ev.get("type")
        if kind == "tool_use":
            if ev.get("kind") == "todo":
                inp = ev.get("input") if isinstance(ev.get("input"), dict) else {}
                if isinstance(inp.get("todos"), list):
                    todos = [t for t in inp["todos"] if isinstance(t, dict)]
                    continue
                if not todo_steps:
                    continue
            text = str(ev.get("summary") or ev.get("name") or "")
            trail.append({"id": ev.get("id"), "state": "run",
                          "text": (text[:text_max] if text_max is not None else text) or "tool"})
        elif kind == "tool_result":
            tid = ev.get("tool_use_id")
            for st in reversed(trail):                # the last step of that id (ids may repeat)
                if st.get("id") and st["id"] == tid:
                    st["state"] = "error" if ev.get("is_error") else "ok"
                    break
    return todos


def lines(steps: Iterable[dict], todos: list[dict], final: str | None, short: Callable[[str], str]) -> list[str]:
    """The quoted lines of a status: current task of the to-do list, then the last steps (more in the final one)."""
    out: list[str] = []
    if todos and final is None:
        done = sum(1 for t in todos if t.get("status") == "completed")
        cur = next((t for t in todos if t.get("status") == "in_progress"), None)
        label = (cur.get("activeForm") or cur.get("content")) if cur else ""
        out.append(f"◐ {done}/{len(todos)}" + (f" {short(label)}" if label else ""))
    n = len(steps)                                    # type: ignore[arg-type]
    shown = list(steps)[-(STATUS_STEPS if final is None else STATUS_STEPS_FINAL):]
    if n > len(shown) and final is not None:
        out.append(f"… +{n - len(shown)}")
    for st in shown:
        out.append(f"{ {'ok': '✓', 'error': '✗'}.get(st.get('state'), '⋯') } {short(st.get('text', ''))}")
    return out
