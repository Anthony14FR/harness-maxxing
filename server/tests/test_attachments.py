"""Attachments (maxxing/attachments.py): same file kept once, files never sent, Settings -> Attachments rules,
archived / trashed sessions, "File expired" (files/stat `gone`), the Disk space part."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from maxxing import attachments, cleanup, config, trash
from maxxing.sessions import store

from conftest import wait_idle

DAY = 86400


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(attachments, "_usage", {"at": 0.0, "data": None})   # another test's workspace
    monkeypatch.setattr(attachments, "_hashes", {})


def _up(client, topic, name="a.bin", data=b"hello world"):
    r = client.post("/api/uploads", params={"path": topic}, files=[("file", (name, data, "application/octet-stream"))])
    assert r.status_code == 200, r.text
    return r.json()["files"][0]["path"]


def _age(path, days):
    t = time.time() - days * DAY
    os.utime(path, (t, t))


def _backdate_upload(path, hours):
    st = attachments._state()
    st["uploads"][path][0] = time.time() - hours * 3600
    attachments._write("state.json", st)


def _items(client):
    return [i for i in client.get("/api/trash").json()["items"] if i["kind"] == "attachments"]


def _on(first_done=True):
    config.update_config(attachments_cleanup=True)
    st = attachments._state()
    st["first_done"] = first_done
    attachments._write("state.json", st)


def test_settings_off_by_default_and_checked(client):
    s = client.get("/api/settings").json()
    assert s["attachments_cleanup"] is False
    assert (s["attachments_voice_hours"], s["attachments_image_hours"], s["attachments_big_days"],
            s["attachments_big_mb"]) == (0, 24, 7, 20)
    r = client.put("/api/settings", json={"attachments_big_mb": 0})
    assert r.status_code == 400 and r.json()["error"] == "invalid_attachments_big_mb"
    r = client.put("/api/settings", json={"attachments_cleanup": True, "attachments_big_days": 3})
    assert r.status_code == 200 and r.json()["attachments_cleanup"] and r.json()["attachments_big_days"] == 3
    a = client.get("/api/attachments").json()
    assert a["attachments_cleanup"] is True and "usage" in a


def test_same_file_sent_twice_is_kept_once(client, topic, mx):
    p1 = _up(client, topic, "a.bin", b"same bytes")
    p2 = _up(client, topic, "b.bin", b"same bytes")
    p3 = _up(client, topic, "c.bin", b"other bytes")
    assert p2 == p1 and p3 != p1
    assert sorted(f.name for f in Path(p1).parent.iterdir()) == ["a.bin", "c.bin"]
    assert attachments._state()["uploads"][p1][1] == 2          # shared by two uploads: a discard keeps it
    assert client.post("/api/attachments/discard", json={"paths": [p1]}).json()["deleted"] == []
    assert Path(p1).exists()


def test_discard_only_fresh_unsent_uploads(client, topic, mx):
    fresh = _up(client, topic, "fresh.txt", b"fresh")
    sent = _up(client, topic, "sent.txt", b"sent")
    s = client.post("/api/sessions", json={"path": topic, "message": "see NOTOOL", "attachments": [sent]}).json()
    wait_idle(client, s["id"])
    other = Path(fresh).parent / "by-hand.txt"                  # not an upload (written by Claude, the user...)
    other.write_text("x")
    outside = mx["ws"] / topic / "notes.md"
    outside.write_text("x")
    r = client.post("/api/attachments/discard", json={"paths": [fresh, sent, str(other), str(outside)]}).json()
    assert r["deleted"] == [fresh]
    assert not Path(fresh).exists() and Path(sent).exists() and other.exists() and outside.exists()


def test_sweep_moves_unsent_uploads_to_the_trash(client, topic, mx):
    lost = _up(client, topic, "lost.txt", b"lost")
    kept = _up(client, topic, "draft.txt", b"in a draft")
    young = _up(client, topic, "young.txt", b"young")
    sent = _up(client, topic, "sent.txt", b"sent")
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [sent]}).json()
    wait_idle(client, s["id"])
    for p in (lost, kept, sent):
        _backdate_upload(p, 25)
    assert client.post("/api/attachments/held", json={"paths": [kept]}).json()["held"] == 1
    out = attachments.run_pass()                                # the setting is off: only the hygiene part
    assert out["unsent"] == 1
    assert not Path(lost).exists() and Path(kept).exists() and Path(young).exists() and Path(sent).exists()
    assert sent not in attachments._state()["uploads"]           # sent: no longer an "upload"
    items = _items(client)
    assert len(items) == 1 and items[0]["name"] == "Attachments never sent"
    r = client.post(f"/api/trash/{items[0]['id']}/restore").json()
    assert r["ok"] and Path(lost).read_bytes() == b"lost" and _items(client) == []


def test_rules_need_the_setting_then_first_pass_goes_to_the_trash(client, topic, mx):
    video = _up(client, topic, "clip.mp4", b"v" * 1000)
    zipf = _up(client, topic, "a.zip", b"z" * 1000)
    small = _up(client, topic, "note.txt", b"t" * 1000)
    big = _up(client, topic, "big.bin", b"b" * (2 * 1024 * 1024))
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [video, zipf, small, big]}).json()
    wait_idle(client, s["id"])
    for p in (video, zipf, small, big):
        _age(p, 8)
    attachments.run_pass()
    assert all(Path(p).exists() for p in (video, zipf, small, big))     # off by default
    config.update_config(attachments_cleanup=True, attachments_big_mb=1)
    out = attachments.run_pass()
    assert out["big"] == 3 and Path(small).exists()
    assert not any(Path(p).exists() for p in (video, zipf, big))
    items = _items(client)
    assert len(items) == 1 and items[0]["name"] == "Old attachments"   # the first pass: restorable
    assert attachments._state()["first_done"] is True
    # later passes delete
    again = _up(client, topic, "again.mp4", b"w" * 1000)
    client.post(f"/api/sessions/{s['id']}/messages", json={"text": "y NOTOOL", "attachments": [again]})
    wait_idle(client, s["id"])
    _age(again, 8)
    attachments.run_pass()
    assert not Path(again).exists() and len(_items(client)) == 1
    # a recent big file stays
    fresh = _up(client, topic, "new.mp4", b"n" * 1000)
    client.post(f"/api/sessions/{s['id']}/messages", json={"text": "z NOTOOL", "attachments": [fresh]})
    wait_idle(client, s["id"])
    attachments.run_pass()
    assert Path(fresh).exists()


def test_voice_deleted_once_transcribed_kept_when_it_failed(client, topic, mx):
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL"}).json()
    wait_idle(client, s["id"])
    ok = _up(client, topic, "voice-ok.webm", b"o" * 100)
    bad = _up(client, topic, "voice-bad.webm", b"b" * 100)
    for v, heard in ((ok, {"text": "hello", "error": None}), (bad, {"text": "", "error": "engine down"})):
        store.append_log(s["id"], {"type": "mx_user", "text": "", "attachments": [], "voice": [v], "at": time.time()})
        store.append_log(s["id"], {"type": "mx_voice", **heard, "at": time.time()})
    _age(bad, 30)                                                # a failed one is never a "big" video either
    dict_dir = mx["ws"] / topic / "attachments" / "voice" / "2026-12"
    dict_dir.mkdir(parents=True)
    dictation = dict_dir / "voice-20261201-100000.webm"
    dictation.write_bytes(b"d")
    _on()
    out = attachments.run_pass()
    assert out["voice"] == 2
    assert not Path(ok).exists() and not dictation.exists() and Path(bad).exists()
    # the transcript stays in the session
    evs = client.get(f"/api/sessions/{s['id']}/events").json()["events"]
    assert any(e["type"] == "voice_text" and e["text"] == "hello" for e in evs)


def test_voice_hours(client, topic, mx):
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL"}).json()
    wait_idle(client, s["id"])
    v = _up(client, topic, "voice.webm", b"o" * 100)
    store.append_log(s["id"], {"type": "mx_user", "text": "", "voice": [v], "at": time.time()})
    store.append_log(s["id"], {"type": "mx_voice", "text": "hi", "error": None, "at": time.time()})
    _on()
    config.update_config(attachments_voice_hours=2)
    attachments.run_pass()
    assert Path(v).exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_old_pictures_re_encoded_at_the_same_path(client, topic, mx):
    d = mx["ws"] / topic / "attachments" / "2026-11"
    d.mkdir(parents=True)
    pics = {}
    for ext in ("jpg", "png"):
        p = d / f"photo.{ext}"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=3200x2400", "-frames:v", "1",
                        *(["-q:v", "1"] if ext == "jpg" else []), str(p)], check=True)
        pics[ext] = p
    small = d / "small.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1",
                    str(small)], check=True)
    for p in (*pics.values(), small):
        _age(p, 2)
    before = {k: (p.stat().st_size, p.stat().st_mtime_ns) for k, p in pics.items()}
    _on(first_done=False)
    out = attachments.run_pass()
    assert out["pictures"] == 2
    for k, p in pics.items():
        assert p.exists() and p.stat().st_size < before[k][0] * 0.75
        assert p.stat().st_mtime_ns == before[k][1]             # its age kept
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height,codec_name",
                                "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.strip()
        codec, w, h = probe.split(",")
        assert codec == ("mjpeg" if k == "jpg" else "png") and max(int(w), int(h)) == attachments.IMAGE_PX
    # first pass: the originals wait in the trash; restoring puts them back over the lighter copies
    items = _items(client)
    assert [i["name"] for i in items] == ["Original pictures"]
    assert attachments.run_pass()["pictures"] == 0              # looked at once
    r = client.post(f"/api/trash/{items[0]['id']}/restore").json()
    assert r["ok"] and pics["jpg"].stat().st_size == before["jpg"][0]


def test_archived_session_attachments_to_the_trash_and_back(client, topic, mx):
    _on()
    mine = _up(client, topic, "mine.txt", b"mine")
    shared = _up(client, topic, "shared.txt", b"shared")
    a = client.post("/api/sessions", json={"path": topic, "message": "a NOTOOL", "attachments": [mine, shared]}).json()
    b = client.post("/api/sessions", json={"path": topic, "message": "b NOTOOL", "attachments": [shared]}).json()
    wait_idle(client, a["id"])
    wait_idle(client, b["id"])
    assert client.patch(f"/api/sessions/{a['id']}", json={"archived": True}).status_code == 200
    out = attachments.run_pass()
    assert out["archived"] == 1 and not Path(mine).exists() and Path(shared).exists()   # b still names it
    assert attachments.run_pass()["archived"] == 0
    client.patch(f"/api/sessions/{a['id']}", json={"archived": False})
    assert Path(mine).read_bytes() == b"mine" and _items(client) == []


def test_trashed_session_takes_its_attachments_and_brings_them_back(client, topic, mx):
    _on()
    mine = _up(client, topic, "mine.txt", b"mine")
    s = client.post("/api/sessions", json={"path": topic, "message": "a NOTOOL", "attachments": [mine]}).json()
    wait_idle(client, s["id"])
    assert client.delete(f"/api/sessions/{s['id']}").status_code == 200
    assert not Path(mine).exists()
    sess = [i for i in client.get("/api/trash").json()["items"] if i["kind"] == "session"]
    assert len(sess) == 1 and len(_items(client)) == 1
    assert client.post(f"/api/trash/{sess[0]['id']}/restore").json()["ok"]
    assert Path(mine).read_bytes() == b"mine" and _items(client) == []


def test_trashed_session_with_the_setting_off_keeps_its_files(client, topic, mx):
    mine = _up(client, topic, "mine.txt", b"mine")
    s = client.post("/api/sessions", json={"path": topic, "message": "a NOTOOL", "attachments": [mine]}).json()
    wait_idle(client, s["id"])
    client.delete(f"/api/sessions/{s['id']}")
    _backdate_upload(mine, 30) if mine in attachments._state()["uploads"] else None
    attachments.run_pass()
    assert Path(mine).exists()                                   # named by a session in the trash: not "never sent"


def test_links_and_files_elsewhere_are_never_touched(client, topic, mx, tmp_path):
    d = mx["ws"] / topic / "attachments" / "2026-11"
    d.mkdir(parents=True)
    target = tmp_path / "outside.mp4"
    target.write_bytes(b"x" * 100)
    _age(target, 30)
    (d / "link.mp4").symlink_to(target)
    (mx["ws"] / topic / "attachments" / "linked").symlink_to(tmp_path)
    beside = mx["ws"] / topic / "film.mp4"
    beside.write_bytes(b"y")
    _age(beside, 30)
    _on()
    attachments.run_pass()
    assert target.exists() and (d / "link.mp4").is_symlink() and beside.exists()
    assert attachments.owner_of(d / "link.mp4") is None and attachments.owner_of(beside) is None
    real = d / "real.txt"
    real.write_text("x")
    assert attachments.owner_of(real) == topic


def test_running_session_files_are_left_alone(client, topic, mx):
    v = _up(client, topic, "clip.mp4", b"v" * 100)
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [v]}).json()
    wait_idle(client, s["id"])
    _age(v, 30)
    _on()
    with store.edit(s["id"]) as m:
        m["state"] = "running"
    try:
        attachments.run_pass()
        assert Path(v).exists()
    finally:
        with store.edit(s["id"]) as m:
            m["state"] = "idle"
    attachments.run_pass()
    assert not Path(v).exists()


def test_files_stat_tells_gone_attachments(client, topic, mx):
    p = _up(client, topic, "x.png", b"png")
    gone = str(Path(p).with_name("old.png"))
    r = client.post("/api/files/stat", json={"paths": [p, gone, "/nowhere/else.png"]}).json()
    assert r["gone"] == [gone]                                  # (an existing one is not "gone", outside the files root or not)


def test_usage_and_free_up_space_part(client, topic, mx):
    p = _up(client, topic, "clip.mp4", b"v" * 5000)
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [p]}).json()
    wait_idle(client, s["id"])
    u = client.get("/api/attachments").json()["usage"]
    assert u["total"] >= 5000 and u["owners"][0]["path"] == topic
    _age(p, 8)
    attachments._usage["data"] = None
    part = next(x for x in cleanup.scan(force=True) if x["id"] == "attachments")
    assert part["bytes"] >= 5000 and part["default"] is False and part["items"]
    r = client.post("/api/system/cleanup", json={"parts": ["attachments"]}).json()
    assert not Path(p).exists() and len(_items(client)) == 1     # the setting is off: once, into the trash
    assert config.load_config().get("attachments_cleanup") is False
