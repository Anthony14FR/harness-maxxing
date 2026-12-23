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
_REAL_SINCE = attachments._since


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(attachments, "_usage", {"at": 0.0, "data": None})   # another test's workspace
    monkeypatch.setattr(attachments, "_since", lambda p, mt: mt / 1e9)      # tests age files with os.utime (no ctime)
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


# ---- review fixes ------------------------------------------------------------------------------------
def test_same_file_three_times_in_one_upload_returns_a_file_that_exists(client, topic, mx):
    files = [("file", (f"{n}.bin", b"triple", "application/octet-stream")) for n in "abc"]
    r = client.post("/api/uploads", params={"path": topic}, files=files)
    paths = [f["path"] for f in r.json()["files"]]
    assert len(set(paths)) == 1 and Path(paths[0]).read_bytes() == b"triple"
    assert attachments._state()["uploads"][paths[0]][1] == 3
    # another extension is another file, even with the same bytes
    other = _up(client, topic, "a.txt", b"triple")
    assert other != paths[0] and Path(other).exists()


def test_owner_called_attachments(client, mx):
    topic = "projects/attachments/topics/t"
    (mx["ws"] / topic).mkdir(parents=True)
    p = _up(client, topic, "f.bin", b"in a project called attachments")
    assert attachments.owner_of(p) == topic


def test_cleanup_off_unless_a_real_true(mx):
    config.update_config(attachments_cleanup="false", attachments_big_days=True)
    s = attachments.settings()
    assert s["attachments_cleanup"] is False and s["attachments_big_days"] == 7


def test_failed_telegram_voice_note_is_kept(client, topic, mx):
    _on()
    d = mx["ws"] / topic / "attachments" / "voice" / "2026-12"
    d.mkdir(parents=True)
    failed = d / "voice-4242.ogg"                     # saved, transcription failed: in no message
    failed.write_bytes(b"x")
    _age(failed, 2)
    attachments.run_pass()
    assert failed.exists()


def test_a_file_quoted_in_a_message_keeps_it_for_that_session(client, topic, mx):
    _on()
    f = _up(client, topic, "quoted.txt", b"quoted")
    a = client.post("/api/sessions", json={"path": topic, "message": "a NOTOOL", "attachments": [f]}).json()
    b = client.post("/api/sessions", json={"path": topic, "message": f"look 📎 {f} NOTOOL"}).json()
    wait_idle(client, a["id"])
    wait_idle(client, b["id"])
    client.patch(f"/api/sessions/{a['id']}", json={"archived": True})
    attachments.run_pass()
    assert Path(f).exists()                            # b names it in its text


def test_a_queued_file_stays_an_upload(client, topic, mx):
    f = _up(client, topic, "queued.txt", b"queued")
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL"}).json()
    wait_idle(client, s["id"])
    store.update(s["id"], queue=[{"text": "later", "attachments": [f]}])
    attachments.run_pass()
    assert f in attachments._state()["uploads"]        # still discardable once taken back from the queue
    store.update(s["id"], queue=[])
    assert attachments.discard([f]) == [f]


def test_restored_files_are_not_taken_again(client, topic, mx):
    video = _up(client, topic, "clip.mp4", b"v" * 1000)
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [video]}).json()
    wait_idle(client, s["id"])
    _age(video, 8)
    config.update_config(attachments_cleanup=True)
    attachments.run_pass()
    assert not Path(video).exists()
    item = _items(client)[0]
    assert client.post(f"/api/trash/{item['id']}/restore").status_code == 200
    assert Path(video).exists()
    attachments.run_pass()
    assert Path(video).exists()


def test_switching_on_again_goes_to_the_trash_first(client, topic, mx):
    _on()
    client.put("/api/settings", json={"attachments_cleanup": False})
    client.put("/api/settings", json={"attachments_cleanup": True})
    assert not attachments._state().get("first_done")


def test_free_up_space_never_empties_the_copies_it_just_kept(client, topic, mx):
    video = _up(client, topic, "clip.mp4", b"v" * 1000)
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [video]}).json()
    wait_idle(client, s["id"])
    _age(video, 8)
    cleanup.run(["attachments", "trash"])
    assert len(_items(client)) == 1


def _files_in_trash(topic, n, sid):
    t = Path(config.workspace()) / topic / "attachments" / "2026-12"
    t.mkdir(parents=True, exist_ok=True)
    fs = [t / f"f{i}.png" for i in range(n)]
    for f in fs:
        f.write_bytes(b"x")
    item, _ = attachments._to_trash([str(f) for f in fs], "T", sid=sid)
    assert item and not any(f.exists() for f in fs)
    return fs, item


def test_a_restore_from_the_trash_and_a_session_back_at_the_same_time_leave_no_ghost_item(client, topic, mx,
                                                                                          monkeypatch):
    import threading
    fs, item = _files_in_trash(topic, 5, "sid-both")
    real_mkdir, other = Path.mkdir, []

    def mkdir(self, *a, **k):                       # the session comes back while the restore puts its first file back
        if not other and self == fs[0].parent:
            other.append(threading.Thread(target=attachments.restore_for, args=("sid-both",)))
            other[0].start()
            other[0].join(2)                       # it waits for the restore (fixed) or runs through it (bug)
        return real_mkdir(self, *a, **k)
    monkeypatch.setattr(Path, "mkdir", mkdir)
    r = trash.restore(item)
    other[0].join()
    assert r["ok"] and all(f.exists() for f in fs)
    assert not list(trash.trash_dir().glob(item + "*"))       # neither the folder nor its sidecar left behind
    assert not _items(client)


def test_a_file_put_at_its_place_during_a_restore_is_never_overwritten(client, topic, mx, monkeypatch):
    (f,), item = _files_in_trash(topic, 1, "sid-race")
    real_mkdir = Path.mkdir

    def mkdir(self, *a, **k):                       # a new upload lands there after the restore checked the place
        if self == f.parent and not f.exists():
            f.write_bytes(b"NEW UPLOAD")
        return real_mkdir(self, *a, **k)
    monkeypatch.setattr(Path, "mkdir", mkdir)
    try:
        trash.restore(item)
    except trash.TrashError as e:
        assert e.status == 409
    assert f.read_bytes() == b"NEW UPLOAD"
    assert (trash.trash_dir() / item).exists()               # the old file stays in the trash


def test_free_up_space_does_not_count_attachments_moved_to_the_trash_as_freed(client, topic, mx):
    p = _up(client, topic, "clip.mp4", b"v" * 500_000)
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [p]}).json()
    wait_idle(client, s["id"])
    _age(p, 8)
    r = cleanup.run(["attachments"])
    assert not Path(p).exists() and len(_items(client)) == 1   # in the trash, still on the disk
    assert r["freed"] < 500_000                                  # the disk did not get that space back
    assert r["parts"][0]["to_trash"] >= 500_000                 # said apart


def test_a_file_extracted_from_an_archive_keeps_its_old_dates_but_is_not_old(client, topic, monkeypatch):
    # unzip / tar give back the archive's mtime; what counts is when the file arrived here (its ctime)
    monkeypatch.setattr(attachments, "_since", _REAL_SINCE)      # the real age, not the one the other tests fake
    p = _up(client, topic, "holiday.mp4", b"v" * 1000)
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [p]}).json()
    wait_idle(client, s["id"])
    _age(p, 30)                                                  # mtime of 30 days, ctime of now
    _on()
    out = attachments.run_pass()
    assert out["big"] == 0 and Path(p).exists()
    # the same file seen 40 days later by the clock: old, and cleaned
    later = os.stat(p).st_ctime + 40 * DAY
    monkeypatch.setattr(attachments.time, "time", lambda: later)
    out = attachments.run_pass()
    assert out["big"] == 1 and not Path(p).exists(), out


def test_held_is_bounded(client, topic, monkeypatch):
    """The drafts' files kept as held: only real files of ours, and the newest HELD_MAX of them."""
    monkeypatch.setattr(attachments, "HELD_MAX", 2)
    a, b, c = (_up(client, topic, f"{n}.txt", n.encode()) for n in "abc")
    assert client.post("/api/attachments/held", json={"paths": ["/x/attachments/none.txt", "/etc/attachments/y"]}
                       ).json()["held"] == 0
    for p in (a, b, c):
        time.sleep(0.02)
        r = client.post("/api/attachments/held", json={"paths": [p]}).json()
    assert r["held"] == 2 and set(attachments._state()["held"]) == {b, c}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_playlist_named_like_a_picture_never_draws_another_file(tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=800x600", "-frames:v", "1",
                    str(tmp_path / "other.png")], check=True)
    fake = tmp_path / "a.png"
    fake.write_text("ffconcat version 1.0\nfile 'other.png'\n" + "# pad\n" * 200_000)
    assert attachments._slim(str(fake)) is None
    # a real picture still becomes lighter, a "%" in its name included
    for name in ("real.png", "50%02d.png"):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "nullsrc=s=2400x1800,geq=random(1)*255:128:128",
                        "-frames:v", "1", "-update", "1", "-f", "image2pipe", "-c:v", "png", str(tmp_path / "x")], check=True)
        os.replace(tmp_path / "x", tmp_path / name)
        assert attachments._slim(str(tmp_path / name)), name


def test_free_up_space_does_not_announce_what_the_pass_will_never_take(client, topic, mx, monkeypatch):
    # a file put back from the trash is never aged again; a file that just arrived with an old date is not old
    video = _up(client, topic, "clip.mp4", b"v" * 5000)
    s = client.post("/api/sessions", json={"path": topic, "message": "x NOTOOL", "attachments": [video]}).json()
    wait_idle(client, s["id"])
    _age(video, 30)
    assert attachments.due_bytes() == 5000
    config.update_config(attachments_cleanup=True)
    attachments.run_pass(True)
    assert not Path(video).exists()
    assert client.post(f"/api/trash/{_items(client)[0]['id']}/restore").status_code == 200
    _age(video, 30)
    attachments._usage["data"] = None
    assert attachments.due_bytes() == 0
    # arrived now, dated 30 days ago (an extracted archive)
    monkeypatch.setattr(attachments, "_since", _REAL_SINCE)
    other = _up(client, topic, "other.mp4", b"w" * 5000)
    t = client.post("/api/sessions", json={"path": topic, "message": "y NOTOOL", "attachments": [other]}).json()
    wait_idle(client, t["id"])
    _age(other, 30)
    attachments._usage["data"] = None
    assert attachments.due_bytes() == 0


def test_a_quoted_file_with_spaces_keeps_it_for_that_session(client, topic, mx):
    _on()
    f = _up(client, topic, "Rapport final.pdf", b"quoted")
    assert Path(f).name == "Rapport final.pdf"
    a = client.post("/api/sessions", json={"path": topic, "message": "a NOTOOL", "attachments": [f]}).json()
    b = client.post("/api/sessions", json={"path": topic, "message": f"Compare with `{f}` please NOTOOL"}).json()
    wait_idle(client, a["id"])
    wait_idle(client, b["id"])
    client.patch(f"/api/sessions/{a['id']}", json={"archived": True})
    attachments.run_pass()
    assert Path(f).exists()                            # b names it between backticks, spaces and all


def test_paths_with_spaces_are_read_whole_and_in_linear_time():
    p = "/w/proj/attachments/2026-12/Rapport final.pdf"
    assert p in attachments._text_paths(f"look `{p}` ok")
    assert p in attachments._text_paths(f'look "{p}" ok')
    assert p in attachments._text_paths(f"l'ancien `{p}` n'est plus bon")      # an apostrophe opens no quote
    assert p in attachments._text_paths(f"> {p}\nmore")
    assert p in attachments._text_paths(f"x\n{p}\n")
    assert "/w/proj/attachments/2026-12/Rapport" in attachments._text_paths(f"see {p}")   # the old rule stays
    t0 = time.time()
    attachments._text_paths("`/a/attachments/" * 12000 + "\n" + "/attachments/" * 14000 + "/x" * 50000)
    assert time.time() - t0 < 2


def test_refs_read_before_the_spaces_fix_are_read_again(client, topic, mx):
    f = _up(client, topic, "Old name.pdf", b"o")
    s = client.post("/api/sessions", json={"path": topic, "message": f"see `{f}` NOTOOL"}).json()
    wait_idle(client, s["id"])
    refs = {}
    attachments._scan_source(refs, "s", store.log_path(s["id"]))
    assert f in refs["s"]["a"]
    refs["s"].pop("q")                                  # an entry from an older version
    refs["s"]["a"], refs["s"]["off"] = [], os.path.getsize(store.log_path(s["id"]))
    attachments._scan_source(refs, "s", store.log_path(s["id"]))
    assert f in refs["s"]["a"]


def _save_uploads(files, folder, track):
    """What the upload routes do (the real save, then the pending set)."""
    from maxxing.api import sessions
    try:
        return sessions.save_uploads(files, folder, track)
    except TypeError:                                   # (before the pending set existed)
        return sessions.save_uploads(files, folder)


def test_two_identical_files_sent_in_parallel_keep_a_count_and_a_file(client, topic, mx):
    import io
    from fastapi import UploadFile
    save_uploads = _save_uploads
    first = _up(client, topic, "old.pdf", b"other")
    folder = Path(first).parent
    mk = lambda n: [UploadFile(io.BytesIO(b"same pdf bytes"), size=14, filename=n, headers=None)]
    a = save_uploads(mk("a.pdf"), folder, True)      # both saved before either is checked, as parallel requests
    b = save_uploads(mk("b.pdf"), folder, True)
    ra = attachments.after_upload(a)
    rb = attachments.after_upload(b)
    assert Path(ra[0]["path"]).exists() and Path(rb[0]["path"]).exists()
    assert ra[0]["path"] == rb[0]["path"]
    assert attachments._state()["uploads"][ra[0]["path"]][1] == 2     # shared by two uploads: a discard keeps it
    assert attachments.discard([ra[0]["path"]]) == [] and Path(rb[0]["path"]).exists()
    assert not attachments._pending


def test_a_file_already_there_sent_twice_in_parallel_returns_paths_that_exist(client, topic, mx):
    import io
    from fastapi import UploadFile
    save_uploads = _save_uploads
    old = _up(client, topic, "old.pdf", b"same pdf bytes")
    folder = Path(old).parent
    mk = lambda n: [UploadFile(io.BytesIO(b"same pdf bytes"), size=14, filename=n, headers=None)]
    a = save_uploads(mk("n1.pdf"), folder, True)
    b = save_uploads(mk("n2.pdf"), folder, True)
    out = attachments.after_upload(a) + attachments.after_upload(b)
    assert [Path(f["path"]).exists() for f in out] == [True, True]
    assert attachments._state()["uploads"][old][1] == 3


def test_the_pending_uploads_are_forgotten_on_every_way_out(client, topic, mx):
    import io
    from fastapi import UploadFile
    save_uploads = _save_uploads
    folder = Path(_up(client, topic, "x.pdf", b"x")).parent
    big = UploadFile(io.BytesIO(b"y" * 10), size=10, filename="y.pdf", headers=None)
    class Boom(io.BytesIO):
        def read(self, n=-1):
            raise RuntimeError("client gone")
    bad = UploadFile(Boom(b"z"), size=1, filename="z.pdf", headers=None)
    with pytest.raises(RuntimeError):
        save_uploads([big, bad], folder, True)             # the second fails: none stays, none pending
    assert not attachments._pending
    p = save_uploads([big], folder, True)
    assert attachments._pending
    with pytest.raises(ValueError):
        attachments.after_upload([{**p[0], "size": "bad"}])     # an exception in the middle
    assert not attachments._pending
