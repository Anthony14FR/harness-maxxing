"""Pilot of a device ("Claude is driving this Mac" banner): set by acting tools, kept past CLAUDE_BUSY_S while the turn
of that session runs, ended by its turn end (state frame with done), a human take or PILOT_IDLE_S without action."""
from __future__ import annotations

import contextlib
import threading


from conftest import wait_for
from maxxing.api import devices as devices_api
from maxxing.devices import hub as hub_mod
from maxxing.devices import asks, turns
from test_devices import CAPS_PC, FakeDevice, _call, _online, _ws, dv  # noqa: F401 - dv: fixture
from test_devices_reliability import _pc

CLAUDE = {"t": "state", "busy": True, "by": "claude", "accent": "violet"}   # no look chosen: Harness violet
DONE = {"t": "state", "busy": False, "by": None, "done": True}


@contextlib.contextmanager
def _start(dv, sid="sessp1"):  # noqa: F811
    """A connected PC and the turn token of session `sid`: (device, device id, turn token)."""
    p, did, _ = _pc(dv)
    with _ws(dv, p["token"]) as ws:
        dev = FakeDevice(ws, "windows", CAPS_PC + ["banner"], (2560, 1440)).start()
        _online(dv, did)
        yield dev, did, turns.write_turn(sid, "projects/acme/topics/blog")


def _state_now(dv, did):  # noqa: F811
    h = hub_mod.hub()
    dv.portal.call(h._state, h.conns[did])


def test_acting_starts_a_pilot_and_a_look_does_not(dv):  # noqa: F811
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "screenshot", {"device": did}, tok)
        assert did not in hub_mod.hub().pilot
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        assert set(hub_mod.hub().pilot[did]) == {"sessp1"}


def test_state_stays_claude_past_15s_while_piloting(dv):  # noqa: F811
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        hub_mod.hub().claude_at[did] -= hub_mod.CLAUDE_BUSY_S + 1
        _state_now(dv, did)
        wait_for(lambda: dev.of("state")[-1] == CLAUDE, 5)


def test_turn_end_sends_done(dv):  # noqa: F811
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        dv.portal.call(devices_api._turn_end, {"id": "sessp1"}, None)     # the callback registered at startup
        wait_for(lambda: dev.of("state") and dev.of("state")[-1] == DONE, 5)
        assert did not in hub_mod.hub().pilot
        _state_now(dv, did)
        assert dev.of("state")[-1] == DONE                                 # nothing more said: not busy any more


def test_turn_end_of_another_session_keeps_the_pilot(dv):  # noqa: F811
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        dv.portal.call(hub_mod.hub().turn_ended, "sessother")
        assert set(hub_mod.hub().pilot[did]) == {"sessp1"}
        assert dev.of("state")[-1] == CLAUDE


def test_human_take_ends_pilot_without_done(dv):  # noqa: F811
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        dv.portal.call(hub_mod.hub().take, did, 1)
        assert did not in hub_mod.hub().pilot
        wait_for(lambda: dev.of("state")[-1] == {"t": "state", "busy": True, "by": "human"}, 5)
        assert DONE not in dev.of("state")


def test_idle_600s_ends_pilot_without_done(dv):  # noqa: F811
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        h = hub_mod.hub()
        h.pilot[did]["sessp1"]["last"] -= hub_mod.PILOT_IDLE_S + 1
        h.claude_at[did] -= hub_mod.CLAUDE_BUSY_S + 1
        _state_now(dv, did)
        assert did not in h.pilot
        wait_for(lambda: dev.of("state")[-1] == {"t": "state", "busy": False, "by": None}, 5)


def test_a_second_session_turn_end_is_not_done_while_the_first_still_drives(dv, monkeypatch):  # noqa: F811
    with _start(dv) as (dev, did, tok):
        tok_b = turns.write_turn("sessp2", "projects/acme/topics/blog")
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        hub_mod.hub().used_by[did]["at"] -= hub_mod.CLAUDE_BUSY_S + 1       # a thinks: b may act
        assert not _call(dv, "sessp2", "click", {"device": did, "x": 10, "y": 10}, tok_b).get("isError")
        dv.portal.call(hub_mod.hub().turn_ended, "sessp2")
        assert set(hub_mod.hub().pilot[did]) == {"sessp1"}
        assert DONE not in dev.of("state")
        dv.portal.call(hub_mod.hub().turn_ended, "sessp1")
        wait_for(lambda: dev.of("state")[-1] == DONE, 5)


def test_ask_human_hides_the_banner(dv, monkeypatch):  # noqa: F811
    monkeypatch.setattr(turns, "turn_alive", lambda sid: True)
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        out: list = []
        th = threading.Thread(target=lambda: out.append(_call(
            dv, "sessp1", "ask_human", {"device": did, "message": "Type the SMS code"}, tok)), daemon=True)
        th.start()
        wait_for(lambda: asks.pending(session="sessp1"), 5)
        assert did not in hub_mod.hub().pilot                              # the person is asked to act: no banner
        wait_for(lambda: dev.of("state")[-1] == {"t": "state", "busy": False, "by": None}, 5)
        rid = asks.pending(session="sessp1")[0]["id"]
        dv.post(f"/api/devices/asks/{rid}", json={"action": "skip"})
        th.join(10)
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)   # Claude drives again: banner again
        wait_for(lambda: dev.of("state")[-1] == CLAUDE, 5)


def test_the_banner_takes_the_accent_of_the_look(dv):  # noqa: F811
    assert dv.put("/api/settings/look", json={"theme": "dark", "accent": "green", "tint": "neutral"}).status_code == 200
    with _start(dv) as (dev, did, tok):
        _call(dv, "sessp1", "click", {"device": did, "x": 10, "y": 10}, tok)
        wait_for(lambda: dev.of("state") and dev.of("state")[-1].get("accent") == "green", 5)


def test_live_mode_actions_keep_the_short_tail_and_start_no_pilot(dv):  # noqa: F811
    """Voice Live mode acts through Claude's tool path but no turn ends after it: no pilot, the 15 s tail only."""
    from maxxing.sessions import store as sstore
    from test_devices import T
    m = sstore.new_meta(T, "call")
    sstore.create(m)
    with _start(dv) as (dev, did, _tok):
        r = dv.post(f"/api/devices/live/{m['id']}/act", json={"device": did, "commands": "click 10 10"}).json()
        assert r["ok"]
        assert did not in hub_mod.hub().pilot
        hub_mod.hub().claude_at[did] -= hub_mod.CLAUDE_BUSY_S + 1
        _state_now(dv, did)
        wait_for(lambda: dev.of("state")[-1] == {"t": "state", "busy": False, "by": None}, 5)
