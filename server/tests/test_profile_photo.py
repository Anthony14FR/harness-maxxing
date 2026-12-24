"""Profile photo (Settings -> Profile): kept on this server, shown to Team contacts (maxxing/profile_photo.py)."""
from __future__ import annotations

import hashlib

from maxxing import config, profile_photo, teampeer

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 64
LEA = "http://127.0.0.1:8802"
ME = "http://127.0.0.1:8801"


def _put(client, data: bytes):
    return client.put("/api/settings/profile/photo", content=data, headers={"Content-Type": "application/octet-stream"})


def test_own_photo_is_stored_served_kept_and_removed(client):
    r = _put(client, PNG)
    assert r.status_code == 200
    v = hashlib.sha256(PNG).hexdigest()[:16]
    assert r.json()["photo"] == v and r.json()["photo_url"] == f"/api/settings/profile/photo?v={v}"
    got = client.get(r.json()["photo_url"])
    assert got.status_code == 200 and got.content == PNG and got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"
    # the pseudo can change: the photo stays
    assert client.put("/api/settings/profile", json={"name": "Léa", "color": "teal", "emoji": "🔥"}).json()["photo"] == v
    assert client.get("/api/team").json()["people"]["me"]["photo_url"].endswith(v)
    assert client.delete("/api/settings/profile/photo").json()["photo"] == ""
    assert client.get("/api/settings/profile/photo").status_code == 404
    assert not profile_photo.own_path().exists()


def test_only_small_jpeg_png_or_webp(client):
    assert _put(client, b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>').status_code == 400
    assert _put(client, b"GIF89a" + b"\x00" * 20).status_code == 400
    assert _put(client, b"").status_code == 400
    assert _put(client, JPEG[:4] + b"\x00" * (profile_photo.PHOTO_MAX + 1)).status_code == 400
    assert client.get("/api/settings/profile").json()["photo"] == ""
    assert _put(client, b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 30).status_code == 200
    client.cookies.clear()
    assert client.get("/api/settings/profile/photo").status_code == 401
    assert _put(client, PNG).status_code == 401


def _contact(monkeypatch, status="accepted", photo=""):
    monkeypatch.setenv("MAXXING_TEAM_INSECURE", "1")
    for table in ("_fails", "_hits", "_nonces"):
        monkeypatch.setattr(teampeer, table, {})
    config.update_config(public_url=ME, team_page=True)
    key = b"k" * 32
    with teampeer._lock:                    # the outbox thread writes peers.json too
        doc = teampeer._load()
        doc["peers"][LEA] = {"key": teampeer._b64(key), "status": status, "name": "Lea", "photo": photo}
        teampeer._save(doc)
    return key


def test_a_contact_gets_our_photo_with_a_signed_request_only(client, monkeypatch):
    key = _contact(monkeypatch)
    path = "/api/team-peer/photo"
    assert client.get(path).status_code == 401
    h = teampeer._sign(key, "GET", path, LEA, ME, b"")
    assert client.get(path, headers=h).status_code == 404                  # no photo yet
    _put(client, JPEG)
    h = teampeer._sign(key, "GET", path, LEA, ME, b"")
    r = client.get(path, headers=h)
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert client.get(path, headers=teampeer._sign(b"x" * 32, "GET", path, LEA, ME, b"")).status_code == 403
    # a request not answered yet proves nothing: no photo
    _contact(monkeypatch, status="request")
    assert client.get(path, headers=teampeer._sign(key, "GET", path, LEA, ME, b"")).status_code == 404


def test_the_profile_sent_to_contacts_carries_the_photo_version(client, monkeypatch):
    _contact(monkeypatch)
    v = _put(client, PNG).json()["photo"]
    assert teampeer._profile()["photo"] == v
    assert teampeer._clean_profile({"name": "x", "photo": "../../etc"})["photo"] == ""
    assert teampeer._clean_profile({"name": "x"})["photo"] == ""          # a server before the photos


class _Resp:
    def __init__(self, status, data):
        self.status_code, self._data = status, data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_bytes(self, n=None):
        yield self._data


class _Http:
    def __init__(self, data, status=200):
        self.data, self.status, self.calls = data, status, []

    def stream(self, method, url, headers, **kw):
        self.calls.append((method, url, headers))
        return _Resp(self.status, self.data)


def test_a_contacts_photo_is_fetched_once_per_version_and_checked(client, monkeypatch):
    v = hashlib.sha256(PNG).hexdigest()[:16]
    key = _contact(monkeypatch, photo=v)
    http = _Http(PNG)
    monkeypatch.setattr(teampeer, "_http", lambda: http)
    monkeypatch.setattr(profile_photo, "_failed", {})
    person = client.get("/api/team").json()["people"][teampeer.pid(LEA)]
    assert person["photo_url"] == f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}"
    r = client.get(person["photo_url"])
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    method, url, h = http.calls[0]
    assert (method, url) == ("GET", LEA + "/api/team-peer/photo")
    assert h["X-Team-Sig"] == teampeer._mac(key, "GET", "/api/team-peer/photo", ME, LEA, h["X-Team-Time"], h["X-Team-Nonce"],
                                            hashlib.sha256(b"").hexdigest())
    assert client.get(person["photo_url"]).status_code == 200 and len(http.calls) == 1   # cached
    # another version: bytes that do not match it, or not an image, are refused and not asked again at once
    v2 = hashlib.sha256(JPEG).hexdigest()[:16]
    _contact(monkeypatch, photo=v2)
    http.data = PNG
    url2 = f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v2}"
    assert client.get(url2).status_code == 404
    assert client.get(url2).status_code == 404 and len(http.calls) == 2
    # a version it does not have, a bad id: nothing asked
    assert client.get(f"/api/team/people/{teampeer.pid(LEA)}/photo?v={'0' * 16}").status_code == 404
    assert client.get("/api/team/people/..%2F..%2Fx/photo?v=" + v).status_code == 404
    assert len(http.calls) == 2
    profile_photo._failed.clear()
    http.data = JPEG
    assert client.get(url2).status_code == 200
    assert sorted(p.name for p in (config.STATE / "team" / "photos").iterdir()) == [f"{teampeer.pid(LEA)}-{v2}"]


def test_a_slow_or_doubled_photo_fetch_never_holds_the_server(client, monkeypatch):
    v = hashlib.sha256(PNG).hexdigest()[:16]
    _contact(monkeypatch, photo=v)
    http = _Http(PNG)
    monkeypatch.setattr(teampeer, "_http", lambda: http)
    monkeypatch.setattr(profile_photo, "_failed", {})
    url = f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}"
    key = f"{teampeer.pid(LEA)}-{v}"
    profile_photo._busy.add(key)                 # already being fetched by another request: no second download
    try:
        assert client.get(url).status_code == 404 and http.calls == []
    finally:
        profile_photo._busy.discard(key)
    monkeypatch.setattr(teampeer, "PHOTO_DEADLINE", -1)     # past the deadline for the whole photo: dropped
    assert client.get(url).status_code == 404 and len(http.calls) == 1
    assert not (config.STATE / "team" / "photos").exists() or not any((config.STATE / "team" / "photos").iterdir())


def test_two_photos_sent_at_once_keep_the_file_and_its_version_together(client):
    import threading
    pngs = [PNG + bytes([i]) * 8 for i in range(2)]
    errors = []

    def send(data):
        for _ in range(30):
            try:
                if _put(client, data).status_code != 200:
                    errors.append("status")
            except Exception as e:                           # noqa: BLE001 - any failure is the bug
                errors.append(repr(e))
    threads = [threading.Thread(target=send, args=(d,)) for d in pngs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    v = client.get("/api/settings/profile").json()["photo"]
    assert hashlib.sha256(profile_photo.own_path().read_bytes()).hexdigest()[:16] == v
    assert not list(profile_photo.own_path().parent.glob("*.part"))


def test_a_photo_removed_during_an_upload_never_leaves_a_version_without_its_file(client, monkeypatch):
    import threading
    import time
    assert _put(client, PNG).status_code == 200
    real, saving = profile_photo.save, threading.Event()

    def slow(data):
        v = real(data)
        saving.set()
        time.sleep(0.3)                                      # the file is there, the version not yet written
        return v
    monkeypatch.setattr(profile_photo, "save", slow)
    t = threading.Thread(target=_put, args=(client, JPEG))
    t.start()
    assert saving.wait(5)
    client.delete("/api/settings/profile/photo")
    t.join()
    p = client.get("/api/settings/profile").json()
    assert not p["photo_url"] or client.get(p["photo_url"]).status_code == 200


def test_failed_photo_fetches_are_not_remembered_for_strangers_nor_forever(client, monkeypatch):
    import time
    v = hashlib.sha256(PNG).hexdigest()[:16]
    _contact(monkeypatch, photo=v)
    monkeypatch.setattr(teampeer, "_http", lambda: _Http(JPEG))      # bytes that do not match the version
    monkeypatch.setattr(profile_photo, "_failed", {})
    for i in range(50):                                              # ids and versions nobody announced
        assert client.get(f"/api/team/people/p_{i:06x}/photo?v={i:016x}").status_code == 404
    assert profile_photo._failed == {}
    profile_photo._failed["p_000001-" + "1" * 16] = time.time() - profile_photo.RETRY_S - 1
    assert client.get(f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}").status_code == 404
    assert list(profile_photo._failed) == [f"{teampeer.pid(LEA)}-{v}"]   # the stale entry purged


def test_a_lone_surrogate_in_the_pseudo_is_a_400_not_a_500(client):
    import json
    before = client.get("/api/settings/profile").json()
    for field in ("name", "emoji"):
        body = {"name": "Léa", "color": "", "emoji": "", field: "\ud800"}
        r = client.put("/api/settings/profile", content=json.dumps(body), headers={"content-type": "application/json"})
        assert r.status_code == 400
    assert client.get("/api/settings/profile").json() == before


def _cache_files():
    d = config.STATE / "team" / "photos"
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def _fetched(client, monkeypatch, data, v):
    monkeypatch.setattr(teampeer, "_http", lambda: _Http(data))
    monkeypatch.setattr(profile_photo, "_failed", {})
    return client.get(f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}")


def test_a_download_finished_late_never_puts_back_a_replaced_or_removed_photo(client, monkeypatch):
    import threading
    v = hashlib.sha256(PNG).hexdigest()[:16]
    v2 = hashlib.sha256(JPEG).hexdigest()[:16]
    _contact(monkeypatch, photo=v)
    monkeypatch.setattr(profile_photo, "_failed", {})
    started, release = threading.Event(), threading.Event()

    class Slow(_Http):
        def stream(self, method, url, headers, **kw):
            started.set()
            assert release.wait(5)
            return super().stream(method, url, headers, **kw)
    monkeypatch.setattr(teampeer, "_http", lambda: Slow(PNG))
    url = f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}"
    for now_announced in (v2, ""):                       # replaced by a newer version, then removed
        started.clear()
        release.clear()
        got = []
        t = threading.Thread(target=lambda: got.append(client.get(url).status_code))
        t.start()
        assert started.wait(5)
        teampeer.receive(LEA, {"type": "profile", "profile": {"name": "Lea", "photo": now_announced}})
        release.set()
        t.join()
        assert got == [404] and _cache_files() == []
        _contact(monkeypatch, photo=v)


def test_a_full_cache_disk_makes_the_photo_unavailable_not_a_server_error(client, monkeypatch):
    import errno
    import tempfile
    v = hashlib.sha256(PNG).hexdigest()[:16]
    _contact(monkeypatch, photo=v)
    monkeypatch.setattr(teampeer, "_http", lambda: _Http(PNG))
    monkeypatch.setattr(profile_photo, "_failed", {})
    url = f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}"
    real = tempfile.mkstemp

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(tempfile, "mkstemp", full)
    assert client.get(url).status_code == 404 and _cache_files() == []
    assert not profile_photo._busy and not teampeer._lock._depth       # nothing left held
    monkeypatch.setattr(tempfile, "mkstemp", real)
    assert client.get(url).status_code == 200


def test_a_forgotten_contacts_photo_is_deleted_and_never_served(client, monkeypatch):
    v = hashlib.sha256(PNG).hexdigest()[:16]
    _contact(monkeypatch, photo=v)
    assert _fetched(client, monkeypatch, PNG, v).status_code == 200
    assert _cache_files() == [f"{teampeer.pid(LEA)}-{v}"]
    monkeypatch.setattr(teampeer, "_deliver_now", lambda *a, **k: True)
    teampeer.forget(LEA)
    assert _cache_files() == []
    # a copy left on disk (a server before this fix) is not served for someone we do not know
    d = config.STATE / "team" / "photos"
    (d / f"{teampeer.pid(LEA)}-{v}").write_bytes(PNG)
    assert client.get(f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}").status_code == 404


def test_a_removed_or_replaced_photo_drops_the_old_copy(client, monkeypatch):
    v = hashlib.sha256(PNG).hexdigest()[:16]
    _contact(monkeypatch, photo=v)
    assert _fetched(client, monkeypatch, PNG, v).status_code == 200
    teampeer.receive(LEA, {"type": "profile", "profile": {"name": "Lea", "photo": ""}})
    assert _cache_files() == []
    assert client.get(f"/api/team/people/{teampeer.pid(LEA)}/photo?v={v}").status_code == 404
    # another contact's photo is not touched
    other = "https://other.example.com"
    doc = teampeer._load()
    doc["peers"][other] = {"key": teampeer._b64(b"o" * 32), "status": "accepted", "photo": v}
    teampeer._save(doc)
    d = config.STATE / "team" / "photos"
    (d / f"{teampeer.pid(other)}-{v}").write_bytes(PNG)
    teampeer.receive(LEA, {"type": "profile", "profile": {"name": "Lea", "photo": v}})
    assert _cache_files() == [f"{teampeer.pid(other)}-{v}"]


def test_a_group_members_photo_follows_its_changes_and_goes_with_the_group(client, monkeypatch):
    _contact(monkeypatch, status="group")
    doc = teampeer._load()
    doc["peers"][LEA] = {"status": "group", "name": "Lea", "photo": "", "group_keys": {"g_one": teampeer._b64(b"g" * 32)}}
    teampeer._save(doc)
    v = hashlib.sha256(PNG).hexdigest()[:16]
    # the creator's roster fills a photo we did not have (member seen before 2.0.0a132), never adds a stranger
    teampeer.add_group_peers("g_one", [(LEA, None, {"name": "Renamed", "photo": v}),
                                       ("https://stranger.example.com", None, {"photo": v})])
    peers = teampeer.peers()
    assert peers[LEA]["photo"] == v and peers[LEA]["name"] == "Lea" and "https://stranger.example.com" not in peers
    assert _fetched(client, monkeypatch, PNG, v).status_code == 200
    # the member changes its photo: it tells us through its group key, only the photo is taken
    v2 = hashlib.sha256(JPEG).hexdigest()[:16]
    teampeer.receive(LEA, {"type": "profile", "chat": "g_one", "profile": {"name": "Evil", "photo": v2}}, scope="g_one")
    assert teampeer.peers()[LEA]["photo"] == v2 and teampeer.peers()[LEA]["name"] == "Lea"
    assert _cache_files() == []
    # an event for another group with this key is refused
    import pytest
    with pytest.raises(teampeer.PeerError):
        teampeer.receive(LEA, {"type": "profile", "chat": "g_two", "profile": {"photo": v}}, scope="g_one")
    assert _fetched(client, monkeypatch, JPEG, v2).status_code == 200
    teampeer.drop_chat_keys("g_one")                 # we left the last group shared with her
    assert LEA not in teampeer.peers() and _cache_files() == []


def test_an_old_group_roster_never_brings_back_a_photo_the_member_removed(client, monkeypatch):
    _contact(monkeypatch, status="group")
    doc = teampeer._load()
    doc["peers"][LEA] = {"status": "group", "name": "Lea", "photo": "", "group_keys": {"g_one": teampeer._b64(b"g" * 32)}}
    teampeer._save(doc)
    a, b = "a" * 16, "b" * 16
    roster = [(LEA, None, {"name": "Lea", "photo": a})]
    teampeer.add_group_peers("g_one", roster)                  # nothing heard from her yet: the roster fills it
    assert teampeer.peers()[LEA]["photo"] == a
    for photo in (b, ""):                                      # she replaces, then removes her photo
        teampeer.receive(LEA, {"type": "profile", "chat": "g_one", "profile": {"photo": photo}}, scope="g_one")
        teampeer.add_group_peers("g_one", roster)              # a late roster still carries the first one
        assert teampeer.peers()[LEA]["photo"] == photo
    # removed before the roster was ever read: the same
    doc = teampeer._load()
    doc["peers"][LEA] = {"status": "group", "name": "Lea", "photo": "", "group_keys": {"g_one": teampeer._b64(b"g" * 32)}}
    teampeer._save(doc)
    teampeer.receive(LEA, {"type": "profile", "chat": "g_one", "profile": {"photo": ""}}, scope="g_one")
    teampeer.add_group_peers("g_one", roster)
    assert teampeer.peers()[LEA]["photo"] == ""


def test_two_profile_changes_at_once_leave_the_last_one_to_deliver(client, monkeypatch):
    import threading
    import time
    _contact(monkeypatch)
    monkeypatch.setattr(teampeer, "_wake", threading.Event())
    config.update_config(profile={"name": "First", "color": "zinc", "emoji": ""})
    real, read, release = teampeer._profile, threading.Event(), threading.Event()

    def slow():
        p = real()
        if p["name"] == "Second":
            read.set()
            release.wait(2)                      # the first sharing stops right after reading its profile
        return p
    monkeypatch.setattr(teampeer, "_profile", slow)
    config.update_config(profile={"name": "Second"})
    one = threading.Thread(target=teampeer.share_profile)
    one.start()
    assert read.wait(5)
    config.update_config(profile={"name": "Third"})
    two = threading.Thread(target=teampeer.share_profile)
    two.start()
    time.sleep(0.3)
    release.set()
    one.join()
    two.join()
    assert [o["event"]["profile"]["name"] for o in teampeer._load()["outbox"]] == ["Third"]


def test_leaving_one_of_two_shared_groups_keeps_the_waiting_photo_update(client, monkeypatch):
    _contact(monkeypatch, status="group")
    monkeypatch.setattr(teampeer, "_wake", __import__("threading").Event())
    keys = {"g_one": teampeer._b64(b"1" * 32), "g_two": teampeer._b64(b"2" * 32)}

    def waiting(left):
        doc = teampeer._load()
        doc["peers"][LEA] = {"status": "group", "name": "Lea", "group_keys": dict(keys)}
        doc["outbox"] = []
        teampeer._save(doc)
        teampeer.share_profile()
        queued = [o["chat"] for o in teampeer._load()["outbox"] if o["to"] == LEA]
        for chat in left:
            teampeer.drop_group_key(LEA, chat)
        return queued, [o for o in teampeer._load()["outbox"] if o["to"] == LEA]
    (first,), _ = waiting([])
    other = "g_two" if first == "g_one" else "g_one"
    for left in (first, other):                          # the group the update was queued for, or the other one
        _, (o,) = waiting([left])
        stays = other if left == first else first
        assert o["chat"] == stays and o["event"]["chat"] == stays and o["event"]["type"] == "profile"
        assert teampeer._key_to(LEA, o["chat"]) == teampeer._unb64(keys[stays])
    waiting(["g_one", "g_two"])
    assert LEA not in teampeer.peers()                    # no group left: forgotten, the entry fails with no_key


def test_our_photo_reaches_group_members_who_are_not_contacts(client, monkeypatch):
    _contact(monkeypatch)
    doc = teampeer._load()
    member = "https://member.example.com"
    doc["peers"][member] = {"status": "group", "group_keys": {"g_one": teampeer._b64(b"g" * 32)}}
    teampeer._save(doc)
    monkeypatch.setattr(teampeer._wake, "set", lambda: None)
    v = _put(client, PNG).json()["photo"]
    out = {o["to"]: o["event"] for o in teampeer._load()["outbox"]}
    assert out[LEA]["profile"]["photo"] == v and "chat" not in out[LEA]
    assert out[member] == {"type": "profile", "chat": "g_one", "profile": {"photo": v}}


def test_sharing_the_profile_with_many_group_members_writes_team_json_once(client, monkeypatch):
    _contact(monkeypatch)
    doc = teampeer._load()
    for i in range(300):
        doc["peers"][f"https://m{i}.example.com"] = {"status": "group", "group_keys": {"g_one": teampeer._b64(b"g" * 32)}}
    teampeer._save(doc)
    monkeypatch.setattr(teampeer._wake, "set", lambda: None)
    writes, real = [], config.write_json

    def write_json(path, *a, **k):
        if path == teampeer._path():
            writes.append(1)
        return real(path, *a, **k)
    monkeypatch.setattr(config, "write_json", write_json)
    teampeer.share_profile()
    assert len(writes) == 1
    out = teampeer._load()["outbox"]
    assert len(out) == 301 and len({o["id"] for o in out}) == 301


def test_jpeg_with_stray_byte_before_sof_slips_past_the_pixel_limit(mx):
    """A stray byte between two markers made dimensions() give up (None = small) while libjpeg skips it and
    decodes the whole image: the byte is skipped the same way, so the size limit holds."""
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0\x00\x11\x08" + (5000).to_bytes(2, "big") + (5000).to_bytes(2, "big") + b"\x03" + b"\x00" * 9
    jpeg = b"\xff\xd8" + app0 + b"\x00" + sof + b"\xff\xd9"
    assert profile_photo.dimensions(jpeg) == (5000, 5000) and profile_photo.oversized(jpeg)
    try:
        profile_photo.save(jpeg)
        raise AssertionError("a 5000 px JPEG was accepted")
    except ValueError as e:
        assert str(e) == "too_large"


def _fail_photo_settings(monkeypatch):
    real = config.update_config

    def failing(**changes):
        if "photo" in (changes.get("profile") or {}):
            raise OSError(28, "No space left on device")
        return real(**changes)
    monkeypatch.setattr(config, "update_config", failing)
    return real


def test_a_failed_settings_write_keeps_the_announced_photo_and_its_bytes(client, monkeypatch):
    import pytest
    red = _put(client, PNG).json()["photo"]
    real = _fail_photo_settings(monkeypatch)
    with pytest.raises(OSError):
        _put(client, JPEG)                                      # replace: the file must go back
    assert profile_photo.own_path().read_bytes() == PNG
    assert client.get("/api/settings/profile").json()["photo"] == red
    assert client.get(f"/api/settings/profile/photo?v={red}").content == PNG
    with pytest.raises(OSError):
        client.delete("/api/settings/profile/photo")            # remove: the announced photo must still exist
    assert client.get(f"/api/settings/profile/photo?v={red}").status_code == 200
    monkeypatch.setattr(config, "update_config", real)
    blue = _put(client, JPEG).json()["photo"]                   # a retry works
    assert blue != red and client.get(f"/api/settings/profile/photo?v={blue}").content == JPEG


def test_a_failed_first_photo_leaves_no_file_behind(client, monkeypatch):
    import pytest
    _fail_photo_settings(monkeypatch)
    with pytest.raises(OSError):
        _put(client, PNG)
    assert not profile_photo.own_path().exists()


def test_an_old_photo_address_never_gets_the_new_bytes_in_an_immutable_cache(client):
    a = _put(client, PNG).json()["photo"]
    b = _put(client, JPEG).json()["photo"]
    late = client.get(f"/api/settings/profile/photo?v={a}")
    assert late.status_code == 404 and "immutable" not in late.headers.get("cache-control", "")
    ok = client.get(f"/api/settings/profile/photo?v={b}")
    assert ok.content == JPEG and "immutable" in ok.headers["cache-control"]
    assert _put(client, PNG).json()["photo"] == a               # back to the first photo: its address is right again
    assert client.get(f"/api/settings/profile/photo?v={a}").content == PNG
    assert client.get(f"/api/settings/profile/photo?v={b}").status_code == 404


def test_turning_team_on_shares_the_profile_changed_while_it_was_off(client, monkeypatch):
    sent = []
    monkeypatch.setattr(teampeer, "share_profile", lambda: sent.append(1))
    config.update_config(team_page=False)
    client.put("/api/settings/profile", json={"name": "Céline", "color": "", "emoji": ""})
    assert not sent                                             # off: nothing is shared
    assert client.put("/api/settings", json={"team_page": True}).status_code == 200
    assert sent == [1]
    client.put("/api/settings", json={"team_page": True})       # already on: no second send
    assert sent == [1]
