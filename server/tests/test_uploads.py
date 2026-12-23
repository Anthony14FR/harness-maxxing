"""Upload limits (maxxing/uploads.py): size cap, free-disk reserve, auth before the body is read."""
from __future__ import annotations

from fastapi.testclient import TestClient

from maxxing import config, uploads


def _post(c, folder, data=b"data", **kw):
    return c.post("/api/files/upload", params={"dir": str(folder)},
                  files=[("file", ("up.bin", data, "application/octet-stream"))], **kw)


def test_defaults(mx):
    cfg = config.load_config()
    config.save_config({k: cfg[k] for k in ("workspace", "files_root")})
    assert uploads.limits() == (2048 * uploads.MB, 1024 * uploads.MB)
    config.update_config(upload_max_mb="junk", upload_min_free_mb=-5)
    assert uploads.limits() == (2048 * uploads.MB, 0)


def test_cap_refuses_before_reading(client, mx):
    config.update_config(upload_max_mb=1)
    r = _post(client, mx["files"], b"x" * (3 * uploads.MB))
    assert r.status_code == 413 and r.json()["error"] == "too_large"
    assert not (mx["files"] / "up.bin").exists()
    assert _post(client, mx["files"], b"small").status_code == 200


def test_cap_per_file_in_save_upload(client, mx, monkeypatch):
    # just under the request ceiling (cap + 1 MB of framing) but over the cap for the file itself
    config.update_config(upload_max_mb=1)
    r = _post(client, mx["files"], b"x" * (uploads.MB + 1000))
    assert r.status_code == 413 and r.json()["error"] == "too_large"
    assert not (mx["files"] / "up.bin").exists()


def test_cap_is_per_file_not_per_request(client, mx):
    config.update_config(upload_max_mb=1)
    files = [("file", (f"f{i}.bin", b"x" * (900 * 1024), "application/octet-stream")) for i in range(3)]
    r = client.post("/api/files/upload", params={"dir": str(mx["files"])}, files=files)
    assert r.status_code == 200, r.text
    big = [("file", (f"b{i}.bin", b"x" * (3 * uploads.MB), "application/octet-stream")) for i in range(2)]
    assert client.post("/api/files/upload", params={"dir": str(mx["files"])}, files=big).status_code == 413


def test_a_refused_file_removes_the_ones_saved_before_it(client, mx):
    # all or nothing: a client retrying the request must not find f0.bin kept (and get f0-1.bin)
    config.update_config(upload_max_mb=1)
    r = client.post("/api/files/upload", params={"dir": str(mx["files"])},
                    files=[("file", (f"f{i}.bin", b, "application/octet-stream"))
                           for i, b in enumerate([b"a" * 1000, b"x" * (uploads.MB + 1000)])])
    assert r.status_code == 413 and r.json()["error"] == "too_large"
    assert not (mx["files"] / "f0.bin").exists() and not (mx["files"] / "f1.bin").exists()


def test_cap_while_streaming_without_content_length(client, mx):
    config.update_config(upload_max_mb=1)

    def body():
        for _ in range(uploads.REQUEST_FILES + 2):
            yield b"x" * uploads.MB
    r = client.post("/api/files/upload", params={"dir": str(mx["files"])}, content=body(),
                    headers={"Content-Type": "multipart/form-data; boundary=zz"})
    assert r.status_code == 413 and r.json()["error"] == "too_large"


def test_disk_reserve(client, mx, monkeypatch):
    monkeypatch.setattr(uploads, "free_bytes", lambda p: 1500 * uploads.MB)
    config.update_config(upload_min_free_mb=1024)
    assert _post(client, mx["files"], b"x" * 1000).status_code == 200
    config.update_config(upload_min_free_mb=1500)
    r = _post(client, mx["files"], b"x" * 1000)
    assert r.status_code == 507 and r.json()["error"] == "disk_full"
    # destination check (temp dir fine, destination nearly full)
    config.update_config(upload_min_free_mb=10)
    monkeypatch.setattr(uploads, "free_bytes",
                        lambda p: 10 * uploads.MB if str(p) == str(mx["files"]) else 1 << 40)
    r = _post(client, mx["files"], b"x" * 1000)
    assert r.status_code == 507
    assert list(mx["files"].iterdir()) == [mx["files"] / "up.bin"]     # only the first upload


def test_uploads_are_spooled_on_disk_under_the_state_dir(client, mx, monkeypatch):
    """Not in the system temp dir (often a tmpfs: the whole upload sat in RAM); its free space is what is checked."""
    import tempfile
    from starlette import formparsers
    dirs, seen = [], []
    real = tempfile.SpooledTemporaryFile

    def spy(*a, **kw):
        dirs.append(kw.get("dir"))
        return real(*a, **kw)
    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", spy)
    monkeypatch.setattr(uploads, "free_bytes", lambda p: (seen.append(str(p)), 1 << 40)[1])
    assert formparsers.SpooledTemporaryFile is uploads._spooled
    assert _post(client, mx["files"], b"x" * (2 * uploads.MB)).status_code == 200
    spool = str(config.STATE / "tmp" / "uploads")
    assert dirs == [spool] and spool in seen
    assert (mx["files"] / "up.bin").stat().st_size == 2 * uploads.MB


def test_chat_uploads_share_the_limits(client, mx, topic):
    config.update_config(upload_max_mb=1)
    r = client.post("/api/uploads", params={"path": topic},
                    files=[("file", ("big.bin", b"x" * (3 * uploads.MB), "application/octet-stream"))])
    assert r.status_code == 413


def test_multipart_needs_auth_before_body(mx):
    from maxxing.app import create_app
    from maxxing import security
    security.set_password("rightpassword")
    with TestClient(create_app()) as c:
        r = _post(c, mx["files"], headers={"X-Maxxing": "1"})
        assert r.status_code == 401 and r.json()["error"] == "auth_required"
        c.cookies.set(security.COOKIE, security.make_cookie())
        assert _post(c, mx["files"]).status_code == 403                      # no CSRF header
        assert _post(c, mx["files"], headers={"X-Maxxing": "1"}).status_code == 200


def test_infinite_upload_max_mb_falls_back_to_the_default(mx):
    # a hand-edited 1e999 loads as inf: int(inf) raises OverflowError, which broke every upload
    config.update_config(upload_max_mb=float("inf"), upload_min_free_mb=float("-inf"))
    assert uploads.limits() == (2048 * uploads.MB, 1024 * uploads.MB)


def test_delete_multipart_needs_auth_before_body(mx):
    """GHSA-m4p9-j9q8-j8x3: a multipart DELETE is answered 401 before a byte of its body is read."""
    import asyncio
    from maxxing.app import create_app
    from maxxing import security
    security.set_password("rightpassword")
    app = create_app()
    pulled = []

    async def go(method):
        sent = []

        async def receive():
            pulled.append(method)
            return {"type": "http.request", "body": b"x" * 65536, "more_body": True}

        async def send(m):
            sent.append(m)
        scope = {"type": "http", "method": method, "path": "/api/telegram", "raw_path": b"/api/telegram",
                 "query_string": b"", "http_version": "1.1", "scheme": "http", "server": ("t", 80),
                 "client": ("203.0.113.9", 1), "root_path": "",
                 "headers": [(b"x-maxxing", b"1"), (b"content-type", b"multipart/form-data; boundary=zz"),
                             (b"transfer-encoding", b"chunked")]}
        await asyncio.wait_for(app(scope, receive, send), 20)
        return next(m["status"] for m in sent if m["type"] == "http.response.start")
    assert asyncio.run(go("DELETE")) == 401
    assert pulled == []


def test_a_long_upload_name_keeps_its_extension():
    from maxxing.api.sessions import safe_name
    long = safe_name("a" * 200 + ".png")
    assert long.endswith(".png") and len(long) == 120
    assert safe_name("b" * 115 + "   " + "c" * 50 + ".jpg") == "b" * 115 + ".jpg"     # no space before the dot
    assert safe_name("photo.png") == "photo.png" and safe_name("x" * 130) == "x" * 120


def test_an_upload_name_keeps_its_accents_and_scripts(tmp_path):
    import os
    from maxxing.api.sessions import reserve_path, safe_name
    assert safe_name("Relev\u00e9 de compte.pdf") == "Relev\u00e9 de compte.pdf"
    assert safe_name("\u62a5\u544a.pdf") == "\u62a5\u544a.pdf" and safe_name("\u8acb\u6c42\u66f8.pdf") == "\u8acb\u6c42\u66f8.pdf"
    assert safe_name("\u041e\u0442\u0447\u0451\u0442 \u0437\u0430 \u043c\u0430\u0440\u0442.docx") == "\u041e\u0442\u0447\u0451\u0442 \u0437\u0430 \u043c\u0430\u0440\u0442.docx"
    assert safe_name("Capture 12.30\u202fPM.png") == "Capture 12.30 PM.png"          # a macOS screenshot
    assert safe_name("cafe\u0301.txt") == "caf\u00e9.txt"                            # a decomposed (macOS) name, NFC
    for raw in ("\u6587" * 100 + ".pdf", "\u00e9" * 300 + ".png", "\U0001f525" * 120 + ".png"):
        name = safe_name(raw)
        assert len(name.encode()) <= 200 and len(name) <= 120 and name.endswith((".pdf", ".png"))
        _, fd = reserve_path(tmp_path, name)
        os.close(fd)
        _, fd = reserve_path(tmp_path, name)                                         # "-1" still fits in 255 bytes
        os.close(fd)


def test_an_upload_name_still_drops_what_breaks_a_path(tmp_path):
    from maxxing.api.sessions import safe_name
    assert safe_name("a`b'c\"d[e](f)<g>*h?.png") == "a_b_c_d_e__f__g__h_.png"
    assert safe_name("../../etc/pa\nss\u202etxt.exe") == "pa_ss_txt.exe"
    assert safe_name("\u202e\u2066\u200b.pdf") == "___.pdf" and safe_name("  ..  ") == "file"
    assert safe_name(".\u00e9t\u00e9. ") == "\u00e9t\u00e9"
