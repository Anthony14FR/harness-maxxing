"""App tokens: a client outside the browser (a game mod, a phone shortcut, a script on another machine) talks to the
API with `Authorization: Bearer hmx_app_<...>` instead of the sign-in cookie.

`<state>/apps.json` = {"apps": [{id, name, token_hash, created, last_used, ip}], "invites": [{code_hash, name, created,
expires, used}]}. Tokens and codes are kept hashed (SHA-256).

- Pairing: the owner makes a one-time code (Settings -> Connected apps, or `maxxing apps invite`), valid INVITE_TTL;
  the app sends it to the public POST /api/apps/pair and gets its token once. One code, one app.
- A token never expires; revoking the app kills it at once (requests and open streams).
- A token only reaches the routes of ALLOWED (method + route template, checked in `security.require_auth`): sessions,
  agents, approvals, feed, tasks and scheduled jobs. Never files, terminal, keys, settings, MCP, updates, or deletes.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from . import config

PREFIX = "hmx_app_"
INVITE_TTL = 15 * 60
INVITE_KEEP = 24 * 3600               # an expired code still answers `expired` (not `bad_code`) for a day
MAX_INVITES = 10
MAX_APPS = 30
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I: typed by hand
CODE_LEN = 8
NAME_MAX = 64
TOUCH_EVERY_S = 60                    # last_used / ip written at most this often per app

# (method, route template) an app token may call; every other route answers 403 app_scope
ALLOWED: frozenset[tuple[str, str]] = frozenset({
    ("GET", "/api/stream"),
    ("GET", "/api/workspace/tree"),
    ("GET", "/api/sessions"),
    ("GET", "/api/sessions/search"),
    ("GET", "/api/sessions/{sid}"),
    ("GET", "/api/sessions/{sid}/events"),
    ("GET", "/api/sessions/{sid}/stream"),
    ("POST", "/api/sessions"),
    ("POST", "/api/sessions/{sid}/messages"),
    ("POST", "/api/sessions/{sid}/stop"),
    ("POST", "/api/sessions/{sid}/seen"),
    ("GET", "/api/agents"),
    ("GET", "/api/agents/specials"),
    ("GET", "/api/agents/{project}/{topic}/{name}"),
    ("GET", "/api/agents/{project}/{topic}/{name}/thread"),
    ("POST", "/api/agents/{project}/{topic}/{name}/run"),
    ("PATCH", "/api/agents/{project}/{topic}/{name}"),      # `enabled` only (api/agents.py)
    ("GET", "/api/approvals"),
    ("POST", "/api/approvals/{rid}"),
    ("GET", "/api/feed"),
    ("POST", "/api/feed/read"),
    ("GET", "/api/tasks"),
    ("POST", "/api/tasks"),
    ("PATCH", "/api/tasks/{tid}"),
    ("GET", "/api/crons"),
    ("POST", "/api/crons/{cid}/run"),
})

_lock = config.ProcessLock("apps")
_cache: dict[str, Any] = {"ident": None, "by_hash": {}}
_cache_lock = threading.Lock()
_touched: dict[str, float] = {}


class AppsError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _path() -> Path:
    return config.state_dir() / "apps.json"


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _text(v: Any, n: int) -> str:
    s = str(v if v is not None else "").encode("utf-8", "replace").decode()
    return "".join(c for c in s if c.isprintable()).strip()[:n]


def normalize_code(code: str) -> str:
    return "".join(c for c in str(code or "").upper() if c.isalnum())


def _load() -> dict:
    d = config.read_json(_path(), {}) or {}
    if not isinstance(d, dict):
        d = {}
    apps = [a for a in d.get("apps") or [] if isinstance(a, dict) and a.get("id") and a.get("token_hash")]
    invites = [i for i in d.get("invites") or [] if isinstance(i, dict) and i.get("code_hash")]
    return {"apps": apps, "invites": invites}


def _save(d: dict) -> None:
    config.write_json(_path(), d, mode=0o600)
    with _cache_lock:
        _cache["ident"] = None


def _prune(d: dict, now: float) -> None:
    d["invites"] = [i for i in d["invites"] if now - float(i.get("expires") or 0) < INVITE_KEEP]


def public(a: dict) -> dict:
    return {k: a.get(k) for k in ("id", "name", "created", "last_used", "ip")}


def apps() -> list[dict]:
    return [public(a) for a in _load()["apps"]]


# ---- pairing -------------------------------------------------------------------------------------------------------
def new_invite(name: str = "") -> dict:
    """A one-time code for one app. -> {code, expires_at, expires_in}."""
    with _lock:
        d = _load()
        now = time.time()
        _prune(d, now)
        waiting = [i for i in d["invites"] if not i.get("used") and float(i.get("expires") or 0) > now]
        if len(waiting) >= MAX_INVITES:
            raise AppsError(429, "too_many", "Too many codes waiting: use one or wait 15 minutes")
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        d["invites"].append({"code_hash": _hash(code), "name": _text(name, NAME_MAX), "created": now,
                             "expires": now + INVITE_TTL})
        _save(d)
    return {"code": code, "expires_at": now + INVITE_TTL, "expires_in": INVITE_TTL}


def pair(code: str, name: str = "", ip: str = "") -> dict:
    """POST /api/apps/pair: the code is used up, the app gets its token (shown once). -> {app_id, name, token}."""
    c = normalize_code(code)
    if len(c) != CODE_LEN:
        raise AppsError(400, "bad_code", "Unknown pairing code")
    h = _hash(c)
    with _lock:                                        # check and use up the code at once: one code, one app
        d = _load()
        now = time.time()
        _prune(d, now)
        inv = next((i for i in d["invites"] if hmac.compare_digest(h, str(i.get("code_hash") or ""))), None)
        if inv is None:
            raise AppsError(400, "bad_code", "Unknown pairing code")
        if inv.get("used") or float(inv.get("expires") or 0) <= now:
            raise AppsError(410, "expired", "This code expired or was already used: make a new one")
        if len(d["apps"]) >= MAX_APPS:
            raise AppsError(409, "too_many", f"At most {MAX_APPS} connected apps: revoke one first")
        inv["used"] = True
        token = PREFIX + secrets.token_urlsafe(32)
        taken = {a["id"] for a in d["apps"]}
        aid = "app_" + secrets.token_hex(4)
        while aid in taken:
            aid = "app_" + secrets.token_hex(4)
        label = _text(name, NAME_MAX) or inv.get("name") or "App"
        d["apps"].append({"id": aid, "name": label, "token_hash": _hash(token), "created": now,
                          "last_used": now, "ip": _text(ip, 64)})
        _save(d)
    _changed()
    return {"app_id": aid, "name": label, "token": token}


def revoke(app_id: str) -> bool:
    with _lock:
        d = _load()
        n = len(d["apps"])
        d["apps"] = [a for a in d["apps"] if a.get("id") != app_id]
        if len(d["apps"]) == n:
            return False
        _save(d)
    _touched.pop(app_id, None)
    _changed()
    return True


def rename(app_id: str, name: str) -> bool:
    label = _text(name, NAME_MAX)
    if not label:
        raise AppsError(422, "invalid", "name: required")
    with _lock:
        d = _load()
        a = next((x for x in d["apps"] if x.get("id") == app_id), None)
        if a is None:
            return False
        a["name"] = label
        _save(d)
    _changed()
    return True


def _changed() -> None:
    try:
        from . import bus
        bus.invalidate("apps")
    except Exception:
        pass
    try:
        from .security import recheck_sockets
        recheck_sockets()
    except Exception:
        pass


# ---- checking a token ----------------------------------------------------------------------------------------------
def _ident() -> tuple | None:
    try:
        st = os.stat(_path())
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def check(token: str | None) -> dict | None:
    """The app of this token, or None (unknown, revoked, not an app token). One stat while apps.json is unchanged."""
    if not token or not token.startswith(PREFIX) or len(token) > 200:
        return None
    ident = _ident()
    if ident is None:
        return None
    with _cache_lock:
        if _cache["ident"] != ident:
            _cache["by_hash"] = {a["token_hash"]: a for a in _load()["apps"]}
            _cache["ident"] = ident
        by_hash = _cache["by_hash"]
    a = by_hash.get(_hash(token))
    return dict(a) if a else None


def allowed(method: str, route: str) -> bool:
    m = method.upper()
    return (("GET" if m == "HEAD" else m), route) in ALLOWED


def touch(app_id: str, ip: str = "") -> None:
    """Remember when an app was last used (at most every TOUCH_EVERY_S)."""
    now = time.time()
    if now - _touched.get(app_id, 0) < TOUCH_EVERY_S:
        return
    _touched[app_id] = now
    with _lock:
        d = _load()
        a = next((x for x in d["apps"] if x.get("id") == app_id), None)
        if a is None:
            return
        a["last_used"], a["ip"] = now, _text(ip, 64) or a.get("ip", "")
        config.write_json(_path(), d, mode=0o600)
    with _cache_lock:
        _cache["ident"] = None
