"""The Compute function of a device: a Remotion video rendered on the person's computer instead of this server.

    `maxxing video render DIR --device auto|NAME` --loopback HTTP + the local token--> POST /api/devices/render
      1. bundle the project here (`remotion bundle`: seconds; the web files only, no Node code goes to the device)
      2. copy the bundle into a job folder of the device: with the `bundles` capability, only the files it does not
         keep yet (blobs_have), in one .tar.gz named by SHA-256, then bundle_build fills the job folder; else file by
         file (file_write with `job`). Chunks go several at a time (WINDOW): the distance to the device costs a round
         trip per request
      3. `job` kind remotion: Harness Link renders it with a pinned @remotion/cli of the project's version
      4. copy out.mp4 back (file_read with `job`), then empty the job folder (job_clean)

Progress is streamed as lines of text. `auto` picks an online device whose Compute function is on (both keys), else
says so (the CLI then renders here).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import tarfile
import tempfile
from pathlib import Path
from typing import AsyncIterator

from . import home, store
from .hub import DeviceError, Offline, hub

CHUNK = 1024 * 1024     # small frames: the device's pings get through between them
WINDOW = 4              # chunks in flight
BUNDLE_MAX = 2 * 1024 ** 3
VIDEO_MAX = 32 * 1024 ** 3   # the rendered video copied back
DISK_RESERVE = 1024 ** 3      # left free on the server's disk
RENDER_TIMEOUT_S = 4 * 3600
BUNDLE_TIMEOUT_S = 15 * 60
NO_DEVICE = "no online computer whose mode allows renders"   # `auto`: the CLI then renders here
ENTRIES = ("src/index.jsx", "src/index.tsx", "src/index.ts", "src/index.js")


def local_token() -> str:
    """The token of `maxxing` commands on this server calling it on loopback (a file only root reads)."""
    p = home() / ".local-token"
    with contextlib.suppress(OSError):
        t = p.read_text().strip()
        if len(t) >= 32:
            return t
    t = secrets.token_urlsafe(32)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(t)
    return t


def token_ok(value: str) -> bool:
    return bool(value) and hmac.compare_digest(value.encode(), local_token().encode())


def remotion_version(project: Path) -> str:
    """The Remotion version the project uses (its node_modules), the device installs the same."""
    for p in (project / "node_modules" / "remotion" / "package.json",
              project / "node_modules" / "@remotion" / "cli" / "package.json"):
        with contextlib.suppress(OSError, ValueError):
            v = json.loads(p.read_text()).get("version")
            if isinstance(v, str) and v:
                return v
    return ""


def pick(ref: str) -> dict | None:
    """The device to render on: by id / name, or `auto` = the first online one with Compute on."""
    h = hub()
    if ref and ref != "auto":
        dev = store.resolve(ref)
        return dev if dev and dev.get("confirmed") else None
    for dev in store.devices():
        if dev.get("confirmed") and h.online(dev["id"]) and not h.paused(dev["id"]) \
                and h.function(dev, "compute") == "on":
            return dev
    return None


async def _bundle(project: Path, entry: str, out: Path) -> None:
    from ..cmd_video import render_cmd
    npx = render_cmd(entry, "x", "x")[0]
    p = await asyncio.create_subprocess_exec("nice", "-n", "10", npx, "remotion", "bundle", entry, "--out-dir", str(out),
                                             cwd=project, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    try:
        data, _ = await asyncio.wait_for(p.communicate(), BUNDLE_TIMEOUT_S)
    except BaseException as e:                  # cancelled (Ctrl+C of the CLI) or too long: stop npx and its children
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        await p.wait()
        if isinstance(e, asyncio.TimeoutError):
            raise RuntimeError(f"bundling took more than {BUNDLE_TIMEOUT_S // 60} minutes") from None
        raise
    if p.returncode != 0 or not (out / "index.html").is_file():
        raise RuntimeError("bundling failed: " + data.decode(errors="replace").strip()[-600:])


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _pack(blobs: dict[str, Path], arc: Path) -> None:
    """A .tar.gz of the files the device lacks, named by their SHA-256."""
    with tarfile.open(arc, "w:gz", compresslevel=6) as t:
        for sha, p in blobs.items():
            info = tarfile.TarInfo(sha)
            info.size, info.mode = p.stat().st_size, 0o644
            with p.open("rb") as f:
                t.addfile(info, f)


async def _send(h, did: str, job: str, rel: str, path: Path, sem: asyncio.Semaphore) -> None:
    """Copy a file into the job folder of the device, chunks in parallel within sem (truncated by the first one)."""
    size = path.stat().st_size

    async def put(off: int) -> None:
        def read() -> bytes:
            with path.open("rb") as f:
                f.seek(off)
                return f.read(CHUNK)
        async with sem:                         # the device runs at most 8 requests at once
            chunk = await asyncio.to_thread(read)
            await h.request(did, {"t": "file_write", "job": job, "path": rel, "offset": off, "truncate": off == 0,
                                  "data": base64.b64encode(chunk).decode()})
    await put(0)
    await asyncio.gather(*(put(o) for o in range(CHUNK, size, CHUNK)))


async def _fetch(h, did: str, job: str, rel: str, dest: Path) -> None:
    """Copy a file of the job folder back, WINDOW chunks at a time: never more than the size the device announced,
    VIDEO_MAX or the free disk space (a device must not fill the server)."""
    async def get(off: int) -> dict:
        return await h.request(did, {"t": "file_read", "job": job, "path": rel, "offset": off, "len": CHUNK})

    def chunk(r: dict, off: int) -> bytes:
        data = base64.b64decode(str(r.get("data") or ""))
        if len(data) > CHUNK or off + len(data) > size:
            raise RuntimeError("the device sent more than the size of the video it announced")
        return data
    first = await get(0)
    size = int(first.get("size") or 0)
    room = min(VIDEO_MAX, shutil.disk_usage(dest.parent).free - DISK_RESERVE)
    if size > room:
        raise RuntimeError(f"the video is too large to copy back ({size / 1e9:.1f} GB, at most "
                           f"{max(room, 0) / 1e9:.1f} GB here)")
    dest.unlink(missing_ok=True)                # a link left at its name is removed, never written through
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "wb") as f:
        data = chunk(first, 0)
        await asyncio.to_thread(f.write, data)
        off = len(data)
        while off < size and data:
            offs = range(off, size, len(data))[:WINDOW]
            parts = await asyncio.gather(*(get(o) for o in offs))
            for p in parts:
                data = chunk(p, off)
                await asyncio.to_thread(f.write, data)
                off += len(data)
                if not data:
                    break
    if off != size:                             # the device stopped answering half way: never a cut video
        raise RuntimeError(f"the device sent {off} of {size} bytes of the video")


async def _ship(h, did: str, name: str, job: str, base: Path, files: list[Path], dest: str,
                tmp: Path) -> AsyncIterator[str]:
    """Copy files (under base) into the folder dest of the job: with the `bundles` capability, only the files the
    device does not keep yet, in one .tar.gz named by SHA-256; else file by file."""
    sem = asyncio.Semaphore(WINDOW)
    total = sum(p.stat().st_size for p in files)
    c = h.conn(did)
    if "bundles" in ((c.hello.get("caps") if c else None) or []):
        names = {p.relative_to(base).as_posix(): p for p in files}
        shas = {rel: await asyncio.to_thread(_sha256, p) for rel, p in names.items()}
        r = await h.request(did, {"t": "blobs_have", "hashes": sorted(set(shas.values()))})
        missing = set(r.get("missing") or [])
        msg = {"t": "bundle_build", "job": job, "dir": dest, "files": shas}
        if missing:
            blobs = {sha: names[rel] for rel, sha in shas.items() if sha in missing}
            arc = tmp / "blobs.tar.gz"
            await asyncio.to_thread(_pack, blobs, arc)
            yield f"sending {len(blobs)} of {len(files)} files to {name} " \
                  f"({arc.stat().st_size / 1e6:.1f} MB compressed, the others are already there)"
            await _send(h, did, job, "blobs.tar.gz", arc, sem)
            msg["path"] = "blobs.tar.gz"
        else:
            yield f"{name} already has every file ({len(files)} files)"
        await h.request(did, msg, timeout=600)
    else:
        yield f"sending {len(files)} files to {name} ({total / 1e6:.1f} MB)"
        await asyncio.gather(*(_send(h, did, job, dest + "/" + p.relative_to(base).as_posix(), p, sem)
                               for p in files))


async def render(ref: str, project: Path, comp: str, out_rel: str) -> AsyncIterator[str]:
    """Render on a device, as lines of progress; the last one starts with `done ` (the output path) or `error `."""
    h = hub()
    dev = await asyncio.to_thread(pick, ref)
    if dev is None:
        yield (f"error {NO_DEVICE} (Power or Control in Settings -> Devices)"
               if ref in ("", "auto") else f"error no device {ref!r}")
        return
    did = dev["id"]
    try:
        await h.need(did, "compute")
    except DeviceError as e:
        yield f"error {dev['name']}: {e.message}"
        return
    if not h.online(did):
        yield f"error {dev['name']} is offline"
        return
    if is_fm(project):
        async for line in _render_fm(h, dev, project, out_rel):
            yield line
        return
    entry = next((e for e in ENTRIES if (project / e).is_file()), None)
    if entry is None:
        yield f"error {project} is not a video project (no src/index.jsx, no index.html)"
        return
    version = remotion_version(project)
    if not version:
        yield "error the project has no node_modules/remotion: run `npm install` in it (or `maxxing video new`)"
        return
    out = (project / out_rel).resolve()
    if project.resolve() not in out.parents:
        yield "error --out must stay inside the project"
        return
    job = "r" + secrets.token_hex(6)
    tmp = Path(tempfile.mkdtemp(prefix="maxxing-render-"))
    part = out.with_name(f".{out.name}.{job}.part")     # its own: two renders of one video never share it
    try:
        yield f"bundling {project.name} (Remotion {version})"
        await _bundle(project, entry, tmp / "bundle")
        files = [p for p in (tmp / "bundle").rglob("*") if p.is_file()]   # source maps too: Remotion reads them
        total = sum(p.stat().st_size for p in files)
        if total > BUNDLE_MAX:
            yield "error the bundle is larger than 2 GB"
            return
        async for line in _ship(h, did, dev["name"], job, tmp / "bundle", files, "bundle", tmp):
            yield line
        yield f"rendering {comp} on {dev['name']} (the first time it downloads Remotion {version} and its browser there)"
        r = await h.request(did, {"t": "job", "job": job, "kind": "remotion", "version": version,
                                  "args": ["bundle", comp, "out.mp4"], "timeout": RENDER_TIMEOUT_S},
                            timeout=RENDER_TIMEOUT_S + 60)
        if r.get("code") != 0:
            yield "error the render failed on the device: " + str(r.get("err") or r.get("out") or "")[-800:]
            return
        yield f"copying the video back from {dev['name']}"
        out.parent.mkdir(parents=True, exist_ok=True)
        await _fetch(h, did, job, "out.mp4", part)
        os.replace(part, out)
        yield f"done {out}"
    except (Offline, asyncio.TimeoutError):
        yield f"error {dev['name']} went offline or did not answer"
    except DeviceError as e:
        yield f"error {dev['name']}: {e.message}"
    except RuntimeError as e:
        yield f"error {e}"
    except Exception as e:                      # a malformed answer of the device, a full disk...: say it, never cut
        yield f"error {type(e).__name__}: {e}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        with contextlib.suppress(Exception):
            if h.online(did):
                await h.request(did, {"t": "job_clean", "job": job})


# ---- Frame Maxxing: the server makes the soundtrack, the device takes the pictures and encodes -----------------------
FM_SOUND = re.compile(r"""<audio\b[^>]*\sid\s*=\s*["']fm-sound["']""", re.I)
FM_FORMATS = ("mp4", "webm", "mov", "gif")
FM_SKIP = {"out", "node_modules", "package.json"}
FM_SOUND_TIMEOUT_S = 15 * 60


def is_fm(project: Path) -> bool:
    """A Frame Maxxing film (index.html made by `fm new`), not a Remotion project."""
    from ..cmd_video import is_remotion
    return (project / "index.html").is_file() and not is_remotion(project)


def fm_version() -> str:
    """The version of the server's Frame Maxxing (its package.json): the device downloads that release."""
    from .. import deps
    with contextlib.suppress(OSError, ValueError, KeyError):
        v = json.loads((deps.fm_dir() / "package.json").read_text()).get("version")
        if isinstance(v, str) and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", v):
            return v
    return ""


def fm_files(project: Path) -> tuple[list[Path], list[str]]:
    """The files of a film sent to the device: no hidden file (.fm, .git), no out/, node_modules or package.json; a
    link only when it stays inside the project. Returns (files, skipped links)."""
    root = project.resolve()
    files, skipped = [], []
    for p in sorted(project.rglob("*")):
        rel = p.relative_to(project)
        if any(part.startswith(".") for part in rel.parts) or rel.parts[0] in FM_SKIP or "node_modules" in rel.parts:
            continue
        if p.is_symlink():
            real = p.resolve()
            if root not in real.parents or not real.is_file():
                skipped.append(rel.as_posix())
                continue
        if p.is_file():
            files.append(p)
    return files, skipped


async def _fm_sound(project: Path) -> None:
    """`fm sound` here: the soundtrack (music, effects, voice levels) is made with the server's sample pack."""
    from ..cmd_video import fm_bin
    fm = fm_bin()
    if fm is None:
        raise RuntimeError("Frame Maxxing is not installed on this server")
    p = await asyncio.create_subprocess_exec("nice", "-n", "10", str(fm), "sound", str(project), cwd=project,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                             start_new_session=True)
    try:
        data, _ = await asyncio.wait_for(p.communicate(), FM_SOUND_TIMEOUT_S)
    except BaseException as e:
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        await p.wait()
        if isinstance(e, asyncio.TimeoutError):
            raise RuntimeError(f"fm sound took more than {FM_SOUND_TIMEOUT_S // 60} minutes") from None
        raise
    if p.returncode != 0:
        raise RuntimeError("fm sound failed: " + data.decode(errors="replace").strip()[-600:])


async def _render_fm(h, dev: dict, project: Path, out_rel: str) -> AsyncIterator[str]:
    did, name = dev["id"], dev["name"]
    c = h.conn(did)
    if "fm" not in ((c.hello.get("caps") if c else None) or []):
        yield f"error {name}: this Harness Link cannot render Frame Maxxing films: update it (Settings -> Devices)"
        return
    try:
        await h.need(did, "terminal")
    except DeviceError as e:
        yield f"error {name}: a Frame Maxxing render also needs the Terminal function (the film's page reads " \
              f"files there): {e.message}"
        return
    version = fm_version()
    if not version:
        yield "error Frame Maxxing is not installed on this server: run `maxxing deps update frame-maxxing`"
        return
    out = (project / out_rel).resolve()
    ext = out.suffix.lower().lstrip(".")
    if project.resolve() not in out.parents:
        yield "error --out must stay inside the project"
        return
    if ext not in FM_FORMATS:
        yield "error --out must end in .mp4, .webm, .mov or .gif"
        return
    job = "f" + secrets.token_hex(6)
    tmp = Path(tempfile.mkdtemp(prefix="maxxing-render-"))
    part = out.with_name(f".{out.name}.{job}.part")
    try:
        html = (project / "index.html").read_text(errors="replace")
        if FM_SOUND.search(re.sub(r"<!--.*?-->", "", html, flags=re.S)):
            yield "making the soundtrack here (fm sound)"
            await _fm_sound(project)
        files, skipped = await asyncio.to_thread(fm_files, project)
        if skipped:
            yield f"not sent (links outside the project): {', '.join(skipped[:5])}"
        if sum(p.stat().st_size for p in files) > BUNDLE_MAX:
            yield "error the film's files are larger than 2 GB"
            return
        async for line in _ship(h, did, name, job, project, files, "film", tmp):
            yield line
        yield f"rendering {project.name} on {name} (the first time it downloads Frame Maxxing {version} there)"
        r = await h.request(did, {"t": "job", "job": job, "kind": "fm", "version": version,
                                  "args": ["film", "film." + ext], "timeout": RENDER_TIMEOUT_S},
                            timeout=RENDER_TIMEOUT_S + 60)
        if r.get("code") != 0:
            yield "error the render failed on the device: " + str(r.get("err") or r.get("out") or "")[-800:]
            return
        yield f"copying the video back from {name}"
        out.parent.mkdir(parents=True, exist_ok=True)
        await _fetch(h, did, job, "film." + ext, part)
        os.replace(part, out)
        yield f"done {out}"
    except (Offline, asyncio.TimeoutError):
        yield f"error {name} went offline or did not answer"
    except DeviceError as e:
        yield f"error {name}: {e.message}"
    except RuntimeError as e:
        yield f"error {e}"
    except Exception as e:                      # noqa: BLE001 - said, never cut
        yield f"error {type(e).__name__}: {e}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        with contextlib.suppress(Exception):
            if h.online(did):
                await h.request(did, {"t": "job_clean", "job": job})
