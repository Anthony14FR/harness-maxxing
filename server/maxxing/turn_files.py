"""The token files of a turn, shared by the browser (browser/turns.py) and the devices (devices/turns.py):

    <folder>/<session>.json        the turn: its token and what the server trusts about it   (0600)
    <folder>/<session>.mcp.json    the --mcp-config of the turn                             (0600)

Only the mechanics live here (paths, read, write, removal, token check, clean-up at start); what a valid file holds
and how long a turn lives stay in each module. Written by the runner, so: no heavy imports here.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import sys
from collections.abc import Callable
from pathlib import Path

from . import config

SID_RE = re.compile(r"^[A-Za-z0-9_-]{6,80}\Z")


def turn_file(folder: Path, sid: str) -> Path:
    if not SID_RE.match(sid or ""):
        raise ValueError("bad session id")
    return folder / f"{sid}.json"


def write(folder: Path, sid: str, data: dict, token: str | None) -> str:
    """Write the turn's file with `token` (a new one when None) -> the token."""
    token = token or secrets.token_urlsafe(32)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    config.write_json(turn_file(folder, sid), {**data, "token": token}, mode=0o600)
    return token


def end(folder: Path, sid: str) -> None:
    try:
        f = turn_file(folder, sid)
    except ValueError:
        return
    f.unlink(missing_ok=True)
    f.with_suffix(".mcp.json").unlink(missing_ok=True)


def read(folder: Path, sid: str, valid: Callable[[dict], bool]) -> dict | None:
    try:
        d = json.loads(turn_file(folder, sid).read_text())
        return d if isinstance(d, dict) and d.get("token") and valid(d) else None
    except (OSError, ValueError, RecursionError):       # RecursionError: JSON nested too deep
        return None


def check(d: dict | None, token: str) -> dict | None:
    """`d` (read()) when `token` is its token."""
    if d and token and hmac.compare_digest(str(d["token"]).encode(), token.encode()):
        return d
    return None


def clear(folder: Path) -> None:
    """At server start: turns of a previous run are over (their runner removes them; a crash may not)."""
    if not folder.is_dir():
        return
    from .sessions import store
    for f in folder.glob("*.json"):
        sid = f.name.split(".", 1)[0]
        m = store.read(sid) if store.is_valid_id(sid) else None
        if not m or m.get("state") != "running":
            f.unlink(missing_ok=True)


def write_mcp(folder: Path, sid: str, name: str, script: str, env: dict) -> str:
    """The turn's MCP config file (0600): the stdio server `script` (run isolated, -I) as `name`."""
    spec = {"type": "stdio", "command": sys.executable, "args": ["-I", str(Path(script).resolve())], "env": env}
    f = turn_file(folder, sid).with_suffix(".mcp.json")
    config.write_json(f, {"mcpServers": {name: spec}}, mode=0o600)
    return str(f)
