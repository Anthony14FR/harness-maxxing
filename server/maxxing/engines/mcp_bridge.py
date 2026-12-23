"""The MCP servers of a turn for an engine that is not Claude Code. Stdlib only (the helpers run it).

Harness's own servers come with the turn (`contract.mcp_servers(spec)`: the browser, the devices, and with `mcp_auto`
the servers chosen for the turn); when the turn is not restricted (`spec.mcp_strict` False) every server of Settings
-> MCP that Claude Code would load in the folder is added (mcp_auto.candidates: user scope, then local and approved
project ones). `${VAR}` / `${VAR:-default}` in their values are expanded from the turn's environment (the Keys vault).

An agent's forbidden servers (`mcp(<server>)` in `spec.tools_off` or the policy's deny rules) are never given
(sandbox.mcp_allowed).

A server signed in by OAuth in the MCP store (`engines.mcp_store().oauth_tokens()`) gets that
token as an `Authorization` header while it is valid - only a token recorded for the same name AND the same URL.
An expired one that can be renewed is renewed first, by the store (`oauth_renew`: many services give tokens of an hour
or two, which Claude Code renews by itself). One that cannot is not passed: the server is marked "to reconnect" for
that engine (<state>/engines/mcp-auth.json, shown in Settings -> MCP; its Connect button signs in again through Claude
Code, and every engine uses the new token), and the session is told in its instructions.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand(v):
    if isinstance(v, str):
        return _VAR.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), v)
    if isinstance(v, list):
        return [_expand(x) for x in v]
    if isinstance(v, dict):
        return {k: _expand(x) for k, x in v.items()}
    return v


def _tokens() -> list[dict]:
    """The servers' OAuth sign-ins, from the MCP store (engines.mcp_store): [] when there is none."""
    from maxxing import engines
    try:
        return list(engines.mcp_store().oauth_tokens())
    except (engines.McpUnavailable, AttributeError):
        return []


def _token_of(tokens: list[dict], name: str, url) -> dict | None:
    return next((t for t in tokens if t.get("server") == name and _same_url(t.get("url"), url)), None)


def _valid(t: dict) -> bool:
    return bool(t.get("token")) and float(t.get("expires_ms") or 0) > time.time() * 1000 + 60_000


def _renewed(tokens: list[dict], out: dict, cwd: str) -> list[dict]:
    """The sign-ins once the expired ones of these servers were renewed. One turn at a time on this machine, each
    looking again first: a service may accept a renewal only once."""
    from maxxing import config, engines
    late = lambda ts: [n for n, s in out.items() if s.get("url") and (t := _token_of(ts, n, s["url"]))      # noqa: E731
                       and t.get("renewable") and not _valid(t)]
    if not late(tokens):
        return tokens
    try:
        renew = engines.mcp_store().oauth_renew
        with config.ProcessLock("mcp-renew"):
            for name in late(_tokens()):
                renew(name, cwd)
    except (engines.McpUnavailable, AttributeError, OSError):
        pass
    return _tokens()


def _marks_file() -> Path:
    from maxxing import config
    return config.STATE / "engines" / "mcp-auth.json"


def marks() -> dict[str, dict[str, float]]:
    """{server name: {engine: when it was found expired}}."""
    try:
        d = json.loads(_marks_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _mark(engine: str, name: str, on: bool) -> None:
    """Mark (or clear) a server to reconnect for an engine."""
    _mark_all(engine, {name: on})


def _mark_all(engine: str, changes: dict[str, bool]) -> None:
    """Mark (or clear) servers to reconnect for an engine, all at once: read-modify-write under a machine-wide lock
    (two turns at once), one atomic write (unique temp file) - none when nothing changes."""
    from maxxing import config
    now = marks()
    if all(on == (engine in (now.get(name) or {})) for name, on in changes.items()):
        return
    try:
        with config.ProcessLock("mcp-auth"):
            d = marks()
            changed = False
            for name, on in changes.items():
                cur = d.get(name) or {}
                if on == (engine in cur):
                    continue                     # (another turn did it meanwhile: its date kept)
                changed = True
                if on:
                    cur[engine] = time.time()
                else:
                    cur.pop(engine, None)
                if cur:
                    d[name] = cur
                else:
                    d.pop(name, None)
            if changed:
                _marks_file().parent.mkdir(parents=True, exist_ok=True)
                config.write_json(_marks_file(), d)
    except OSError:
        pass


def _same_url(a, b) -> bool:
    """The token's server is this one: same URL (a token without one is never handed to a server of that name)."""
    if not isinstance(a, str) or not a or not isinstance(b, str):
        return False
    return a.rstrip("/") == b.rstrip("/")


def servers(spec, cwd: str, engine: str) -> tuple[dict, list[str]]:
    """({name: {command, args?, env?} | {type, url, headers?}}, [server to reconnect]) for this turn of `engine`."""
    from maxxing.engines import contract
    out: dict = dict(contract.mcp_servers(spec))
    if not spec.mcp_strict:
        try:
            from maxxing import mcp_auto
            try:                                 # no ~/.claude.json yet: the folder's servers still count
                cfg = mcp_auto._read_cfg()        # noqa: SLF001
            except (OSError, ValueError, RecursionError):
                cfg = {}
            users, folder = mcp_auto.candidates(cwd, cfg if isinstance(cfg, dict) else {})
            for s in users + folder:
                out.setdefault(s.name, s.cfg)
        except (OSError, ValueError, RecursionError, ImportError):
            pass
    from maxxing.engines import sandbox
    out = {n: _expand(s) for n, s in sandbox.mcp_allowed(spec, out).items()}
    tokens = _renewed(_tokens(), out, cwd)
    stale: list[str] = []
    changes: dict[str, bool] = {}
    for name, s in list(out.items()):
        if not s.get("url") or any(k.lower() == "authorization" for k in (s.get("headers") or {})):
            continue
        t = _token_of(tokens, name, s["url"])
        if not t:
            continue                                     # a server without sign-in
        if _valid(t):
            s["headers"] = {**(s.get("headers") or {}), "Authorization": f"Bearer {t['token']}"}
            changes[name] = False
        else:
            out.pop(name)
            stale.append(name)
            changes[name] = True
    if changes:
        _mark_all(engine, changes)
    return out, stale


def note(stale: list[str], label: str) -> str:
    """The line added to the engine's instructions when a server needs a new sign-in."""
    if not stale:
        return ""
    return (f"Note: the MCP server(s) {', '.join(stale)} need to be connected again (Settings -> MCP -> Connect) "
            f"before {label} can use them; say so if the task needs them.")
