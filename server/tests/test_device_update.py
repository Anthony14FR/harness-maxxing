"""A paired computer updates Harness Link from its own server: the offer (button in Settings -> Devices) and the
download with its token (`harness-link update`)."""
from __future__ import annotations

import hashlib

from tests.test_devices import CAPS_PC, FakeDevice, _online, _pair, _ws, dv  # noqa: F401 (fixture)
from tests.conftest import wait_for


def test_a_paired_computer_downloads_the_app_with_its_token(dv, tmp_path, monkeypatch):
    p = _pair(dv, os_name="darwin", name="mac", caps=CAPS_PC)
    (tmp_path / "bins" / "VERSION").write_text("9.9.9\n")
    r = dv.get("/api/devices/update/darwin-arm64", headers={"Authorization": f"Bearer {p['token']}"})
    assert r.status_code == 200
    assert r.content == b"APP-harness-link-darwin-arm64"                          # generic: no pairing trailer
    assert r.headers["x-link-version"] == "9.9.9"
    assert r.headers["x-link-sha256"] == hashlib.sha256(r.content).hexdigest()
    assert dv.get("/api/devices").json()["latest"] == "9.9.9"
    assert dv.get("/api/devices/update/darwin-arm64", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert dv.get("/api/devices/update/darwin-arm64").status_code == 401
    assert dv.get("/api/devices/update/android",
                  headers={"Authorization": f"Bearer {p['token']}"}).status_code == 404


def test_the_offer_reaches_an_app_that_can_update_only(dv, tmp_path):
    (tmp_path / "bins" / "VERSION").write_text("9.9.9")
    old = _pair(dv, os_name="darwin", name="old mac", caps=CAPS_PC)
    assert dv.post(f"/api/devices/{old['device_id']}/update").json()["status"] == "offline"
    with _ws(dv, old["token"]) as ws:
        FakeDevice(ws, os_name="darwin", caps=CAPS_PC).start()
        _online(dv, old["device_id"])
        assert dv.post(f"/api/devices/{old['device_id']}/update").json()["status"] == "unsupported"
    new = _pair(dv, os_name="darwin", name="new mac", caps=CAPS_PC + ["update"])
    with _ws(dv, new["token"]) as ws:
        fd = FakeDevice(ws, os_name="darwin", caps=CAPS_PC + ["update"]).start()
        _online(dv, new["device_id"])
        assert dv.post(f"/api/devices/{new['device_id']}/update").json() == {"status": "sent", "version": "9.9.9"}
        wait_for(lambda: fd.of("update"), 5)
        assert fd.of("update")[0] == {"t": "update", "version": "9.9.9", "install": True}
    phone = _pair(dv, name="Pixel")
    assert dv.post(f"/api/devices/{phone['device_id']}/update").json()["status"] == "unsupported"
    assert dv.post("/api/devices/dev_nope/update").status_code == 404



class _TerminalDevice(FakeDevice):
    """A Harness Link 0.4.1+ whose Terminal function is on."""

    def hello(self) -> None:
        orig = self.ws.send_json
        self.ws.send_json = lambda m: orig({**m, "allow": ["screen", "browser", "terminal"]})
        try:
            super().hello()
        finally:
            self.ws.send_json = orig


def test_the_offer_to_an_app_that_stopped_reading_says_offline(dv, tmp_path, monkeypatch):
    """The send is bounded (SEND_TIMEOUT_S): an app that stopped reading (a paused Windows console) gets "offline",
    not a 500."""
    import asyncio
    from maxxing.devices import hub as hub_mod
    (tmp_path / "bins" / "VERSION").write_text("9.9.9")
    p = _pair(dv, os_name="darwin", name="stuck mac", caps=CAPS_PC + ["update"])
    with _ws(dv, p["token"]) as ws:
        FakeDevice(ws, os_name="darwin", caps=CAPS_PC + ["update"]).start()
        _online(dv, p["device_id"])

        async def stuck(c, fn, data):
            await asyncio.sleep(30)
        monkeypatch.setattr(hub_mod.Hub, "_send", staticmethod(stuck))
        monkeypatch.setattr(hub_mod, "SEND_TIMEOUT_S", 0.5)
        r = dv.post(f"/api/devices/{p['device_id']}/update")
        assert r.status_code == 200 and r.json()["status"] == "offline", r.text

def test_the_update_installs_by_itself_in_control_mode_with_the_terminal_on(dv, tmp_path):
    from maxxing.devices import store
    (tmp_path / "bins" / "VERSION").write_text("9.9.9")
    caps = CAPS_PC + ["update", "autoupdate", "exec"]
    p = _pair(dv, os_name="windows", name="pc", caps=caps)
    did = p["device_id"]
    with _ws(dv, p["token"]) as ws:
        _TerminalDevice(ws, os_name="windows", caps=caps).start()
        _online(dv, did)
        store.update(did, mode="control")
        assert dv.post(f"/api/devices/{did}/update").json()["status"] == "installing"
        store.update(did, mode="view")            # View only: the person types `update` in its window
        assert dv.post(f"/api/devices/{did}/update").json()["status"] == "sent"
    p2 = _pair(dv, os_name="windows", name="pc2", caps=caps)
    with _ws(dv, p2["token"]) as ws:
        FakeDevice(ws, os_name="windows", caps=caps).start()   # Terminal off
        _online(dv, p2["device_id"])
        store.update(p2["device_id"], mode="control")
        assert dv.post(f"/api/devices/{p2['device_id']}/update").json()["status"] == "sent"

def test_local_sha_stale_after_inplace_copy_preserving_mtime(tmp_path, monkeypatch):
    """A new local build of the same size copied over the old one with its date kept (`cp -p`): new hash."""
    import os
    import time

    from maxxing.devices import dist
    bins = tmp_path / "local-bins"
    bins.mkdir()
    monkeypatch.setenv("MAXXING_LINK_BIN_DIR", str(bins))
    monkeypatch.setattr(dist, "FRESH_NS", 0)
    app = bins / dist.TARGETS["linux-amd64"]
    app.write_bytes(b"A" * 64)
    st = app.stat()
    f, _, first = dist.update_file("linux-amd64")
    f.close()
    assert first == hashlib.sha256(b"A" * 64).hexdigest()
    time.sleep(0.01)
    with app.open("r+b") as w:                                  # same inode, same size
        w.write(b"B" * 64)
    os.utime(app, ns=(st.st_atime_ns, st.st_mtime_ns))         # the date kept, as `cp -p` does
    f, _, again = dist.update_file("linux-amd64")
    f.close()
    assert again == hashlib.sha256(b"B" * 64).hexdigest()


def test_local_toctou_sha_vs_sent_file(dv, tmp_path, monkeypatch):
    """A build replacing the file between the hash and the send: the bytes sent are the ones hashed."""
    import os

    from maxxing.devices import dist
    p = _pair(dv, os_name="darwin", name="mac", caps=CAPS_PC)
    real = dist.update_file

    def then_rebuilt(target):                                   # a build lands right after the hash is taken
        got = real(target)
        app = tmp_path / "bins" / dist.TARGETS[target]
        new = app.with_name(app.name + ".new")
        new.write_bytes(b"a newer build")
        os.replace(new, app)
        return got
    monkeypatch.setattr(dist, "update_file", then_rebuilt)
    r = dv.get("/api/devices/update/darwin-arm64", headers={"Authorization": f"Bearer {p['token']}"})
    assert r.status_code == 200
    assert r.headers["x-link-sha256"] == hashlib.sha256(r.content).hexdigest()


def test_local_build_rewritten_in_place_while_sent_keeps_the_announced_sha(tmp_path, monkeypatch):
    """`cp -p` of a smaller build over the same file after the hash: the bytes handed back still match it."""
    from maxxing.devices import dist
    bins = tmp_path / "local-bins"
    bins.mkdir()
    monkeypatch.setenv("MAXXING_LINK_BIN_DIR", str(bins))
    app = bins / dist.TARGETS["linux-amd64"]
    app.write_bytes(b"A" * 4096)
    f, _, sha = dist.update_file("linux-amd64")
    try:
        with app.open("r+b") as w:                              # same inode, rewritten and truncated
            w.write(b"B" * 1000)
            w.truncate()
        sent = f.read()
    finally:
        f.close()
    assert sha == hashlib.sha256(sent).hexdigest() == hashlib.sha256(b"A" * 4096).hexdigest()


def test_local_build_removed_before_open_is_a_404(tmp_path, monkeypatch):
    import pytest

    from maxxing.devices import DevicesError, dist
    bins = tmp_path / "local-bins"
    bins.mkdir()
    monkeypatch.setenv("MAXXING_LINK_BIN_DIR", str(bins))
    app = bins / dist.TARGETS["linux-amd64"]
    app.write_bytes(b"A" * 64)
    real = dist.app_file

    def then_removed(target):                                   # a build script runs `rm` right after the check
        got = real(target)
        got.unlink()
        return got
    monkeypatch.setattr(dist, "app_file", then_removed)
    with pytest.raises(DevicesError) as e:
        dist.update_file("linux-amd64")
    assert e.value.status == 404
