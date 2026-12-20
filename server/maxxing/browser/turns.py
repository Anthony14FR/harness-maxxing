"""The browser of a turn: its token file and its MCP config (written by the runner, so: no heavy imports here).

    <state>/browser/turns/<session>.json    {owner, profile, token, at, sites}   (0600; removed when the turn ends)
    <state>/browser/turns/<session>.mcp.json                     (the --mcp-config of the turn, 0600)

The server trusts the owner and the profile of that file, never ones sent by the turn (POST /api/browser/mcp/<session>, Bearer token).
`sites`: what the turn may open, fixed when it starts (browser.agent_sites: a sandboxed agent's run -> its domains;
null = any public site), so the checks of each page never read the agent again.
"""
from __future__ import annotations

import time
from pathlib import Path

from .. import browser, config
from .. import turn_files as tf

SID_RE = tf.SID_RE


def turn_file(sid: str) -> Path:
    return tf.turn_file(browser.turns_dir(), sid)


def write_turn(sid: str, owner: str, profile: str = browser.MAIN, sites: list[str] | None = None,
               token: str | None = None) -> str:
    """`token`: the one a claude process kept from the previous turn was given (its MCP server still sends it)."""
    return tf.write(browser.turns_dir(), sid, {"owner": owner, "profile": profile, "at": time.time(), "sites": sites},
                    token)


def end_turn(sid: str) -> None:
    tf.end(browser.turns_dir(), sid)


def read_turn(sid: str) -> dict | None:
    return tf.read(browser.turns_dir(), sid, lambda d: bool(d.get("owner")))


def sites_of(turn: dict) -> list[str] | None:
    """The sites of a turn's file (a file written before `sites` existed: read from its agent)."""
    if "sites" in turn:
        v = turn["sites"]
        return [str(x) for x in v] if isinstance(v, list) else None
    return browser.agent_sites(str(turn.get("owner") or ""))


def check_turn(sid: str, token: str) -> dict | None:
    return tf.check(read_turn(sid), token)


def turn_alive(sid: str) -> bool:
    """Its file is there and its session is running (a crashed runner may leave the file)."""
    if read_turn(sid) is None:
        return False
    from ..sessions import store
    m = store.read(sid)
    if m and m.get("state") == "running":
        return True
    if not m or time.time() - float(m.get("updated") or m.get("at") or 0) > 60:
        end_turn(sid)
    return False


def clear_turns() -> None:
    """At server start: turns of a previous run are over (their runner removes them; a crash may not)."""
    tf.clear(browser.turns_dir())


def mcp_config(sid: str, owner: str, profile: str, settings: dict, sites: list[str] | None = None,
               token: str | None = None) -> str:
    """The MCP config file (0600) giving the turn the browser tools + ask_human (browser_mcp.py, stdio)."""
    from .. import browser_mcp
    token = write_turn(sid, owner, profile, sites, token)
    wait = int(settings.get("wait_min") or 30) * 60 if settings.get("ask", True) else 0
    env = {"MAXXING_BROWSER_URL": f"http://{config.local_host()}:{config.local_port()}/api/browser/mcp/{sid}",
           "MAXXING_BROWSER_TOKEN": token, "MAXXING_SESSION": sid, "MAXXING_BROWSER_OWNER": owner,
           "MAXXING_BROWSER_PROFILE": profile,
           "MAXXING_BROWSER_ASKS": str(browser.asks_dir()) if settings.get("ask", True) else "",
           "MAXXING_BROWSER_WAIT": str(wait)}
    if browser.display() == "vnc":                                   # a real window: the link Claude gives to the person
        from . import navs, vnc
        env["MAXXING_BROWSER_VNC"] = vnc.link(profile, navs.of_turn(sid, owner))
    return tf.write_mcp(browser.turns_dir(), sid, browser.MCP_NAME, browser_mcp.__file__, env)
