"""Pilot of a device ("Claude is driving this Mac" banner): set by acting tools, kept past CLAUDE_BUSY_S while the turn
of that session runs, ended by its turn end (state frame with done), a human take or PILOT_IDLE_S without action."""
from __future__ import annotations

import contextlib
import threading


from conftest import wait_for
from maxxing.api import devices as devices_api
from maxxing.devices import hub as hub_mod
from maxxing.devices import asks, turns
from test_devices import CAPS_PC, FakeDevice, _call, _online, _text, _ws, dv  # noqa: F401 - dv: fixture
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


BG = CAPS_PC + ["banner", "bgapp", "bgfront", "tree", "settle"]


@contextlib.contextmanager
def _start_bg(dv, sid="sessbg"):  # noqa: F811
    """A Windows PC whose Link works in apps in the background: (device, device id, turn token)."""
    from test_devices import _pair
    p = _pair(dv, "windows", "pc", BG)
    did = p["device_id"]
    with _ws(dv, p["token"]) as ws:
        dev = FakeDevice(ws, "windows", BG, (2560, 1440)).start()
        _online(dv, did)
        yield dev, did, turns.write_turn(sid, "projects/acme/topics/blog")


def _no_banner(dev, did):
    assert did not in hub_mod.hub().pilot
    assert CLAUDE not in dev.of("state")


def test_work_in_a_background_app_shows_no_banner(dv):  # noqa: F811
    """Keys, typing, elements of an app NOT in front, a batch of them: the person keeps the PC, no "driving" banner."""
    with _start_bg(dv) as (dev, did, tok):
        _call(dv, "sessbg", "screenshot", {"device": did}, tok)
        r = _call(dv, "sessbg", "key", {"device": did, "keys": "ctrl+s", "app": "Notepad"}, tok)
        assert not r.get("isError"), r
        _call(dv, "sessbg", "type", {"device": did, "text": "hi", "app": "Notepad"}, tok)
        _call(dv, "sessbg", "ui_tree", {"device": did, "app": "Notepad"}, tok)
        _call(dv, "sessbg", "set_text", {"device": did, "element": "n1", "text": "x"}, tok)
        _call(dv, "sessbg", "tap_element", {"device": did, "element": "n1"}, tok)
        r = _call(dv, "sessbg", "act", {"device": did, "then": "none", "steps": [
            {"tool": "key", "keys": "enter", "app": "Notepad"}, {"tool": "wait", "s": 0.1},
            {"tool": "set_text", "element": "n1", "text": "y"}]}, tok)
        assert "All 3 steps done" in _text(r), r
        _state_now(dv, did)
        _no_banner(dev, did)
        dv.portal.call(devices_api._turn_end, {"id": "sessbg"}, None)
        assert {"t": "state", "busy": False, "by": None, "done": True} not in dev.of("state")


def test_a_step_in_front_takes_the_pc(dv):  # noqa: F811
    """The same session then needs the screen (a click, keys to the app in front, elements of the front app): banner."""
    with _start_bg(dv) as (dev, did, tok):
        _call(dv, "sessbg", "screenshot", {"device": did}, tok)
        _call(dv, "sessbg", "act", {"device": did, "then": "none", "steps": [
            {"tool": "key", "keys": "enter", "app": "Notepad"}, {"tool": "click", "x": 5, "y": 5}]}, tok)
        assert set(hub_mod.hub().pilot[did]) == {"sessbg"}
        wait_for(lambda: dev.of("state") and dev.of("state")[-1] == CLAUDE, 5)
    with _start_bg(dv, "sessfg") as (dev, did, tok):
        _call(dv, "sessfg", "ui_tree", {"device": did}, tok)                   # the tree of the app in front
        _call(dv, "sessfg", "tap_element", {"device": did, "element": "n1"}, tok)
        assert set(hub_mod.hub().pilot[did]) == {"sessfg"}
    with _start_bg(dv, "sesskey") as (dev, did, tok):
        _call(dv, "sesskey", "screenshot", {"device": did}, tok)
        _call(dv, "sesskey", "key", {"device": did, "keys": "enter"}, tok)    # no app: the app in front
        assert set(hub_mod.hub().pilot[did]) == {"sesskey"}


def test_an_app_named_but_in_front_takes_the_pc(dv):  # noqa: F811
    """Keys or elements for an app the Link finds in front (it says `front`): the screen is taken, banner."""
    with _start_bg(dv, "sessnf") as (dev, did, tok):
        dev.front_app = "Notepad"
        _call(dv, "sessnf", "screenshot", {"device": did}, tok)
        _call(dv, "sessnf", "type", {"device": did, "text": "hi", "app": "Notepad"}, tok)
        assert set(hub_mod.hub().pilot[did]) == {"sessnf"}
    with _start_bg(dv, "sessnt") as (dev, did, tok):
        dev.front_app = "Notepad"
        _call(dv, "sessnt", "ui_tree", {"device": did, "app": "Notepad"}, tok)
        assert did not in hub_mod.hub().pilot
        _call(dv, "sessnt", "set_text", {"device": did, "element": "n1", "text": "x"}, tok)
        assert set(hub_mod.hub().pilot[did]) == {"sessnt"}


def test_waits_only_and_long_background_work_keep_the_right_banner(dv):  # noqa: F811
    with _start_bg(dv, "sesswait") as (dev, did, tok):
        _call(dv, "sesswait", "screenshot", {"device": did}, tok)
        _call(dv, "sesswait", "act", {"device": did, "then": "none", "steps": [{"tool": "wait_change", "s": 0.5,
                                                                               "app": "Notepad"}]}, tok)
        _no_banner(dev, did)
        _call(dv, "sesswait", "screenshot", {"device": did}, tok)
        _call(dv, "sesswait", "click", {"device": did, "x": 5, "y": 5}, tok)
        p = hub_mod.hub().pilot[did]["sesswait"]
        p["last"] -= hub_mod.PILOT_IDLE_S - 5                         # almost forgotten...
        _call(dv, "sesswait", "key", {"device": did, "keys": "a", "app": "Notepad"}, tok)
        p["last"] -= 10                                               # ...work behind of the same turn kept it
        _state_now(dv, did)
        assert "sesswait" in hub_mod.hub().pilot.get(did, {})


def test_a_link_that_cannot_say_front_keeps_the_banner(dv):  # noqa: F811
    """bgapp without bgfront (a Link of before): keys for a named app may land in front, so the banner shows."""
    from test_devices import _pair
    caps = CAPS_PC + ["banner", "bgapp", "tree", "settle"]
    p = _pair(dv, "windows", "pc", caps)
    did = p["device_id"]
    with _ws(dv, p["token"]) as ws:
        FakeDevice(ws, "windows", caps, (2560, 1440)).start()
        _online(dv, did)
        tok = turns.write_turn("sessold", "projects/acme/topics/blog")
        _call(dv, "sessold", "screenshot", {"device": did}, tok)
        _call(dv, "sessold", "key", {"device": did, "keys": "a", "app": "Notepad"}, tok)
        assert set(hub_mod.hub().pilot[did]) == {"sessold"}
