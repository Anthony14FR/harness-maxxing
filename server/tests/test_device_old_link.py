"""A Harness Link older than 0.4.0 (no `settle`, `modules`, `banner` caps; no `tree` on a Mac) connected to this server:
the tools it lacks answer a clear refusal from the caps of its hello, nothing unknown is sent to it, and what the
0.3.0 release already did keeps working."""
from __future__ import annotations

from conftest import wait_for
from maxxing.devices import tools, turns
from test_device_functions import CAPS_V3
from test_devices import CAPS_PC, T, FakeDevice, _call, _online, _pair, _text, _ws, dv  # noqa: F401 - the fixture

OLD = CAPS_V3 + ["update", "bundles", "follow"]            # what the 0.3.0 release of Harness Link announces
NEW = OLD + ["settle", "modules", "banner", "tree"]        # Harness Link 0.4.0 on a Mac with Accessibility


def _mac(dv, caps, name="mac"):
    p = _pair(dv, os_name="darwin", name=name, caps=caps)
    assert dv.put(f"/api/devices/{p['device_id']}", json={"mode": "control"}).status_code == 200
    return p


def _refused(r, what):
    t = _text(r)
    assert r.get("isError"), r
    assert tools.MIN_LINK in t and "update Harness Link" in t and what in t, t


def test_old_link_refuses_act_module_and_the_tree_tools(dv):
    p = _mac(dv, OLD)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", OLD).start()
        _online(dv, p["device_id"])
        tok = turns.write_turn("sess01", T)
        _refused(_call(dv, "sess01", "act", {"device": "mac", "steps": [{"tool": "key", "keys": "a"}]}, tok), "`act`")
        _refused(_call(dv, "sess01", "module", {"device": "mac", "action": "list"}, tok), "`module`")
        for tool, a in (("ui_tree", {}), ("tap_element", {"element": "n1"}), ("set_text", {"element": "n2", "text": "x"})):
            r = _call(dv, "sess01", tool, {"device": "mac", **a}, tok)
            assert r.get("isError") and tools.MIN_LINK in _text(r) and "update Harness Link" in _text(r), (tool, r)
        # nothing reached the device: the refusal is the server's
        assert not [m for m in d.got if m.get("t") in ("settle", "tree", "tap_node", "set_text", "module_install",
                                                       "module_remove", "input")]


def test_old_link_keeps_what_0_3_0_did(dv):
    p = _mac(dv, OLD)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", OLD).start()
        _online(dv, p["device_id"])
        tok = turns.write_turn("sess01", T)
        assert not _call(dv, "sess01", "screenshot", {"device": "mac"}, tok).get("isError")
        r = _call(dv, "sess01", "key", {"device": "mac", "keys": "a"}, tok)
        assert not r.get("isError"), r
        assert d.of("input")


def test_new_link_runs_them(dv):
    p = _mac(dv, NEW)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        _online(dv, p["device_id"])
        tok = turns.write_turn("sess01", T)
        r = _call(dv, "sess01", "ui_tree", {"device": "mac"}, tok)
        assert not r.get("isError") and "Send" in _text(r), r
        r = _call(dv, "sess01", "act", {"device": "mac", "then": "none", "steps": [{"tool": "key", "keys": "a"}]}, tok)
        assert not r.get("isError"), r


def test_app_in_the_background_needs_a_mac_with_harness_link_0_4_0(dv):
    """`app` (type, key, ui_tree in an app not in front) only on a Mac whose Link announces it: an older Link or
    another system would ignore it and the keys would land in the app in front."""
    p = _mac(dv, OLD)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", OLD).start()
        _online(dv, p["device_id"])
        tok = turns.write_turn("sess01", T)
        for tool, a in (("key", {"keys": "cmd+w"}), ("type", {"text": "hi"})):
            _refused(_call(dv, "sess01", tool, {"device": "mac", "app": "Safari", **a}, tok), "background")
        assert not d.of("input")
    lin = _pair(dv, os_name="linux", name="box", caps=CAPS_PC + ["settle", "modules", "banner"])
    assert dv.put(f"/api/devices/{lin['device_id']}", json={"mode": "control"}).status_code == 200
    with _ws(dv, lin["token"]) as ws:
        d = FakeDevice(ws, "linux", CAPS_PC + ["settle", "modules", "banner"]).start()
        _online(dv, lin["device_id"])
        tok = turns.write_turn("sess02", T)
        r = _call(dv, "sess02", "key", {"device": "box", "keys": "ctrl+w", "app": "Firefox"}, tok)
        assert r.get("isError") and "Wayland" in _text(r) and "too old" in _text(r), r   # a Linux Link without "bgapp"
        r = _call(dv, "sess02", "act", {"device": "box", "then": "none",
                                        "steps": [{"tool": "type", "text": "x", "app": "Firefox"}]}, tok)
        assert "0 of 1" in _text(r) and "too old" in _text(r), r      # act tells the step that stopped it
        assert not d.of("input")
    a = _pair(dv)
    assert dv.put(f"/api/devices/{a['device_id']}", json={"mode": "control"}).status_code == 200
    with _ws(dv, a["token"]) as ws:
        d = FakeDevice(ws).start()
        _online(dv, a["device_id"])
        r = _call(dv, "sess03", "ui_tree", {"device": "Pixel 7", "app": "Chrome"})
        assert r.get("isError") and "computer only" in _text(r), r
        assert not d.of("tree")


def test_new_mac_link_takes_app_in_the_background(dv):
    p = _mac(dv, NEW)
    with _ws(dv, p["token"]) as ws:
        d = FakeDevice(ws, "darwin", NEW).start()
        _online(dv, p["device_id"])
        tok = turns.write_turn("sess01", T)
        r = _call(dv, "sess01", "key", {"device": "mac", "keys": "cmd+w", "app": "Safari", "look": False}, tok)
        assert not r.get("isError"), r
        assert d.of("input")[-1]["app"] == "Safari"


def test_windows_and_linux_links_with_bgapp_take_app_in_the_background(dv):
    """Windows (UI Automation) and Linux X11 (AT-SPI) Links that announce "bgapp" get `app` like a Mac."""
    for os_name, name in (("windows", "pc"), ("linux", "box")):
        caps = CAPS_PC + ["settle", "modules", "banner", "bgapp"]
        p = _pair(dv, os_name=os_name, name=name, caps=caps)
        assert dv.put(f"/api/devices/{p['device_id']}", json={"mode": "control"}).status_code == 200
        with _ws(dv, p["token"]) as ws:
            d = FakeDevice(ws, os_name, caps).start()
            _online(dv, p["device_id"])
            tok = turns.write_turn("sess0" + name, T)
            r = _call(dv, "sess0" + name, "type", {"device": name, "text": "hi", "app": "Notepad", "look": False}, tok)
            assert not r.get("isError"), r
            assert d.of("input")[-1]["app"] == "Notepad"


def test_android_is_not_judged_by_the_computer_caps(dv):
    """Harness Link for Android has its own caps: ui_tree works there from its `tree` cap, as before."""
    p = _pair(dv)
    assert dv.put(f"/api/devices/{p['device_id']}", json={"mode": "control"}).status_code == 200
    with _ws(dv, p["token"]) as ws:
        FakeDevice(ws).start()
        _online(dv, p["device_id"])
        r = _call(dv, "sess01", "ui_tree", {"device": "Pixel 7"})
        assert not r.get("isError") and "Send" in _text(r), r


def test_state_frames_carry_banner_fields_only_with_the_cap(dv):
    """The accent and `done` fields of the banner are not sent to a Link that does not announce `banner`."""
    for caps, banner in ((OLD, False), (NEW, True)):
        p = _mac(dv, caps, name="m" + str(banner))
        with _ws(dv, p["token"]) as ws:
            d = FakeDevice(ws, "darwin", caps).start()
            _online(dv, p["device_id"])
            _call(dv, "sess02", "key", {"device": "m" + str(banner), "keys": "a"})
            wait_for(lambda: d.of("state"), 5)
            fr = d.of("state")[0]
            assert fr.get("busy") is True and fr.get("by") == "claude"
            assert ("accent" in fr) is banner, fr


def test_turn_end_sends_done_only_with_the_banner_cap(dv):
    """The end of a turn is a plain busy=False state for a Link without `banner` (what beta sent), with `done` otherwise."""
    from maxxing.api import devices as devices_api
    for caps, banner in ((OLD, False), (NEW, True)):
        name = "e" + str(banner)
        p = _mac(dv, caps, name=name)
        sid = "sessend" + str(int(banner))
        with _ws(dv, p["token"]) as ws:
            d = FakeDevice(ws, "darwin", caps).start()
            _online(dv, p["device_id"])
            _call(dv, sid, "key", {"device": name, "keys": "a"})
            dv.portal.call(devices_api._turn_end, {"id": sid}, None)
            wait_for(lambda: d.of("state") and d.of("state")[-1].get("busy") is False, 5)
            fr = d.of("state")[-1]
            assert fr == {"t": "state", "busy": False, "by": None, **({"done": True} if banner else {})}, fr
