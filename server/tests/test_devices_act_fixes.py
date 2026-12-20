"""`act` batches, wait_change, set_text, the banner state and the MCP timeouts: one regression test per fix of the
Harness Link review (a batch held against other sessions, stopped by a cancelled turn, failing on a failed settle,
never emptying a field by a missing argument, reported as an error when it stops, no stale coordinates after a failed
final look, the final tree of the app the batch worked in, 17 caps kept, no banner after a take or a look)."""
from __future__ import annotations

import threading
import time

from conftest import wait_for
from maxxing import devices_mcp
from maxxing.devices import hub as hub_mod
from maxxing.devices import tools, turns
from test_devices import CAPS_PC, T, FakeDevice, _call, _online, _pair, _text, _ws, dv  # noqa: F401 - the fixture

NEW = CAPS_PC + ["settle", "modules", "banner", "tree", "bgapp"]
# what Harness Link 0.4.0 announces on a Mac with every function (link/backend.go capsList): 17 caps, banner last
FULL = ["screen", "input", "apps", "tree", "bgapp", "relay", "exec", "files", "pty", "compute", "bundles", "local",
        "update", "follow", "settle", "modules", "banner"]


def _mac(dv, caps=NEW, name="mac"):  # noqa: F811
    p = _pair(dv, os_name="darwin", name=name, caps=caps)
    assert dv.put(f"/api/devices/{p['device_id']}", json={"mode": "control"}).status_code == 200
    return p


def test_a_batch_holds_the_device_against_another_session(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        ta, tb = turns.write_turn("sess21", T), turns.write_turn("sess22", T)
        _call(dv, "sess21", "screenshot", {"device": did}, ta)
        _call(dv, "sess22", "screenshot", {"device": did}, tb)
        out = {}
        th = threading.Thread(target=lambda: out.update(r=_call(dv, "sess21", "act", {"device": did, "then": "none", "steps": [
            {"tool": "key", "keys": "home"}, {"tool": "wait", "s": 1.5}, {"tool": "key", "keys": "enter"}]}, ta)))
        th.start()
        wait_for(lambda: d.of("input"), 5)
        hub_mod.hub().used_by[did]["at"] -= hub_mod.CLAUDE_BUSY_S + 1     # its last action looks old: still held
        r = _call(dv, "sess22", "key", {"device": did, "keys": "tab"}, tb)
        assert r.get("isError") and "another session" in _text(r), r
        th.join(10)
        assert "All 3 steps done" in _text(out["r"])
        assert [m["keys"] for m in d.of("input")] == ["home", "enter"]
        assert did not in hub_mod.hub().held


def test_a_cancelled_turn_stops_the_batch(dv, monkeypatch):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess23", T)
        _call(dv, "sess23", "screenshot", {"device": did}, tok)
        monkeypatch.setattr(turns, "turn_alive", lambda sid: False)       # cancelled while the first step ran
        r = _call(dv, "sess23", "act", {"device": did, "steps": [
            {"tool": "key", "keys": "home"}, {"tool": "key", "keys": "enter"}]}, tok)
        assert r.get("isError") and "turn ended" in _text(r), r
        assert [m["keys"] for m in d.of("input")] == ["home"]


def test_a_failed_wait_change_stops_the_batch(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess24", T)
        _call(dv, "sess24", "screenshot", {"device": did}, tok)
        d.errors["settle"] = ("not_found", "Notes is not running")
        r = _call(dv, "sess24", "act", {"device": did, "steps": [
            {"tool": "wait_change", "s": 1, "app": "Notes"}, {"tool": "key", "keys": "enter"}]}, tok)
        assert r.get("isError") and "0 of 2 steps done" in _text(r) and "Stopped at step 1" in _text(r), r
        assert not d.of("input")
        d.errors["settle"] = ("unsupported", 'unknown request "settle"')  # a Link that does not know it: a plain wait
        r = _call(dv, "sess24", "act", {"device": did, "then": "none", "steps": [{"tool": "wait_change", "s": 0.5}]}, tok)
        assert not r.get("isError") and "All 1 steps done" in _text(r), r


def test_set_text_without_text_never_empties_the_field(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess25", T)
        _call(dv, "sess25", "ui_tree", {"device": did}, tok)
        r = _call(dv, "sess25", "act", {"device": did, "steps": [{"tool": "key", "keys": "tab"},
                                                                {"tool": "set_text", "element": "n2"}]}, tok)
        assert r.get("isError") and "step 2 (set_text): text missing (nothing was done)" in _text(r), r
        r = _call(dv, "sess25", "set_text", {"device": did, "element": "n2"}, tok)
        assert r.get("isError") and "text" in _text(r)
        assert not d.of("set_text") and not d.of("input")
        r = _call(dv, "sess25", "set_text", {"device": did, "element": "n2", "text": ""}, tok)    # "" empties it
        assert not r.get("isError") and d.of("set_text")[-1]["text"] == ""


def test_a_stopped_batch_is_an_error_and_then_none_takes_no_picture(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess26", T)
        _call(dv, "sess26", "screenshot", {"device": did}, tok)
        shots = len(d.of("shot"))
        r = _call(dv, "sess26", "act", {"device": did, "then": "none", "steps": [
            {"tool": "key", "keys": "tab"}, {"tool": "click", "x": 99999, "y": 1}]}, tok)
        assert r.get("isError") and "1 of 2 steps done" in _text(r), r
        assert len(d.of("shot")) == shots
        assert _call(dv, "sess26", "click", {"device": did, "x": 1, "y": 1}, tok).get("isError")   # look first
        acts = dv.get("/api/devices").json()["actions"]
        assert next(a for a in acts if a["tool"] == "act")["ok"] is False


def test_a_failed_final_look_voids_the_coordinates(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess27", T)
        _call(dv, "sess27", "screenshot", {"device": did}, tok)
        d.errors["shot"] = ("failed", "no picture")
        r = _call(dv, "sess27", "act", {"device": did, "steps": [{"tool": "key", "keys": "enter"}]}, tok)
        assert "no new look" in _text(r)
        del d.errors["shot"]
        r = _call(dv, "sess27", "click", {"device": did, "x": 1, "y": 1}, tok)
        assert r.get("isError") and "without a screenshot" in _text(r), r
        assert not [m for m in d.of("input") if m.get("a") == "click"]


def test_the_final_tree_is_of_the_app_of_the_batch(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess28", T)
        _call(dv, "sess28", "screenshot", {"device": did}, tok)
        _call(dv, "sess28", "act", {"device": did, "then": "tree", "steps": [{"tool": "type", "text": "hi", "app": "Notes"}]},
              tok)
        assert d.of("tree")[-1].get("app") == "Notes"
        _call(dv, "sess28", "ui_tree", {"device": did, "app": "TextEdit"}, tok)    # elements of an app in the background
        _call(dv, "sess28", "act", {"device": did, "then": "tree", "steps": [{"tool": "set_text", "element": "n2",
                                                                              "text": "x"}]}, tok)
        assert d.of("tree")[-1].get("app") == "TextEdit"
        _call(dv, "sess28", "act", {"device": did, "then": "tree", "app": "Mail", "steps": [{"tool": "key", "keys": "a"}]}, tok)
        assert d.of("tree")[-1].get("app") == "Mail"
        _call(dv, "sess28", "act", {"device": did, "then": "tree", "steps": [{"tool": "key", "keys": "a"}]}, tok)
        assert "app" not in d.of("tree")[-1]                                       # nothing named: the app in front


def test_long_tools_wait_long_in_the_mcp_bridge():
    assert "act" in devices_mcp.LONG_TOOLS and "module" in devices_mcp.LONG_TOOLS
    assert devices_mcp.ASK_TIMEOUT_S > tools.MODULE_INSTALL_S


def test_seventeen_caps_keep_the_banner(dv):  # noqa: F811
    p = _mac(dv, FULL)
    assert "banner" in next(x for x in dv.get("/api/devices").json()["devices"] if x["id"] == p["device_id"])["caps"]
    with _ws(dv, p["token"]) as ws:
        FakeDevice(ws, "darwin", FULL).start()
        _online(dv, p["device_id"])
        assert "banner" in hub_mod.hub().conn(p["device_id"]).hello["caps"]


def test_a_take_and_a_look_never_show_the_banner(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess29", T)
        _call(dv, "sess29", "ui_tree", {"device": did}, tok)                        # a look only
        h = hub_mod.hub()
        dv.portal.call(h._state, h.conns[did])
        assert not [s for s in d.of("state") if s.get("by") == "claude"]
        assert dv.get("/api/devices").json()["devices"][0]["claude"]               # still shown as in use in Harness
        _call(dv, "sess29", "click", {"device": did, "x": 1, "y": 1}, tok)
        wait_for(lambda: d.of("state") and d.of("state")[-1].get("by") == "claude", 5)
        dv.portal.call(h.take, did, 1)
        dv.portal.call(h.release, did, 1)                                          # handed back at once
        wait_for(lambda: d.of("state")[-1] == {"t": "state", "busy": False, "by": None}, 5)


def test_android_gets_no_module_request_and_an_old_link_no_settle(dv):  # noqa: F811
    p = _pair(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess30", T)
        r = _call(dv, "sess30", "module", {"device": did, "action": "list"}, tok)
        assert r.get("isError") and "phone" in _text(r)
        t0 = time.time()
        r = _call(dv, "sess30", "act", {"device": did, "then": "none", "steps": [{"tool": "wait_change", "s": 0.5}]}, tok)
        assert not r.get("isError") and time.time() - t0 >= 0.45
        r = _call(dv, "sess30", "wait", {"device": did, "s": 0.5, "change": True}, tok)
        assert not r.get("isError")
        assert not d.of("settle") and not d.of("module_list")


def test_an_element_given_as_id_is_tapped(dv):  # noqa: F811
    p = _mac(dv)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        did = p["device_id"]
        _online(dv, did)
        tok = turns.write_turn("sess31", T)
        _call(dv, "sess31", "ui_tree", {"device": did}, tok)
        r = _call(dv, "sess31", "act", {"device": did, "then": "tree", "steps": [{"tool": "tap_element", "id": "n2"}]}, tok)
        assert not r.get("isError") and "All 1 steps done" in _text(r), r
        r = _call(dv, "sess31", "tap_element", {"device": did, "id": "n2"}, tok)
        assert not r.get("isError"), r
        assert len(d.of("tap_node")) == 2
