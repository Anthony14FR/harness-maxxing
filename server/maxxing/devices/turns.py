"""The devices of a turn: its token file and its MCP config (written by the runner, so: no heavy imports here).

    <state>/devices/turns/<session>.json        {owner, path, token, at}     (0600; removed when the turn ends)
    <state>/devices/turns/<session>.mcp.json    the --mcp-config of the turn (0600)

The server trusts the folder of that file, never one sent by the turn (POST /api/devices/mcp/<session>, Bearer token);
which devices it may use is checked again on every call (devices.visible), so a device removed or an access narrowed
applies at once.
"""
from __future__ import annotations

import time
from pathlib import Path

from .. import config
from .. import turn_files as tf
from . import MCP_NAME, turns_dir

SID_RE = tf.SID_RE


def turn_file(sid: str) -> Path:
    return tf.turn_file(turns_dir(), sid)


def owner_of(path: str) -> str:
    from .. import agents
    p = (path or "").strip("/")
    return f"agent:{p}" if agents.is_agent_path(p) else f"session:{p}"


def write_turn(sid: str, path: str, token: str | None = None) -> str:
    """`token`: the one a claude process kept from the previous turn was given (its MCP server still sends it)."""
    return tf.write(turns_dir(), sid, {"owner": owner_of(path), "path": (path or "").strip("/"), "at": time.time()},
                    token)


def end_turn(sid: str) -> None:
    tf.end(turns_dir(), sid)


def read_turn(sid: str) -> dict | None:
    return tf.read(turns_dir(), sid, lambda d: "path" in d)


def check_turn(sid: str, token: str) -> dict | None:
    return tf.check(read_turn(sid), token)


def turn_alive(sid: str) -> bool:
    """Its file is there and its session is running (a crashed runner may leave the file)."""
    if read_turn(sid) is None:
        return False
    from ..sessions import store
    m = store.read(sid)
    return bool(m) and m.get("state") == "running"


def clear_turns() -> None:
    """At server start: turns of a previous run are over (their runner removes them; a crash may not)."""
    tf.clear(turns_dir())


def mcp_config(sid: str, path: str, token: str | None = None) -> str:
    """The MCP config file (0600) giving the turn the device tools (devices_mcp.py, stdio)."""
    from .. import devices_mcp
    token = write_turn(sid, path, token)
    env = {"MAXXING_DEVICES_URL": f"http://{config.local_host()}:{config.local_port()}/api/devices/mcp/{sid}",
           "MAXXING_DEVICES_TOKEN": token, "MAXXING_SESSION": sid}
    return tf.write_mcp(turns_dir(), sid, MCP_NAME, devices_mcp.__file__, env)
