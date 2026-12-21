"""The Mac app zip: `Harness Link.app` already carrying a pairing code (Settings -> Devices, download for a Mac)."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import platform
import shutil
import stat
import struct
import zipfile

import pytest

from maxxing.devices import DevicesError, dist
from tests.test_devices import dv  # noqa: F401 (fixture)

PLIST = "<?xml version=\"1.0\"?>\n<plist version=\"1.0\"><dict/></plist>\n"
# the Info.plist of the zipped bundle: rcodesign needs the identifier and the executable in it
BUNDLE_PLIST = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<plist version=\"1.0\"><dict>"
         "<key>CFBundleIdentifier</key><string>com.harnessmaxxing.link.menubar</string>"
         "<key>CFBundleExecutable</key><string>Harness Link</string>"
         "<key>CFBundlePackageType</key><string>APPL</string></dict></plist>\n")
APP = "Harness Link.app/Contents"


def _macho() -> bytes:
    """The smallest arm64 Mach-O rcodesign accepts (header, __PAGEZERO/__TEXT with one section/__LINKEDIT): the signing
    needs a real executable, the b"APP-..." stand-in of the fixture is not one."""
    def seg(name, vmaddr, vmsize, off, size, prot, sects=b"", n=0):
        return struct.pack("<II16sQQQQiiII", 0x19, 72 + len(sects), name.ljust(16, b"\0"), vmaddr, vmsize, off, size,
                           prot, prot, n, 0) + sects
    base, page = 0x100000000, 0x4000
    sect = struct.pack("<16s16sQQIIIIIIII", b"__text".ljust(16, b"\0"), b"__TEXT".ljust(16, b"\0"), base + 0x1000, 16,
                       0x1000, 2, 0, 0, 0x80000400, 0, 0, 0)
    cmds = seg(b"__PAGEZERO", 0, base, 0, 0, 0) + seg(b"__TEXT", base, page, 0, page, 5, sect, 1) \
        + seg(b"__LINKEDIT", base + page, page, page, 0, 1)
    body = struct.pack("<IiiIIIII", 0xfeedfacf, 0x0100000c, 0, 2, 3, len(cmds), 0, 0) + cmds
    body = body.ljust(0x1000, b"\0") + b"\x00\x00\x80\xd2" * 4
    return body.ljust(page, b"\0")


MACHO = _macho()
SEAL = f"{APP}/_CodeSignature/CodeResources"
needs_rcodesign = pytest.mark.skipif(not (os.environ.get("MAXXING_RCODESIGN") or shutil.which("rcodesign")),
                                     reason="rcodesign is not installed")


@pytest.fixture
def mac(dv, monkeypatch):
    """The device fixture with the call to the server's binary replaced by a fixed Info.plist, and a real (tiny) Mach-O
    as the darwin-arm64 binary so the bundle can be signed."""
    monkeypatch.setattr(dist, "mac_info_plist", lambda: BUNDLE_PLIST)
    (dist.app_file("darwin-arm64")).write_bytes(MACHO)
    return dv


def _invite(c) -> dict:
    return c.post("/api/devices/invites", json={"os": "darwin"}).json()


def _zip(c, code=None):
    code = code or _invite(c)["code"]
    r = c.get(f"/api/devices/download/mac-app?code={code}")
    assert r.status_code == 200, r.text
    return code, r, zipfile.ZipFile(io.BytesIO(r.content))


@needs_rcodesign
def test_zip_layout(mac):
    _, r, z = _zip(mac)
    assert r.headers["content-type"] == "application/zip"
    assert "Harness Link.zip" in r.headers["content-disposition"]
    names = z.namelist()
    # the bundle files plus the seal of the signature; the plist and the resources are zipped as written
    assert {f"{APP}/Info.plist", f"{APP}/MacOS/Harness Link", f"{APP}/Resources/pairing.json", SEAL} <= set(names)
    assert z.read(f"{APP}/Info.plist").decode() == BUNDLE_PLIST                       # the agent's text, as given
    exe = z.read(f"{APP}/MacOS/Harness Link")
    assert exe[:4] == MACHO[:4] and b"HMLINK01" not in exe       # a signed Mach-O, no pairing trailer


@needs_rcodesign
def test_zip_has_the_bundle_seal(mac):
    _, _, z = _zip(mac)
    seal = z.read(SEAL)
    assert b"<plist" in seal and b"Resources/pairing.json" in seal           # a seal that covers the pairing file


def test_zip_without_the_signing_tool_is_a_503_and_leaks_nothing(mac, monkeypatch):
    monkeypatch.setenv("MAXXING_RCODESIGN", "/nonexistent/rcodesign")
    code = _invite(mac)["code"]
    r = mac.get(f"/api/devices/download/mac-app?code={code}")
    assert r.status_code == 503 and "cannot be built" in r.json()["message"]
    assert code not in r.text and dist.store.normalize_code(code) not in r.text and "/nonexistent" not in r.text


def _no_tool(monkeypatch, tmp_path):
    """A server with no rcodesign: not in the install folder, not on the PATH, no override."""
    from maxxing import deps
    monkeypatch.delenv("MAXXING_RCODESIGN", raising=False)
    monkeypatch.setattr(deps, "LINK_DIR", tmp_path / "bin")
    monkeypatch.setattr(dist.shutil, "which", lambda name, *a, **k: None)


def test_mac_app_without_rcodesign_says_how_to_install(mac, monkeypatch, tmp_path):
    _no_tool(monkeypatch, tmp_path)
    r = mac.get(f"/api/devices/download/mac-app?code={_invite(mac)['code']}")
    assert r.status_code == 503
    body = r.json()
    assert body["error"] == "sign_tool_missing"
    assert "maxxing deps update rcodesign" in body["message"] and "rcodesign" in body["message"]


def test_rcodesign_path_is_the_installed_one(monkeypatch, tmp_path):
    """The copy Harness installs (deps' bin dir) wins over whatever else is on the PATH."""
    from maxxing import deps
    installed, other = tmp_path / "bin" / "rcodesign", tmp_path / "path" / "rcodesign"
    for f in (installed, other):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    monkeypatch.delenv("MAXXING_RCODESIGN", raising=False)
    monkeypatch.setattr(deps, "LINK_DIR", installed.parent)
    monkeypatch.setattr(dist.shutil, "which", lambda name, *a, **k: str(other))
    assert dist._rcodesign() == str(installed)
    installed.unlink()                                  # not installed: the PATH is the fallback
    assert dist._rcodesign() == str(other)


def test_zip_signing_failure_is_a_503_without_the_tool_output(mac, monkeypatch, tmp_path):
    bad = tmp_path / "fake-rcodesign"
    bad.write_text("#!/bin/sh\necho secret-path-/tmp/x >&2\nexit 1\n")
    bad.chmod(0o755)
    monkeypatch.setenv("MAXXING_RCODESIGN", str(bad))
    r = mac.get(f"/api/devices/download/mac-app?code={_invite(mac)['code']}")
    assert r.status_code == 503 and "secret-path" not in r.text and "/tmp" not in r.text


@needs_rcodesign
def test_zip_exec_bit(mac):
    _, _, z = _zip(mac)
    mode = z.getinfo(f"{APP}/MacOS/Harness Link").external_attr >> 16
    assert stat.S_ISREG(mode) and stat.S_IMODE(mode) == 0o755
    assert not stat.S_IMODE(z.getinfo(f"{APP}/Info.plist").external_attr >> 16) & 0o111


@needs_rcodesign
def test_zip_pairing_json(mac):
    code, _, z = _zip(mac)
    got = json.loads(z.read(f"{APP}/Resources/pairing.json"))
    assert got == {"server": "http://testserver", "code": dist.store.normalize_code(code)}
    low = _zip(mac, _invite(mac)["code"].lower())[2]      # a code typed in lower case is normalised
    assert json.loads(low.read(f"{APP}/Resources/pairing.json"))["code"].isupper()


@needs_rcodesign
def test_zip_does_not_use_the_code_up(mac):
    code, _, _ = _zip(mac)
    assert _zip(mac, code)[1].status_code == 200          # downloaded twice, still valid
    r = mac.post("/api/devices/pair", json={"code": code, "name": "m", "os": "darwin", "arch": "arm64",
                                            "version": "1", "caps": []})
    assert r.status_code == 200


def test_zip_needs_valid_code(mac):
    assert mac.get("/api/devices/download/mac-app?code=ZZZZ-ZZZZ").status_code in (400, 410)
    assert mac.get("/api/devices/download/mac-app").status_code in (400, 410)


def test_zip_plist_failure_is_a_5xx_not_a_guess(dv, monkeypatch):
    def boom():
        raise DevicesError(502, "plist", "The Mac app cannot be built: test")
    monkeypatch.setattr(dist, "mac_info_plist", boom)
    r = dv.get(f"/api/devices/download/mac-app?code={_invite(dv)['code']}")
    assert r.status_code == 502 and "cannot be built" in r.json()["message"]


# ---- mac_info_plist: read in the server's own binary, never run ------------------------------------------------------
def _fake_linux(dv_bins, body: bytes, monkeypatch):
    arch = "arm64" if platform.machine().lower() in ("aarch64", "arm64") else "amd64"
    f = dv_bins / f"harness-link-linux-{arch}"
    f.write_bytes(body)
    f.chmod(0o644)                                                             # not executable: it is only read
    monkeypatch.setattr(dist, "_plist_cache", {})
    return f


def test_plist_is_read_in_the_binary_and_cached(dv, tmp_path, monkeypatch):
    other = b'<?xml version="1.0" encoding="UTF-8"?>\n<plist><dict><string>other</string></dict></plist>\n'
    f = _fake_linux(tmp_path / "bins", b"\x7fELF\x00junk" + other + b"\x00\x01" + BUNDLE_PLIST.encode() + b"\x00tail",
                    monkeypatch)
    assert dist.mac_info_plist() == BUNDLE_PLIST                               # the one naming the bundle id
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError("cache missed")))
    assert dist.mac_info_plist() == BUNDLE_PLIST                               # second answer from the cache
    monkeypatch.undo()


def test_plist_missing_is_a_502(dv, tmp_path, monkeypatch):
    _fake_linux(tmp_path / "bins", b"\x7fELF an old Harness Link without the menu bar app", monkeypatch)
    with pytest.raises(DevicesError) as e:
        dist.mac_info_plist()
    assert e.value.status == 502


def test_plist_of_a_real_build_is_the_one_it_prints(tmp_path):
    """The bytes of a real Linux build hold exactly what `harness-link mac-info-plist` prints (needs Go)."""
    go = shutil.which("go") or "/root/work/gotool/go/bin/go"
    link = Path(__file__).resolve().parents[2] / "link"
    if not Path(go).exists() or not link.is_dir():
        pytest.skip("no Go toolchain")
    exe = tmp_path / "hl"
    env = {**os.environ, "CGO_ENABLED": "0", "GOOS": "linux"}
    if subprocess.run([go, "build", "-trimpath", "-ldflags", "-s -w", "-o", str(exe), "."], cwd=link, env=env,
                      capture_output=True, timeout=600).returncode:
        pytest.skip("build failed")
    printed = subprocess.run([str(exe), "mac-info-plist"], capture_output=True, timeout=30).stdout.decode()
    assert dist.plist_in_binary(exe.read_bytes()) == printed


# ---- the Mac app is only offered once a Harness Link that builds it is published ---------------------------------------
def test_status_offers_the_mac_app_only_from_a_published_link_that_builds_it(dv, monkeypatch):
    bins = os.environ["MAXXING_LINK_BIN_DIR"]
    real = dist.manifest()
    monkeypatch.setattr(dist, "manifest", lambda: {**real, "version": "0.3.0"})   # a release before the Mac app
    assert dv.get("/api/devices").json()["mac_app"] is False        # no VERSION: the manifest's release (0.3.0)
    (dist.Path(bins) / "VERSION").write_text("0.3.9\n")
    assert dv.get("/api/devices").json()["mac_app"] is False
    (dist.Path(bins) / "VERSION").write_text(dist.MIN_LINK + "\n")
    assert dv.get("/api/devices").json()["mac_app"] is True
    (dist.Path(bins) / dist.TARGETS["darwin-arm64"]).unlink()      # no Apple Silicon build to hand out
    assert dv.get("/api/devices").json()["mac_app"] is False
    monkeypatch.delenv("MAXXING_LINK_BIN_DIR")
    monkeypatch.setattr(dist, "manifest", lambda: {"version": "0.10.0", "files": {
        dist.TARGETS["darwin-arm64"]: "0" * 64}})
    assert dv.get("/api/devices").json()["mac_app"] is True        # 0.10 > 0.4: compared as numbers


def test_an_old_server_binary_says_the_mac_app_needs_a_newer_link(dv, monkeypatch):
    _fake_linux(dist.Path(os.environ["MAXXING_LINK_BIN_DIR"]), b"\x7fELF old build, unknown command mac-info-plist", monkeypatch)
    with pytest.raises(DevicesError) as e:
        dist.mac_info_plist()
    assert e.value.status == 502 and dist.MIN_LINK in e.value.message and "rebuild" not in e.value.message


def test_a_server_on_a_mac_signs_with_its_own_codesign(monkeypatch, tmp_path):
    """deps skips rcodesign on a Mac (it has codesign): the bundle is then signed with /usr/bin/codesign, never a 503."""
    _no_tool(monkeypatch, tmp_path)
    fake = tmp_path / "codesign"
    seen = tmp_path / "args"
    fake.write_text(f"#!/bin/sh\necho \"$@\" > {seen}\n")
    fake.chmod(0o755)
    monkeypatch.setattr(dist, "CODESIGN", str(fake))
    monkeypatch.setattr(dist.platform, "system", lambda: "Darwin")
    assert dist._rcodesign() == str(fake)
    app = tmp_path / "Harness Link.app"
    app.mkdir()
    dist._sign_bundle(app)
    assert seen.read_text().split()[:5] == ["--force", "--sign", "-", "--identifier", dist.MAC_BUNDLE_ID]
    monkeypatch.setattr(dist.platform, "system", lambda: "Linux")   # elsewhere: still the clear 503
    with pytest.raises(dist.DevicesError):
        dist._rcodesign()
