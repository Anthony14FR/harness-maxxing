"""The workspace's own clock: every date or time a person or the model reads, every day boundary.

The workspace time zone (Settings -> General, `config.timezone`) may differ from the server's clock
(`system_clock = keep`, a zone changed outside Harness, a server left in UTC). Anything shown to the
owner, written in a file they or the model read (memory, notes, prompts, reports, file names), or used
to decide a day (quotas, daily reports, retries) goes through here, never through `time.localtime`,
`time.strftime`, `datetime.now()`, `date.today()` or a bare `fromtimestamp` / `astimezone()`.
`tests/test_workspace_time_policy.py` keeps it that way.

Internal stamps stay in Unix seconds or UTC ISO; only their reading for a person goes through here.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config

log = logging.getLogger(__name__)
UTC = ZoneInfo("UTC")
_warned: set[str] = set()


def zone() -> ZoneInfo:
    """The workspace zone; UTC (logged once) when the saved name is unknown, the same fallback everywhere."""
    name = config.load_config().get("timezone") or "UTC"
    ok = valid_zone(name)
    if ok:
        return ZoneInfo(ok)
    if str(name) not in _warned:                  # a hand-edited, removed or pseudo zone name
        _warned.add(str(name))
        log.warning("unknown time zone %r in config.json: dates use UTC", name)
    return UTC


def valid_zone(name: object) -> str | None:
    """`name` as the zone to save (an old IANA name under its new one), or None when it is not a zone: the one check
    of Settings, `maxxing init` (given or detected) and a restored backup."""
    if not isinstance(name, str) or not name.strip():
        return None
    name = config.LEGACY_ZONES.get(name.strip(), name.strip())
    if name in config.PSEUDO_ZONES:
        return None
    try:
        ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ValueError, ZoneInfoNotFoundError, a path
        return None
    return name


def now() -> datetime:
    """The current time in the workspace zone (aware)."""
    return datetime.now(zone())


def at(ts: float | None = None) -> datetime:
    """`ts` (Unix seconds; None = now, 0 is a real instant) in the workspace zone (aware)."""
    return datetime.fromtimestamp(time.time() if ts is None else float(ts), zone())


def today() -> date:
    """The workspace's calendar day right now."""
    return now().date()


def day_key(ts: float | None = None) -> str:
    """YYYY-MM-DD of `ts` (None = now) in the workspace zone."""
    return at(ts).strftime("%Y-%m-%d")


def month_key(ts: float | None = None) -> str:
    """YYYY-MM of `ts` (None = now) in the workspace zone: monthly folders (attachments...)."""
    return at(ts).strftime("%Y-%m")


def stamp(ts: float | None = None) -> str:
    """YYYYMMDD-HHMMSS of `ts` (None = now) in the workspace zone: file and folder names a person reads."""
    return at(ts).strftime("%Y%m%d-%H%M%S")


def fmt(ts: float | None, pattern: str = "%Y-%m-%d %H:%M", default: str = "") -> str:
    """`ts` written with `pattern` in the workspace zone; `default` for None, NaN or out of range."""
    if ts is None:
        return default
    try:
        return at(ts).strftime(pattern)
    except (TypeError, ValueError, OverflowError, OSError):
        return default


def day_bounds(day: date | str) -> tuple[float, float]:
    """Unix seconds of the start of `day` and of the next day in the workspace zone (23 h or 25 h on a
    clock change, never `start + 86400`)."""
    d = date.fromisoformat(day) if isinstance(day, str) else day
    z = zone()
    start = datetime(d.year, d.month, d.day, tzinfo=z)
    nxt = d + timedelta(days=1)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=z)
    return start.timestamp(), end.timestamp()


def to_ts(iso: str, naive_zone: ZoneInfo | None = None) -> float:
    """Unix seconds of an ISO date or date-time. One without an offset is read in `naive_zone` (default:
    the workspace zone, as the owner typed it), never in the server's clock. Raises ValueError."""
    s = str(iso).strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=naive_zone or zone())
    return d.timestamp()


def utc_now() -> datetime:
    """The current time in UTC (aware): for internal stamps, not for a person."""
    return datetime.now(timezone.utc)


def env() -> dict[str, str]:
    """`TZ` for a child process that works for the workspace (cron scripts, checks, agents' shells), so
    `date` and naive clocks there give the workspace's time. Empty when the zone is unknown."""
    name = valid_zone(config.load_config().get("timezone") or "")
    return {"TZ": name} if name else {}
