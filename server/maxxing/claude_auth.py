"""Claude sign-in state from REAL calls.  STDLIB ONLY (the turn runner records into it).

A credentials file or a stored token only says a method is configured; whether it still works is
known from the last real call: every session turn (runner), every test call (Settings > Claude)
and a background verification (api/claude.py, at most every CHECK_EVERY_S). The outcome lives in
`<state>/claude-auth.json` = {ok, at, error, source:"turn"|"test"|"check", method}.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config

log = logging.getLogger("maxxing.claude_auth")

CHECK_EVERY_S = 6 * 3600
ENDS_WARN_S = 10 * 86400            # a stored sign-in that ends within this is told (Claude Code warns from 10 days too)
AUTH_ERROR = re.compile(
    r"oauth (?:session|token)[^\n]{0,60}(?:expired|revoked|invalid)|could not be refreshed|"
    r"invalid api key|invalid x-api-key|please run /login|authentication_error|authentication failed|"
    r"failed to authenticate|not logged in|invalid bearer token|token has expired", re.I)


def state_file() -> Path:
    return config.STATE / "claude-auth.json"


def credentials_file() -> Path:
    return config.claude_dir() / ".credentials.json"


# ---- macOS: Claude Code keeps its `claude login` in the Keychain ------------------------------------------------------
# The file above is only its fallback there (a Keychain that refuses the write, over SSH); when both exist, the Keychain
# wins. The entry is keyed to CLAUDE_CONFIG_DIR when Harness gives Claude a folder of its own (engines/claude_code.py
# config_env), so the sign-in of another folder is never read nor replaced. Read through /usr/bin/security, cached a
# few seconds (the sign-in state is asked on every status poll).
KEYCHAIN_SERVICE = "Claude Code-credentials"
KEYCHAIN_TTL_S = 5.0
_keychain: dict = {}


def _mac() -> bool:
    return sys.platform == "darwin"


def keychain_service() -> str:
    """The Keychain entry Claude Code of this Harness reads: "Claude Code-credentials", followed by the first 8 hex
    digits of the sha256 of CLAUDE_CONFIG_DIR when one is given (the value as passed to Claude, not resolved)."""
    own = config.load_config().get("claude_dir") or os.environ.get("CLAUDE_CONFIG_DIR")
    if not isinstance(own, str) or not own:
        return KEYCHAIN_SERVICE
    return f"{KEYCHAIN_SERVICE}-{hashlib.sha256(own.encode()).hexdigest()[:8]}"


def _security(args: list[str], stdin: str | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(["/usr/bin/security", *args], input=stdin, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return p.returncode, p.stdout


def _keychain_text(out: str) -> str | None:
    """`security -w` prints the stored bytes, or their hex when they are not printable."""
    t = out.strip()
    if t and len(t) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", t):
        try:
            t = bytes.fromhex(t).decode()
        except (ValueError, UnicodeDecodeError):
            pass
    return t or None


def keychain_read() -> str | None:
    """The sign-in Claude Code stored in the macOS Keychain (its JSON), None elsewhere or when there is none."""
    if not _mac():
        return None
    svc, now = keychain_service(), time.monotonic()
    if _keychain.get("svc") == svc and now - _keychain.get("at", -1e9) < KEYCHAIN_TTL_S:
        return _keychain.get("text")
    code, out = _security(["find-generic-password", "-s", svc, "-w"])
    text = _keychain_text(out) if code == 0 else None
    _keychain.update(svc=svc, at=now, text=text)
    return text


def _keychain_write(text: str) -> bool:
    """Store a sign-in where Claude Code reads it (`security -i`: the secret goes through stdin, never argv)."""
    import getpass
    svc = keychain_service()
    try:
        user = getpass.getuser()
    except (OSError, KeyError):
        return False
    q = lambda v: '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'          # noqa: E731
    code, _ = _security(["-i"], f"add-generic-password -U -a {q(user)} -s {q(svc)} -X {text.encode().hex()}\n")
    _keychain.clear()
    return code == 0 and keychain_read() == text.strip()             # (read back stripped)


def credentials_text() -> str | None:
    """The `claude login` sign-in Claude Code uses: the Keychain on macOS when it holds one, else the file."""
    t = keychain_read()
    if t:
        return t
    try:
        return credentials_file().read_text()
    except (OSError, UnicodeDecodeError):
        return None


def credentials() -> dict:
    """credentials_text() as a dict ({} when missing or damaged)."""
    t = credentials_text()
    if not t:
        return {}
    try:
        d = json.loads(t)
    except (ValueError, RecursionError):
        return {}
    return d if isinstance(d, dict) else {}


def credentials_where() -> str | None:
    """"keychain", "file", "damaged" (a file that is no JSON object: empty, cut; or a bad sign-in) or None (nothing, or
    a file with no sign-in, e.g. only MCP connections): where the sign-in Claude Code uses lives."""
    kt = keychain_read()
    if kt:
        try:
            d = json.loads(kt)
        except (ValueError, RecursionError):
            d = None
        return None if isinstance(d, dict) and "claudeAiOauth" not in d else "keychain"   # (only MCP connections kept)
    f = credentials_file()
    if not f.is_file():
        return None
    try:
        d = json.loads(f.read_text())
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        d = None
    if not isinstance(d, dict):
        return "damaged"
    if "claudeAiOauth" not in d:
        return None                                       # valid file of MCP connections only (token or key sign-in)
    return "file" if isinstance(d["claudeAiOauth"], dict) else "damaged"


class KeychainError(OSError):
    """The macOS Keychain kept a sign-in that Harness could neither replace nor remove."""


def write_credentials(text: str) -> None:
    """Make `text` the sign-in Claude Code uses: the Keychain on macOS (the file when the Keychain refuses, as Claude
    Code does), the file elsewhere."""
    if _mac():
        if _keychain_write(text):
            return
        # refused: Claude Code reads the Keychain first, an entry left there would hide the file
        _security(["delete-generic-password", "-s", keychain_service()])
        _keychain.clear()
        if keychain_read():
            raise KeychainError("The macOS Keychain refused the new Claude sign-in and still holds the previous one")
    p = credentials_file()                                # atomic, mode 0600 (engines/accounts.py write_private)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)                           # a leftover of a crash; a planted link is dropped, never followed
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def clear_credentials() -> None:
    """Sign out of `claude login`: its Keychain entry on macOS and the file."""
    if _mac():
        _security(["delete-generic-password", "-s", keychain_service()])
        _keychain.clear()
    credentials_file().unlink(missing_ok=True)
    if keychain_read():
        raise KeychainError("The macOS Keychain refused to remove the Claude sign-in")


def _who(creds: dict) -> str:
    """Whose `claude login` (the account and organization, else the refresh token), as a short fingerprint."""
    o = creds.get("claudeAiOauth") if isinstance(creds, dict) else None
    o = o if isinstance(o, dict) else {}
    key = f"{o.get('accountUuid')}/{o.get('organizationUuid')}" if o.get("accountUuid") else str(o.get("refreshToken"))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def plan_name(creds: object = None) -> str | None:
    """The Claude plan as Anthropic names it since 2026-10-31 (Max 5x -> "Max", Max 20x -> "Ultra"), read in the
    `claude login` credentials (subscriptionType + rateLimitTier); None when unknown (setup-token, API key)."""
    if creds is None:
        creds = credentials()
    o = creds.get("claudeAiOauth") if isinstance(creds, dict) else None
    if not isinstance(o, dict):
        return None
    sub = str(o.get("subscriptionType") or "").lower()
    tier = str(o.get("rateLimitTier") or "").lower()
    if sub == "ultra" or "20x" in tier or "ultra" in tier:
        return "Ultra"
    return {"pro": "Pro", "max": "Max", "team": "Team", "enterprise": "Enterprise", "free": "Free"}.get(sub)


def auth_method() -> tuple[str | None, str]:
    """(method, detail) without any network call."""
    if config.get_secret("claude_oauth_token"):
        return "oauth_token", "Long-lived token stored in Harness Maxxing"
    if config.get_secret("anthropic_api_key"):
        return "api_key", "API key stored in Harness Maxxing"
    where = credentials_where()
    if where == "damaged":
        return None, "The `claude login` file is empty or damaged"
    if where:
        sub = plan_name()
        return "credentials", ("Signed in with `claude` on this server" + (" (macOS Keychain)" if where == "keychain"
                                                                           else "") + (f" ({sub} plan)" if sub else ""))
    return None, "Not connected"


def detect(text: str | None) -> str | None:
    """The auth error line found in a CLI output, or None."""
    if not text:
        return None
    m = AUTH_ERROR.search(text)
    if not m:
        return None
    a = text.rfind("\n", 0, m.start()) + 1
    b = text.find("\n", m.end())
    return text[a: b if b >= 0 else len(text)].strip()[:300] or m.group(0)


def _read(p: Path) -> object:
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError, RecursionError):      # "[[[[…" nested past the parser's limit
        return None


def _write(p: Path, data: dict) -> None:
    """Atomic, safe across processes (a pid-named temporary file)."""
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
        try:
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, p)
        except BaseException:
            tmp.unlink(missing_ok=True)                 # never a temporary file left behind
            raise
    except (OSError, TypeError, ValueError):            # a value JSON cannot hold: nothing written
        pass


def last() -> dict:
    d = _read(state_file())
    return d if isinstance(d, dict) else {}


def _at(rec: dict) -> float:
    """The `at` of a stored record, 0 when it is not a finite number (a hand-edited "x", NaN)."""
    v = rec.get("at")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else 0.0


def _epoch(v: object) -> float | None:
    """Claude Code's `credential_expires_at` ("2026-11-18T21:05:20.730Z") -> epoch."""
    if not isinstance(v, str) or not v:
        return None
    try:
        from . import workspace_time
        return workspace_time.to_ts(v, workspace_time.UTC)      # a machine stamp: no offset = UTC
    except (ValueError, OverflowError):
        return None


def record(ok: bool, error: str | None = None, source: str = "turn", ends: object = None) -> None:
    """Remember the outcome of a real call (atomic, safe across processes). `ends`: the `credential_expires_at`
    of Claude Code's result (2.1.318+), the day a stored `claude` sign-in stops working."""
    data = {"ok": bool(ok), "at": time.time(), "error": None if ok else (error or "unknown error")[:400],
            "source": source, "method": auth_method()[0]}
    if data["method"] == "credentials" and keychain_read():
        data["who"] = _who(credentials())                # the Keychain has no mtime: whose sign-in was checked
    end = _epoch(ends) if data["method"] == "credentials" else None
    if end is not None:
        data["ends"] = end
    _write(state_file(), data)


def forget() -> None:
    state_file().unlink(missing_ok=True)


def _relevant(rec: dict, method: str | None) -> bool:
    """A result counts for the current method, and not when the credentials changed afterwards."""
    if not rec or rec.get("method") != method:
        return False
    if method == "credentials" and keychain_read():
        return rec.get("who") == _who(credentials())    # another `claude /login` since then: not verified
    if method == "credentials":
        try:
            if credentials_file().stat().st_mtime > _at(rec):
                return False                           # `claude /login` again since then
        except OSError:
            return False
    return True


def status() -> dict:
    """{ok, method, detail, checked_at, error, ends_at}: ok = a method is configured and the last real call
    with it did not fail on authentication (checked_at None = not verified yet). ends_at: the epoch a stored
    `claude` sign-in ends, as its last real call said (None: another method, or not said)."""
    method, detail = auth_method()
    rec = last()
    out = {"ok": method is not None, "method": method, "detail": detail, "checked_at": None, "error": None,
           "ends_at": None}
    if method is None or not _relevant(rec, method):
        return out
    out["checked_at"] = _at(rec) or None
    if isinstance(rec.get("ends"), (int, float)) and not isinstance(rec["ends"], bool) and math.isfinite(rec["ends"]):
        out["ends_at"] = float(rec["ends"])
    if rec.get("ok") is False:
        err = rec.get("error") or "unknown error"
        prefix = "Last test failed" if rec.get("source") == "test" else "Claude sign-in failed"
        out.update(ok=False, error=err, detail=f"{prefix}: {err}")
    return out


def ending(st: dict, now: float | None = None) -> str | None:
    """"2026-11-18 22:05" when the sign-in of `status()` works and ends within ENDS_WARN_S, else None."""
    end = st.get("ends_at")
    if not st.get("ok") or not end or end - (now or time.time()) > ENDS_WARN_S:
        return None
    from . import crons                                  # the workspace time zone, not the server's clock
    return datetime.fromtimestamp(end, crons.tz()).strftime("%Y-%m-%d %H:%M")


def needs_check(now: float | None = None) -> bool:
    """True when a method is configured and no real call verified it in the last CHECK_EVERY_S."""
    method, _ = auth_method()
    if method is None:
        return False
    rec = last()
    now = now or time.time()
    return not _relevant(rec, method) or now - _at(rec) > CHECK_EVERY_S


# ---- plan limits seen in the turns -----------------------------------------------------------
# Claude Code prints a `rate_limit_event` in its stream-json (subscription only): the utilization (0..1) and
# reset time of the 5-hour and 7-day windows. The runner keeps the last one; reading it costs no call.

def limits_file() -> Path:
    return config.STATE / "claude-limits.json"


def record_limits(info: object) -> None:
    wins = info.get("unifiedWindows") if isinstance(info, dict) else None
    if not isinstance(wins, dict):
        return
    data: dict = {"at": time.time()}
    for key in ("five_hour", "seven_day"):
        w = wins.get(key)
        if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)) and math.isfinite(w["utilization"]):
            data[key] = {"utilization": float(w["utilization"]), "resets_at": w.get("resetsAt")}
    if len(data) == 1:
        return
    _write(limits_file(), data)
    try:                                                # the plan alert (Settings -> Usage -> Alerts): no extra call
        from . import usage_alerts
        usage_alerts.plan_check(data)
    except Exception:  # noqa: BLE001 - an alert never breaks a turn
        log.exception("plan alert failed")


def limits(now: float | None = None) -> dict | None:
    """The last limits seen in a turn, as /api/usage gives them ({available, five_hour, seven_day, seen_at}):
    pct 0-100, resets_at in Unix seconds; a window whose reset time has passed is back to 0. None = never seen."""
    d = _read(limits_file())
    if not isinstance(d, dict):
        return None
    now = time.time() if now is None else now
    out: dict = {"available": False, "five_hour": None, "seven_day": None, "source": "turn", "seen_at": None}
    at = d.get("at")
    if isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at):
        out["seen_at"] = at                             # a hand-edited "x" / NaN / 1e999 would make /api/usage answer 500
    for key in ("five_hour", "seven_day"):
        w = d.get(key)
        if not isinstance(w, dict):
            continue
        reset = w.get("resets_at") if isinstance(w.get("resets_at"), (int, float)) else None
        if reset is not None and not (math.isfinite(reset) and 0 <= reset <= 1e11):
            reset = None                                # 1e300 would break every date shown for it
        u = w.get("utilization") or 0
        if not isinstance(u, (int, float)) or not math.isfinite(u):
            continue                                    # NaN / 1e999 would make /api/usage answer 500
        pct = 0.0 if reset is not None and reset <= now else min(max(round(float(u) * 100, 1), 0.0), 100.0)
        out[key] = {"pct": pct, "resets_at": None if reset is not None and reset <= now else reset}
        out["available"] = True
    return out if out["available"] else None
