"""Harness Link modules: optional packs a paired computer installs (a video renderer, a toolchain...).

A module is a card `<id>.json` plus its files. Cards come from the catalog shipped with the code
(`<code>/link/modules/`) and from the workspace (`<workspace>/link-modules/`): a workspace card adds a module or
replaces the catalog's card with the same id. Each file of a card has its SHA-256, its size and, optionally, an https
`url` (a release asset): the server downloads it on first use into its cache
`<state>/devices/modules/<id>/<version>/<name>` (size capped, hash checked, written atomically, one download at a time
per file); a file without `url` must already be in the cache (`maxxing devices modules add CARD FILE...` puts it
there). The card lists every file with its SHA-256 and the install steps, which come from a closed set (`unpack`, `chmod`,
`symlink`, `write_file`): the device never runs anything the card does not name, and every path stays inside the
module folder (the only exception is a `symlink` link `~/harness-<name>`, directly in the home folder). The `verify`
command is a file of the module (`./name` or `dir/name`), run by the device without a shell: never a program of the
system (`/bin/sh`, a bare name looked up in the PATH) and never a file a `write_file` step writes (the Link agent
checks the same rules on its side).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from .. import config

log = logging.getLogger(__name__)

MAX_MODULE_FILE = 2 * 1024 ** 3                         # the largest module file the server keeps or downloads
DOWNLOAD_TIMEOUT = 60                                   # seconds without a byte before a download is given up
DOWNLOAD_MAX_SECONDS = 1800                             # total duration of one download before it is given up
# an install waiting for the same file's download gives up after that (503: retry), never a thread held forever
LOCK_WAIT = DOWNLOAD_MAX_SECONDS + DOWNLOAD_TIMEOUT
# ensure_file runs here, never in the default executor every asyncio.to_thread of the server shares
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="link-module")
_TRANSPORT = None                                       # HTTP transport of downloads (tests: an httpx.MockTransport)
OPS = ("unpack", "chmod", "symlink", "write_file")
# every pattern below ends with \Z, not $: `$` also matches before a final newline
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")
_SHA = re.compile(r"^[0-9a-f]{64}\Z")
_MODE = re.compile(r"^0?[0-7]{3,4}\Z")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\Z")
# the only symlink outside the module folder: ~/harness-<name>, directly in the home folder (never ~/Library/...)
_HOME_LINK = re.compile(r"^~/harness-[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
# installed modules a device reports in its hello: the same charsets, so a device string can never carry markup
CAP = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}\Z")
MAX_VERIFY_ARGS = 32
_CMD_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")
_CMD_PATH = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,199}\Z")


class ModuleError(Exception):
    """A module card is invalid, unknown or its file is missing."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


PLATFORM_OS = frozenset({"darwin", "linux", "windows"})      # Harness Link for computers (runtime.GOOS)
PLATFORM_ARCH = frozenset({"amd64", "arm64"})                # its builds (runtime.GOARCH)


def valid_id(mid: str) -> bool:
    """A module id as cards and devices must write it (also used to filter what a device reports)."""
    return isinstance(mid, str) and bool(_ID.match(mid))


def valid_version(v: str) -> bool:
    """A module version as cards write it."""
    return isinstance(v, str) and bool(_VERSION.match(v))


def cards_dir() -> Path:
    """Folder of the workspace's module cards (`maxxing devices modules add` writes there)."""
    return config.workspace() / "link-modules"


def catalog_dirs() -> list[Path]:
    """Where cards are read, in order: the catalog shipped with the code, then the workspace (later wins by id)."""
    return [config.CODE / "link" / "modules", cards_dir()]


def cache_root() -> Path:
    """The server's copy of the module files: `<state>/devices/modules/<id>/<version>/<name>`."""
    return config.STATE / "devices" / "modules"


def _url(url, name: str) -> str:
    """A file's download address: https with a host, nothing a shell or a log could misread."""
    if not isinstance(url, str) or len(url) > 2000 or any(c.isspace() or ord(c) < 32 for c in url):
        raise ModuleError(f"file {name}: url must be an https:// address")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ModuleError(f"file {name}: url must be an https:// address") from None
    if parts.scheme != "https" or not parts.hostname:
        raise ModuleError(f"file {name}: url must be an https:// address (got {url[:80]!r})")
    return url


def _rel(path, what: str) -> str:
    """A path relative to the module folder: not empty, not absolute, no `..`, no NUL or backslash."""
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path or "\0" in path:
        raise ModuleError(f"{what}: invalid path {path!r}")
    if ".." in path.split("/"):
        raise ModuleError(f"{what}: '..' is not allowed in {path!r}")
    return path


def _link(path) -> str:
    """The place of a symlink: inside the module folder, or `~/harness-<name>` (never elsewhere under `~`, never `..`)."""
    if isinstance(path, str) and path.startswith("~"):
        if not _HOME_LINK.match(path):
            raise ModuleError(f"symlink.link: a link in the home folder must be ~/harness-<name>, not {path!r}")
        return path
    return _rel(path, "symlink.link")


def _verify(verify, steps: list[dict]) -> list[str]:
    """The verify command: a file of the module run without a shell (see the module docstring)."""
    if not isinstance(verify, list) or not all(isinstance(a, str) for a in verify):
        raise ModuleError("verify must be a list of strings (a command and its arguments)")
    if not verify:
        return []
    if len(verify) > MAX_VERIFY_ARGS or any("\0" in a for a in verify):
        raise ModuleError("verify: too many or invalid arguments")
    prog = _rel(verify[0], "verify")
    if "/" not in prog:
        raise ModuleError(f"verify: the program must be a file of the module (./name or dir/name), not {prog!r}")
    norm = os.path.normpath(prog)
    if any(s["op"] == "write_file" and os.path.normpath(s["path"]) == norm for s in steps):
        raise ModuleError(f"verify: {prog!r} is written by a write_file step")
    return list(verify)


def _step(step, names: set[str]) -> dict:
    """Check one install step: a known op with exactly its fields."""
    if not isinstance(step, dict) or step.get("op") not in OPS:
        raise ModuleError(f"unknown step op: {step.get('op') if isinstance(step, dict) else step!r}")
    op = step["op"]
    if op == "unpack":
        if step.get("file") not in names:
            raise ModuleError(f"unpack: {step.get('file')!r} is not a file of the module")
        return {"op": op, "file": step["file"], "to": _rel(step.get("to"), "unpack.to")}
    if op == "chmod":
        mode = step.get("mode")
        if not isinstance(mode, str) or not _MODE.match(mode):
            raise ModuleError(f"chmod: invalid mode {mode!r}")
        return {"op": op, "path": _rel(step.get("path"), "chmod.path"), "mode": mode}
    if op == "symlink":
        return {"op": op, "target": _rel(step.get("target"), "symlink.target"), "link": _link(step.get("link"))}
    content = step.get("content")
    if not isinstance(content, str):
        raise ModuleError("write_file: content must be a string")
    return {"op": op, "path": _rel(step.get("path"), "write_file.path"), "content": content}


def validate(doc: dict) -> dict:
    """Check a module card and return it cleaned; raises ModuleError. Every file needs its SHA-256."""
    if not isinstance(doc, dict):
        raise ModuleError("a module card is a JSON object")
    mid, version = doc.get("id"), doc.get("version")
    if not isinstance(mid, str) or not _ID.match(mid):
        raise ModuleError(f"invalid module id {mid!r}")
    if not isinstance(version, str) or not _VERSION.match(version):
        raise ModuleError(f"invalid version {version!r}")
    files = []
    for f in doc.get("files") or []:
        name = _rel(f.get("name") if isinstance(f, dict) else None, "file.name")
        if "/" in name or name.startswith("."):          # `.`, `..`, and the cache's own hidden files (.part, .sha256)
            raise ModuleError(f"file.name: {name!r} must be a bare file name, not starting with '.'")
        sha = f.get("sha256")
        if not isinstance(sha, str) or not _SHA.match(sha.lower()):
            raise ModuleError(f"file {name}: sha256 is required (64 hex digits)")
        size = f.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ModuleError(f"file {name}: size must be a number of bytes")
        if size > MAX_MODULE_FILE:
            raise ModuleError(f"file {name}: size is over the limit of {MAX_MODULE_FILE} bytes")
        entry = {"name": name, "sha256": sha.lower(), "size": size}
        if f.get("url") is not None:                    # optional: downloaded by the server on first use
            entry["url"] = _url(f["url"], name)
        files.append(entry)
    names = {f["name"] for f in files}
    if len(names) != len(files):
        raise ModuleError("duplicate file names")
    steps = [_step(s, names) for s in doc.get("steps") or []]
    verify = _verify(doc.get("verify") or [], steps)
    commands = doc.get("commands") or {}
    if not isinstance(commands, dict):
        raise ModuleError("commands must be an object")
    for k, v in commands.items():
        _rel(v, "commands")
        # shown to Claude as a file to run: a plain name and a plain relative path, no shell character
        if not _CMD_KEY.match(str(k)) or not _CMD_PATH.match(v):
            raise ModuleError(f"commands: invalid entry {str(k)[:40]!r}")
    caps = doc.get("caps") or []
    if not isinstance(caps, list) or not all(isinstance(c, str) and CAP.match(c) for c in caps) or len(caps) > 16:
        raise ModuleError("caps: at most 16 names of a-z, 0-9, '.', '_' and '-'")
    # optional skills of the workspace that use this module (a suggestion shown to Claude, never a requirement)
    skills = doc.get("skills") or []
    if not isinstance(skills, list) or not all(isinstance(x, str) and _CMD_KEY.match(x) for x in skills) \
            or len(skills) > 8:
        raise ModuleError("skills: at most 8 skill names of a-z, 0-9, '_' and '-'")
    # the systems it is made for (the device refuses another one): a list of known `<os>/<arch>`, empty = any
    platforms = doc.get("platforms") or []
    if not isinstance(platforms, list) or len(platforms) > 8 or not all(
            isinstance(x, str) and x.count("/") == 1 and x.split("/")[0] in PLATFORM_OS
            and x.split("/")[1] in PLATFORM_ARCH for x in platforms):
        raise ModuleError("platforms: a list of <os>/<arch> (os: " + ", ".join(sorted(PLATFORM_OS)) + "; arch: "
                          + ", ".join(sorted(PLATFORM_ARCH)) + ")")
    out = dict(doc)
    out.update(id=mid, version=version, files=files, steps=steps,
               verify=verify, commands=commands, platforms=list(platforms),
               caps=list(caps), skills=list(skills))
    return out


def _card_paths() -> dict[str, Path]:
    """The card file of each module id: the catalog's, replaced by the workspace's with the same id. Only `<id>.json`
    files whose name is a valid id count (a README or a stray file of the folder is not a card)."""
    out: dict[str, Path] = {}
    for d in catalog_dirs():
        if d.is_dir():
            for p in sorted(d.glob("*.json")):
                if valid_id(p.stem) and p.is_file():
                    out[p.stem] = p
    return out


def _read(p: Path) -> dict:
    """The validated card of the file `p`, whose id must match its file name; raises (ModuleError or a read error)."""
    doc = validate(json.loads(p.read_text("utf-8")))
    if doc["id"] != p.stem:
        raise ModuleError("module card id does not match its file name")
    return doc


def load_all() -> list[dict]:
    """Every valid card (catalog, then workspace), sorted by id; an invalid card is logged and skipped."""
    out = []
    for mid, p in sorted(_card_paths().items()):
        try:
            out.append(_read(p))
        except Exception as e:      # noqa: BLE001 - one malformed card (e.g. "files": "x") never breaks the list
            log.warning("link module card %s ignored: %s", p, e)
    return out


def get(mid: str) -> dict:
    """One module card by id (the workspace's, else the catalog's); ModuleError (404) when unknown."""
    if not isinstance(mid, str) or not _ID.match(mid):
        raise ModuleError("unknown module", 404)
    p = _card_paths().get(mid)
    if p is None:
        raise ModuleError("unknown module", 404)
    try:
        return _read(p)
    except FileNotFoundError:
        raise ModuleError("unknown module", 404) from None
    except ModuleError:
        raise
    except Exception as e:      # noqa: BLE001 - detail (paths) to the log only, a generic message out
        log.warning("link module card %s unreadable: %s", p, e)
        raise ModuleError("unreadable module card") from None


def file_entry(doc: dict, name: str) -> dict:
    """The entry of a file the card lists (never a name it does not list); ModuleError 404 otherwise."""
    for f in doc["files"]:
        if f["name"] == name:
            return f
    raise ModuleError("unknown module file", 404)


def cache_path(mid: str, version: str, name: str) -> Path:
    """Where the server keeps a file of a module (ids, versions and names are validated before they get here)."""
    return cache_root() / mid / version / name


_locks_guard = threading.Lock()                         # guards _locks
_locks: dict[str, threading.Lock] = {}


def _lock_for(path: Path) -> threading.Lock:
    """One lock per cached file: two installs at once download it once, another file never waits for it."""
    with _locks_guard:
        return _locks.setdefault(str(path), threading.Lock())


def _https_only(request) -> None:
    """httpx request hook: every hop of a download, redirects included, is https (not only the final address)."""
    if request.url.scheme != "https":
        raise ModuleError(f"refused a non-https address in the download ({str(request.url)[:80]})", 502)


def _sidecar(path: Path) -> Path:
    """The hidden file next to a cached file holding the SHA-256 it was checked against (names never start with '.')."""
    return path.with_name(f".{path.name}.sha256")


def _stamp(st: os.stat_result) -> str:
    """What says a file was not rewritten since it was hashed: its modification time (ns), inode and size."""
    return f"{st.st_mtime_ns} {st.st_ino} {st.st_size}"


def write_hash_record(path: Path, sha: str) -> None:
    """Record next to a cached file the SHA-256 it was checked against and the file's stamp (see _stamp), atomically
    (also `devices modules add`)."""
    record = f"{sha} {_stamp(path.stat())}"
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(record)
        os.replace(tmp, _sidecar(path))
    finally:
        Path(tmp).unlink(missing_ok=True)


def _cached(path: Path, size: int, sha: str) -> bool | None:
    """True: the cached file is the card's (its size, and the hash recorded next to it while the file keeps the stamp
    recorded with it); False: it is another file (a card changed under the same version, or the file was changed in
    place); None: not in the cache. A file without its record (put there by hand) or whose stamp changed is hashed
    again, and recorded when it matches."""
    try:
        st = path.stat()
    except OSError:
        return None
    if not path.is_file():
        return None
    if st.st_size != size:
        return False
    try:
        record = _sidecar(path).read_text().split(" ", 1)
    except OSError:
        record = []
    if record and record[0].strip() != sha:
        return False
    if len(record) == 2 and record[1].strip() == _stamp(st):
        return True
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha:
            return False
    try:
        write_hash_record(path, sha)
    except OSError:                                     # read-only cache: checked again next time, still served
        pass
    return True


def _download(url: str, dest: Path, size: int, sha: str) -> None:
    """Download `url` into `dest`: https only (every redirect hop too), at most `size` bytes (and MAX_MODULE_FILE),
    SHA-256 checked; written to a temporary file of the same folder and renamed, so a failure leaves nothing behind;
    the hash is recorded next to it (see _cached)."""
    import httpx
    _url(url, dest.name)
    if size > MAX_MODULE_FILE:
        raise ModuleError(f"file {dest.name}: size is over the limit of {MAX_MODULE_FILE} bytes", 502)
    limit = size
    try:
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=dest.parent)
    except OSError as e:                                # disk full, folder not writable: said, not a raw 500
        raise ModuleError(f"the module file could not be saved on the server: {e.strerror or e}", 507) from None
    try:
        h, got, deadline = hashlib.sha256(), 0, time.monotonic() + DOWNLOAD_MAX_SECONDS
        with os.fdopen(fd, "wb") as out:
            try:
                with httpx.Client(transport=_TRANSPORT, follow_redirects=True, timeout=DOWNLOAD_TIMEOUT,
                                  event_hooks={"request": [_https_only]}) as client, \
                        client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as r:
                    r.raise_for_status()
                    declared = r.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > limit:
                        raise ModuleError(f"file {dest.name}: the download is larger than its size in the card", 502)
                    for chunk in r.iter_raw(1 << 20):     # the bytes the card hashes, never decoded
                        if time.monotonic() > deadline:
                            raise ModuleError(f"file {dest.name}: the download took more than "
                                              f"{DOWNLOAD_MAX_SECONDS} s", 502)
                        got += len(chunk)
                        if got > limit:
                            raise ModuleError(f"file {dest.name}: the download is larger than its size in the card",
                                              502)
                        h.update(chunk)
                        out.write(chunk)
            except httpx.HTTPError as e:                # offline, release gone: said, not a raw 500
                raise ModuleError(f"file {dest.name} could not be downloaded: {str(e)[:200]}", 502) from None
        if got != size:
            raise ModuleError(f"file {dest.name}: downloaded {got} bytes, the card says {size}", 502)
        if h.hexdigest() != sha:
            raise ModuleError(f"file {dest.name}: the download does not match its checksum", 502)
        os.replace(tmp, dest)
        write_hash_record(dest, sha)
    except OSError as e:
        raise ModuleError(f"the module file could not be saved on the server: {e.strerror or e}", 507) from None
    finally:
        Path(tmp).unlink(missing_ok=True)


def _ensure(mid: str, version: str, name: str) -> Path:
    """Blocking part of ensure_file (run in a thread)."""
    doc = get(mid)
    if doc["version"] != version:
        raise ModuleError("unknown module version", 404)
    f = file_entry(doc, name)
    path = cache_path(mid, version, name)
    lock = _lock_for(path)
    if not lock.acquire(timeout=LOCK_WAIT):             # two installs at once: the second waits, then finds the file
        raise ModuleError("the module file is still being downloaded by the server, retry later", 503)
    try:
        state = _cached(path, f["size"], f["sha256"])
        if state:
            return path
        if not f.get("url"):
            raise ModuleError("module file missing on the server" if state is None else
                              "the module file on the server does not match its card (publish it again: maxxing "
                              "devices modules add)", 404)
        log.info("downloading link module file %s/%s/%s", mid, version, name)
        _download(f["url"], path, f["size"], f["sha256"])
    finally:
        lock.release()
    return path


async def ensure_file(mid: str, version: str, name: str) -> Path:
    """The cached file `name` of module `mid` at `version` (the card's), downloaded first when the card gives its
    url and the cache does not have it yet; ModuleError (404 unknown or missing, 502 download, 503 the same file is
    still downloading, 507 disk). Runs in the module pool: installs waiting for a slow download never hold the
    threads the rest of the server shares."""
    return await asyncio.get_running_loop().run_in_executor(_POOL, _ensure, mid, version, name)
