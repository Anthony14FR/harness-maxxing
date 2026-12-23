"""Attachments: the files sent in conversations, kept only as long as they are useful (Settings -> Attachments).

Where: the `attachments/` folders of the workspace (`roots()`): the workspace root's, a project's, a topic's, an
agent's (<topic>/agents/<a>/attachments) and an agent group's (<project>/groups/<g>/attachments), with their
YYYY-MM/ month folders (and voice/YYYY-MM/ for the dictations kept by api/voice.py). Team attachments
(<workspace>/team/attachments) are not handled here. A conversation keeps only the PATH of a file.

Always on (hygiene):
- the same file twice: an upload identical (size, then SHA-256) to a file already in the same attachments/ folder is
  dropped and the existing path is returned (`after_upload`, called by the upload routes);
- files never sent: the web app deletes a file removed from the box, a cleared draft's and the draft's of a deleted
  session (`discard`: only an upload recorded by `after_upload`, shared by no other upload, named by no message).
  A page closed abruptly cannot tell the server: the sweep of each pass moves to the Harness trash an upload older
  than UNSENT_H hours that no message names (session logs and queues, sessions in the trash, agents' threads, groups'
  conversations) and that no draft of a browser named in the last HELD_DAYS days (`held`, the web app reports the
  files of its drafts: they live in the browser's localStorage).

Setting `attachments_cleanup` (off by default), at each pass:
- voice recordings whose transcription succeeded (a voice message followed by its transcript in the session's log,
  or a dictation kept under attachments/voice/, kept only once transcribed) -> deleted `attachments_voice_hours`
  after (0 = at the first pass once its turn ended). A failed transcription keeps its audio;
- pictures (.jpg .jpeg .png .webp) older than `attachments_image_hours`: re-encoded IN PLACE, same path, same format,
  at most IMAGE_PX px on their longest side (ffmpeg), when that saves at least SLIM_MIN of the bytes (`_slim`). The
  path every message, every transcript of Claude and every thumbnail knows stays valid: nothing is renamed;
- videos, archives and any other file over `attachments_big_mb` MB older than `attachments_big_days` days: deleted;
- an archived session: its attachments that no other live session (not archived), agent thread, group or draft
  names go to the Harness trash, one item per session (`_archived`); unarchiving it, or restoring it from the trash,
  brings them back (`restore_for`). Moving a session to the trash does the same (`session_trashed`).
The first pass after the setting is switched on moves to the trash what it would delete, and the originals of the
pictures it re-encodes (restorable for trash.KEEP_DAYS days; Settings -> Trash, "Attachments ..." items).
"Free up space" (Settings -> System -> Disk space, cleanup.py part `attachments`) runs the same rules once, setting
on or off, always into the trash.

Never: a file outside an attachments/ folder, through a symbolic link (links are never followed nor moved through),
a hidden file (an upload or a re-encoding in progress), a file of a topic where a session is running or that a
running session names.

Runs in a background thread of the server (`start_background`): a pass PASS_S after the start, then every PASS_S, and
soon after a turn ends while the setting is on. Incremental, under <state>/attachments/:
- files.json: the attachment folders' listings, re-read only when a folder changed (its mtime; a folder changed in the
  last hour is read again each pass: a file still being written), and the pictures already looked at (`slim`);
- refs.json: the paths each message source names (session logs read from where the last pass stopped: only the new
  lines; agents' threads and groups' conversations the same way; logs of trashed sessions once);
- state.json: uploads not yet sent (`uploads`), the files of the browsers' drafts (`held`), archived sessions done,
  whether the first pass ran, the result of the last pass.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from . import bus, config

log = logging.getLogger("maxxing.attachments")

MB = 1024 * 1024
PASS_S = 15 * 60                 # a pass every 15 minutes
FIRST_PASS_S = 120               # ... the first one 2 minutes after the server started
KICK_S = 30                      # a turn ended while the setting is on: a pass at most this long after
UNSENT_H = 24                    # an upload no message names after this long goes to the trash
HELD_MAX = 2000                  # files kept as held at most (the newest): a looping client must not grow state.json
HELD_DAYS = 30                   # a file a browser's draft named in the last 30 days is never swept
RACY_S = 3600                    # a folder changed in the last hour is listed again at each pass
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXT = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp", ".ogv", ".ts", ".m2ts"}
ARCHIVE_EXT = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".7z", ".rar", ".zst", ".iso", ".dmg"}
IMAGE_PX = 1600                  # longest side of a re-encoded picture
SLIM_MIN = 0.25                  # kept only when at least 25 % lighter
SLIM_MIN_BYTES = 300 * 1024      # a lighter picture is left as it is
SLIM_BUDGET_S = 300              # pictures re-encoded for at most 5 minutes per pass (the rest at the next one)
DEPTH = 4                        # folders below attachments/ looked into
DEFAULTS = {"attachments_cleanup": False, "attachments_voice_hours": 0, "attachments_image_hours": 24,
            "attachments_big_days": 7, "attachments_big_mb": 20}
LIMITS = {"attachments_voice_hours": (0, 24 * 365), "attachments_image_hours": (1, 24 * 365),
          "attachments_big_days": (1, 3650), "attachments_big_mb": (1, 100000)}

_pass_lock = threading.Lock()     # one pass at a time
_refs_lock = threading.Lock()     # refs.json brought up to date (a pass, a discard, a session to the trash)
_state_lock = threading.RLock()   # state.json read-modify-write (uploads, drafts, passes); restore_for -> restore_item
_hashes: dict[tuple[str, int, int], str] = {}
_kick = threading.Event()
_started = False


# ---- settings ----------------------------------------------------------------------------------
def settings(cfg: dict | None = None) -> dict:
    cfg = cfg if cfg is not None else config.load_config()
    out: dict[str, Any] = {"attachments_cleanup": cfg.get("attachments_cleanup") is True}   # "false" by hand: off
    for k, (lo, hi) in LIMITS.items():
        v = cfg.get(k, DEFAULTS[k])
        if not isinstance(v, int) or isinstance(v, bool):
            v = DEFAULTS[k]
        out[k] = v if lo <= v <= hi else DEFAULTS[k]
    return out


# ---- where ---------------------------------------------------------------------------------------
def _subdirs(d: Path) -> list[Path]:
    try:
        with os.scandir(d) as it:
            return [Path(e.path) for e in it if not e.name.startswith(".") and e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def roots() -> list[tuple[str, Path]]:
    """(owner path, its attachments/ folder) of every attachments folder of the workspace (never through a link)."""
    ws = config.workspace()
    out: list[tuple[str, Path]] = []

    def add(owner: str, d: Path) -> None:
        a = d / "attachments"
        if a.is_dir() and not a.is_symlink():
            out.append((owner, a))
    add("", ws)
    for p in _subdirs(ws / "projects"):
        pp = f"projects/{p.name}"
        add(pp, p)
        for t in _subdirs(p / "topics"):
            add(f"{pp}/topics/{t.name}", t)
            for a in _subdirs(t / "agents"):
                add(f"{pp}/topics/{t.name}/agents/{a.name}", a)
        for g in _subdirs(p / "groups"):
            add(f"{pp}/groups/{g.name}", g)
    return out


_OWNER_RE = re.compile(r"^(?:projects/[^/]+(?:/topics/[^/]+(?:/agents/[^/]+)?|/groups/[^/]+)?)?$")


def _att_index(parts: list[str] | tuple[str, ...]) -> int:
    """Index of the attachments/ folder of an owner in a workspace-relative path, -1 if none (a project or topic may
    itself be called "attachments")."""
    return next((j for j, x in enumerate(parts[:-1]) if x == "attachments" and _OWNER_RE.match("/".join(parts[:j]))), -1)


def owner_of(path: str | Path) -> str | None:
    """The owner path ("" = the workspace root) of a file under an attachments/ folder of the workspace, else None:
    a path elsewhere, with a symbolic link anywhere below the workspace, or that is not a regular file."""
    ws = str(config.workspace()).rstrip("/")
    s = str(path)
    if not s.startswith(ws + "/") or "\0" in s:
        return None
    rel = s[len(ws) + 1:]
    parts = rel.split("/")
    if any(x in ("", ".", "..") for x in parts):
        return None
    i = _att_index(parts)
    owner = "/".join(parts[:i])
    if i < 0 or len(parts) - i - 1 > DEPTH + 1:
        return None
    cur = Path(ws)
    for x in parts:
        cur = cur / x
        try:
            st = os.lstat(cur)
        except OSError:
            return None
        if stat.S_ISLNK(st.st_mode):
            return None
    return owner if stat.S_ISREG(st.st_mode) else None


# ---- state files -------------------------------------------------------------------------------
def _dir() -> Path:
    return config.state_dir("attachments")


def _read(name: str) -> dict:
    d = config.read_json(_dir() / name, {})
    return d if isinstance(d, dict) else {}


def _write(name: str, data: dict) -> None:
    try:
        config.write_json(_dir() / name, data)
    except (OSError, ValueError):
        log.warning("cannot write %s", name, exc_info=True)


def _state() -> dict:
    st = _read("state.json")
    for k in ("uploads", "held", "archived", "kept"):
        if not isinstance(st.get(k), dict):
            st[k] = {}
    return st


# ---- listing -------------------------------------------------------------------------------------
def _scan(idx: dict) -> dict[str, tuple[int, int, str]]:
    """path -> (size, mtime_ns, owner) of every file of the attachments folders; idx["dirs"] keeps the listings."""
    old = idx.get("dirs") if isinstance(idx.get("dirs"), dict) else {}
    new: dict[str, list] = {}
    files: dict[str, tuple[int, int, str]] = {}
    now_ns = time.time_ns()
    for owner, root in roots():
        stack = [(root, 0)]
        while stack:
            d, depth = stack.pop()
            try:
                st = os.lstat(d)
            except OSError:
                continue
            if not stat.S_ISDIR(st.st_mode):
                continue
            key = str(d)
            hit = old.get(key)
            if isinstance(hit, list) and len(hit) == 3 and hit[0] == st.st_mtime_ns and \
                    now_ns - st.st_mtime_ns > RACY_S * 10**9:
                entries, subs = hit[1], hit[2]
            else:
                entries, subs = {}, []
                try:
                    with os.scandir(d) as it:
                        for e in it:
                            if e.name.startswith("."):
                                continue
                            try:
                                if e.is_symlink():
                                    continue
                                if e.is_dir(follow_symlinks=False):
                                    subs.append(e.name)
                                elif e.is_file(follow_symlinks=False):
                                    s = e.stat(follow_symlinks=False)
                                    entries[e.name] = [s.st_size, s.st_mtime_ns]
                            except OSError:
                                continue
                except OSError:
                    continue
            new[key] = [st.st_mtime_ns, entries, subs]
            for name, (size, mt) in entries.items():
                files[os.path.join(key, name)] = (int(size), int(mt), owner)
            if depth < DEPTH:
                stack += [(d / s, depth + 1) for s in subs]
    idx["dirs"] = new
    return files


# ---- what names which file ---------------------------------------------------------------------
def _walk(v: Any, a: set, voice: set, depth: int = 0) -> None:
    """Collect the paths of `attachments` / `files` / `voice` lists anywhere in a JSON value."""
    if depth > 8:
        return
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ("attachments", "files", "voice") and isinstance(x, list):
                for y in x:
                    p = y.get("path") if isinstance(y, dict) else y
                    if isinstance(p, str) and "/attachments/" in p:
                        (voice if k == "voice" else a).add(p)
            if isinstance(x, (dict, list)):
                _walk(x, a, voice, depth + 1)
    elif isinstance(v, list):
        for x in v:
            if isinstance(x, (dict, list)):
                _walk(x, a, voice, depth + 1)


_TEXT_PATH = re.compile(r"(/[^\s`'\"<>()\[\]]+/attachments/[^\s`'\"<>()\[\]]+)")


# (the path starts right after the quote: the apostrophe of "l'ancien" opens nothing)
_QUOTED = re.compile(r"`(/[^`\n]{1,1000})`|\"(/[^\"\n]{1,1000})\"|'(/[^'\n]{1,1000})'")
_REFS_V = 2                                      # 2: a path with spaces, quoted or alone on its line, is read whole


def _text_paths(text: str) -> set[str]:
    """The attachment paths a message names: up to the next space, or whole (spaces included) when between quotes
    or backticks, or alone on its line (alone or after the `>` of a quote). Linear in the text."""
    found = {m.rstrip(".,;:!?") for m in _TEXT_PATH.findall(text)}
    spans = [next(g for g in m.groups() if g is not None) for m in _QUOTED.finditer(text)]
    for line in text.split("\n"):
        spans.append(line.strip().removeprefix(">"))
    for sp in spans:
        sp = sp.strip()
        i = sp.find("/attachments/")
        if sp.startswith("/") and 0 < i < len(sp) - len("/attachments/"):
            found.add(sp)
    return found


def _new_entry(ino: int) -> dict:
    return {"ino": ino, "off": 0, "a": [], "v": [], "ok": {}, "pend": [], "q": _REFS_V}


def _scan_source(refs: dict, key: str, path: Path) -> None:
    """Read what was appended to `path` since the last pass and add the paths it names to refs[key]."""
    try:
        st = os.stat(path)
    except OSError:
        return
    e = refs.get(key)
    if not isinstance(e, dict) or e.get("ino") != st.st_ino or e.get("q") != _REFS_V \
            or st.st_size < int(e.get("off") or 0):
        e = _new_entry(st.st_ino)               # a new file, or rewritten (compacted): read from the start
    refs[key] = e
    off = int(e.get("off") or 0)
    if st.st_size == off:
        return
    a, voice = set(e.get("a") or []), set(e.get("v") or [])
    ok = dict(e.get("ok") or {})
    pend = list(e.get("pend") or [])
    try:
        with open(path, "rb") as f:
            f.seek(off)
            rest = b""
            while True:
                chunk = f.read(4 * MB)
                if not chunk:
                    break
                buf = rest + chunk
                end = buf.rfind(b"\n")
                if end < 0:
                    rest = buf
                    continue
                for line in buf[:end].split(b"\n"):
                    if b"/attachments/" not in line and b'"mx_voice"' not in line:
                        continue
                    try:
                        ev = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if not isinstance(ev, dict):
                        continue
                    if ev.get("type") == "mx_voice":       # the transcript of the voice message just before
                        if pend and str(ev.get("text") or "").strip() and not ev.get("error"):
                            at = ev.get("at") if isinstance(ev.get("at"), (int, float)) else time.time()
                            for p in pend:
                                ok[p] = float(at)
                        pend = []
                        continue
                    va: set = set()
                    _walk(ev, a, va)
                    voice |= va
                    if ev.get("type") == "mx_user" and isinstance(ev.get("text"), str):
                        a |= _text_paths(ev["text"][:200_000])   # a quoted file
                    if ev.get("type") == "mx_user":
                        pend = sorted(va)
                off += end + 1
                rest = buf[end + 1:]
    except OSError:
        return
    e.update(off=off, a=sorted(a), v=sorted(voice), ok=ok, pend=pend)


def _refresh_refs(refs: dict) -> tuple[dict[str, dict], list[str]]:
    """Bring refs up to date -> (metas of the sessions, keys of the sessions in the trash)."""
    from . import trash
    from .sessions import store
    metas: dict[str, dict] = {}
    seen: set[str] = set()
    for sid in store.list_ids():
        m = store.read_cached(sid)
        if not isinstance(m, dict):
            continue
        metas[sid] = m
        seen.add("s:" + sid)
        _scan_source(refs, "s:" + sid, store.log_path(sid))
    others: list[Path] = []
    for d in (config.STATE / "agents", config.STATE / "agents" / "rooms"):
        with contextlib.suppress(OSError):
            others += [p for p in d.glob("*.jsonl") if p.is_file()]
    tdir = trash.trash_dir()
    trashed: list[str] = []
    with contextlib.suppress(OSError):
        for p in list(tdir.glob("*/*.log")) + list(tdir.glob("*.sessions/*.log")):
            k = "t:" + str(p)
            trashed.append(k)
            seen.add(k)
            _scan_source(refs, k, p)
    for p in others:
        k = "f:" + str(p)
        seen.add(k)
        _scan_source(refs, k, p)
    now = time.time()
    for k in list(refs):
        if k in seen:
            refs[k].pop("gone", None)
        elif k.startswith("s:"):                 # a session gone (trash, deleted): kept a while for restore_for
            gone = refs[k].setdefault("gone", now)
            if now - float(gone) > 40 * 86400:
                del refs[k]
        else:
            del refs[k]
    return metas, trashed


def _fresh_refs() -> tuple[dict, dict[str, dict]]:
    """refs.json brought up to date and saved -> (refs, metas of the sessions)."""
    with _refs_lock:
        r = _read("refs.json")
        refs = r.get("refs") if isinstance(r.get("refs"), dict) else {}
        metas, _trashed = _refresh_refs(refs)
        _write("refs.json", {"refs": refs})
    return refs, metas


def _named(e: dict) -> set[str]:
    return set(e.get("a") or []) | set(e.get("v") or [])


def _queue_refs(m: dict) -> set[str]:
    a: set = set()
    _walk({"queue": m.get("queue")} if isinstance(m.get("queue"), list) else {}, a, a)
    for j in (m.get("voice_jobs") or {}).values() if isinstance(m.get("voice_jobs"), dict) else []:
        if isinstance(j, dict) and isinstance(j.get("path"), str):
            a.add(j["path"])
    return a


def _busy(m: dict) -> bool:
    return m.get("state") == "running" or bool(m.get("queue")) or bool(m.get("voice_jobs"))


class _Ctx:
    """What a pass knows about the messages."""

    def __init__(self, refs: dict, metas: dict[str, dict], st: dict) -> None:
        self.refs, self.metas = refs, metas
        self.named: set[str] = set()              # named by anything (sessions, trash, agents, queues)
        self.sent: set[str] = set()               # named by a written message (logs, trash, agents): not a queue
        self.live: dict[str, set[str]] = {}       # session -> what it names (log + queue)
        self.voice: set[str] = set()              # every voice recording of a voice message
        self.voice_ok: dict[str, float] = {}      # transcribed -> when
        self.busy_paths: set[str] = set()
        self.busy_owners: set[str] = set()
        for k, e in refs.items():
            if not isinstance(e, dict):
                continue
            n = _named(e)
            self.named |= n
            self.sent |= n
            self.voice |= set(e.get("v") or [])
            for p, at in (e.get("ok") or {}).items():
                with contextlib.suppress(TypeError, ValueError):
                    self.voice_ok[p] = max(self.voice_ok.get(p, 0.0), float(at))
        for sid, m in metas.items():
            q = _queue_refs(m)
            mine = _named(refs.get("s:" + sid) or {}) | q
            self.named |= q
            self.live[sid] = mine
            if _busy(m):
                self.busy_paths |= mine
                self.busy_owners.add(str(m.get("path") or ""))
        cut = time.time() - HELD_DAYS * 86400
        self.held = {p for p, at in st["held"].items() if isinstance(at, (int, float)) and at >= cut}

    def busy(self, path: str, owner: str) -> bool:
        if path in self.busy_paths or owner in self.busy_owners:
            return True
        if "/groups/" in owner:                    # a group's files: read by the agents of its project
            proj = owner.split("/groups/")[0] + "/"
            return any(o.startswith(proj) for o in self.busy_owners)
        return False


# ---- the Harness trash -------------------------------------------------------------------------
def _to_trash(paths: Iterable[str], title: str, sid: str | None = None, where: str = "",
              copy: bool = False) -> tuple[str | None, set[str]]:
    """Move (`copy`: copy) these files into one trash item (their tree under the workspace kept) -> (item id, paths
    moved)."""
    from . import trash, workspace_time
    paths = [p for p in dict.fromkeys(paths) if owner_of(p) is not None]
    if not paths:
        return None, set()
    ws = config.workspace()
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "attachments"
    base = f"{workspace_time.stamp()}-attachments-{slug}"
    dest, n = trash.trash_dir() / base, 1
    while True:                                    # the name reserved by its sidecar, as trash.trash_session does
        sidecar = dest.with_name(dest.name + ".json")
        if not os.path.lexists(dest):
            try:
                os.close(os.open(sidecar, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
                break
            except FileExistsError:
                pass
        n += 1
        dest = trash.trash_dir() / f"{base}-{n}"
    side = {"original": str(ws), "at": time.time(), "kind": "attachments", "title": title, "path": where,
            **({"sid": sid} if sid else {})}
    moved: list[str] = []
    try:
        config.write_json(sidecar, {**side, "files": []})
        dest.mkdir()
        for p in paths:
            rel = os.path.relpath(p, ws)
            target = dest / rel
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if owner_of(p) is None:            # changed since (a link put there): left alone
                    continue
                shutil.copy2(p, target, follow_symlinks=False) if copy else shutil.move(p, target)
            except OSError:
                log.warning("cannot move %s to the trash", p, exc_info=True)
                continue
            moved.append(rel)
        if not moved:
            shutil.rmtree(dest, ignore_errors=True)
            sidecar.unlink(missing_ok=True)
            return None, set()
        config.write_json(sidecar, {**side, "files": moved})
    except OSError:
        log.exception("attachments to the trash")
        if not moved:
            shutil.rmtree(dest, ignore_errors=True)
            sidecar.unlink(missing_ok=True)
            return None, set()
    _trash_changed()
    return dest.name, {str(ws / r) for r in moved}


def _trash_changed() -> None:
    from . import cleanup, trash
    trash.invalidate_sizes()
    cleanup.forget()
    bus.invalidate("trash")


def restore_item(item: Path, side: dict, only: set[str] | None = None) -> dict:
    """Put the files of an attachments item of the trash back where they were (trash.restore). A place taken since
    keeps its file, unless it is the lighter copy this module made of that picture. `only`: these paths only."""
    from . import trash
    ws = config.workspace()
    if side.get("original") and Path(side["original"]) != ws:     # the workspace moved since: left in the trash
        return {"ok": False, "kind": "attachments", "restored_to": side.get("path") or "", "sessions": 0, "files": 0,
                "left": len(side.get("files") or []), "error": "workspace_changed"}
    slim = _read("files.json").get("slim") or {}
    done = left = 0
    back: list[str] = []
    errors: list[OSError] = []
    for cur, _dirs, names in os.walk(item, onerror=errors.append):
        for name in names:
            src = Path(cur) / name
            rel = os.path.relpath(src, item)
            dest = ws / rel
            if only is not None and str(dest) not in only:
                left += 1
                continue
            parts = Path(rel).parts
            i = _att_index(parts)
            if ".." in parts or i < 0:
                left += 1
                continue
            owner_dir = ws.joinpath(*parts[:i])
            if not owner_dir.is_dir() or _link_below(ws, dest.parent):   # its topic is gone: stays in the trash
                left += 1
                continue
            try:
                over = os.path.lexists(dest)
                if over:
                    st = os.lstat(dest)
                    mark = slim.get(str(dest))
                    if not (stat.S_ISREG(st.st_mode) and isinstance(mark, list) and mark[:2] == [st.st_size, st.st_mtime_ns]
                            and len(mark) > 2 and mark[2] == "s"):
                        left += 1
                        continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not over:                       # never over a file put there since (FileExistsError: stays)
                    trash._move_back(src, dest)
                else:                              # the lighter copy this module made: replaced by its original
                    os.replace(src, dest) if _same_fs(src, dest.parent) else shutil.move(str(src), str(dest))
                done += 1
                back.append(str(dest))
            except OSError:
                if os.path.lexists(src):           # gone from the trash meanwhile (restored or deleted): not left
                    left += 1
    left += sum(not isinstance(e, FileNotFoundError) for e in errors)   # a folder that could not be read: the item stays
    if back:                                       # put back by hand: never taken again by the age rules
        with _state_lock:
            st = _state()
            st["kept"].update({p: time.time() for p in back})
            _write("state.json", st)
        _usage["at"] = 0.0
    if not left:
        shutil.rmtree(item, ignore_errors=True)
        item.with_name(item.name + ".json").unlink(missing_ok=True)
    elif (only is None or done) and item.exists():   # an item emptied meanwhile: no sidecar written again
        with contextlib.suppress(OSError, ValueError):     # what is left stays listed with the right count
            remaining = [os.path.relpath(Path(c) / n, item) for c, _d, ns in os.walk(item) for n in ns]
            config.write_json(item.with_name(item.name + ".json"), {**side, "files": remaining})
    _trash_changed()
    bus.invalidate("files")
    return {"ok": bool(done) or not left, "kind": "attachments", "restored_to": side.get("path") or "", "sessions": 0,
            "files": done, "left": left}


def _same_fs(a: Path, b: Path) -> bool:
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def _link_below(ws: Path, d: Path) -> bool:
    """A symbolic link between the workspace and `d` (included)."""
    try:
        rel = d.relative_to(ws)
    except ValueError:
        return True
    cur = ws
    for x in rel.parts:
        cur = cur / x
        if cur.is_symlink():
            return True
    return False


def _items() -> list[tuple[Path, dict]]:
    from . import trash
    out = []
    with contextlib.suppress(OSError):
        for side_p in trash.trash_dir().glob("*-attachments-*.json"):
            item = side_p.with_name(side_p.name[:-5])
            side = config.read_json(side_p, {})
            if isinstance(side, dict) and side.get("kind") == "attachments" and item.is_dir():
                out.append((item, side))
    return out


def restore_for(sid: str, still_archived_at: float | None = None) -> int:
    """A session back (unarchived, restored from the trash): its attachments come back from the trash -> files.
    `still_archived_at`: it is still archived (restored from the trash as it was): not moved again by the next pass."""
    with _state_lock:
        refs = _read("refs.json").get("refs") or {}
        mine = _named(refs.get("s:" + sid) or {})
        n = 0
        ws = config.workspace()
        for item, side in _items():
            if side.get("sid") == sid:
                n += int(restore_item(item, side).get("files") or 0)
            elif mine and side.get("sid") and any(str(ws / r) in mine for r in side.get("files") or []):
                # a file it shares, taken with another archived or deleted session (never an age rule's item)
                n += int(restore_item(item, side, only=mine).get("files") or 0)
        st = _state()
        if still_archived_at is None:
            st["archived"].pop(sid, None)
        else:
            st["archived"][sid] = still_archived_at
        _write("state.json", st)
    return n


def back_if_archived(sid: str) -> int:
    """A session unarchived by a message: its attachments back when a pass had moved them."""
    with _state_lock:
        if sid not in _state()["archived"]:
            return 0
        return restore_for(sid)


# ---- uploads -------------------------------------------------------------------------------------
def _sha(path: str, size: int, mt: int) -> str | None:
    key = (path, size, mt)
    if key in _hashes:
        return _hashes[key]
    h = hashlib.sha256()
    try:
        with open(path, "rb", buffering=0) as f:
            while chunk := f.read(MB):
                h.update(chunk)
    except OSError:
        return None
    if len(_hashes) > 4096:
        _hashes.clear()
    _hashes[key] = h.hexdigest()
    return _hashes[key]


def _same_in(root: Path, new: Path, size: int, skip: set[str] = frozenset()) -> str | None:  # type: ignore[assignment]
    """A file of `root` (attachments folder) with the same bytes and extension as `new`, else None. `skip`: files
    not to match (the other files of the same upload, not checked yet)."""
    if size == 0:
        return None
    ext = os.path.splitext(str(new))[1].lower()
    cands = []
    for cur, dirs, names in os.walk(root):          # os.walk never follows links to folders
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in names:
            p = os.path.join(cur, n)
            if n.startswith(".") or p == str(new) or p in skip or os.path.splitext(n)[1].lower() != ext:
                continue
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode) and st.st_size == size:
                cands.append((p, st.st_mtime_ns))
    if not cands:
        return None
    try:
        nst = os.lstat(new)
    except OSError:
        return None
    mine = _sha(str(new), size, nst.st_mtime_ns)
    for p, mt in cands:
        if mine and _sha(p, size, mt) == mine:
            return p
    return None


_pending: dict[str, float] = {}       # saved by an upload route, not yet through `after_upload` (any request)
_pending_lock = threading.Lock()
PENDING_S = 3600                      # (one whose request died between the two calls is forgotten after that)


def expect(path: str) -> None:
    """A file just saved by an upload route that will call `after_upload` (`drop` on any other way out): the other
    requests, sent in parallel, must not take it for a file that is already there."""
    now = time.time()
    with _pending_lock:
        for p in [p for p, at in _pending.items() if now - at > PENDING_S]:
            del _pending[p]
        _pending[str(path)] = now


def drop(paths) -> None:
    with _pending_lock:
        for p in paths:
            _pending.pop(str(p), None)


def after_upload(saved: list[dict]) -> list[dict]:
    """Files just saved by an upload route: one identical to a file of the same attachments folder is dropped for
    that file (its path returned instead, its date renewed: it was just sent again); each is recorded as an upload
    (the sweep and `discard` act only on those)."""
    now = time.time()
    try:
        return _after_upload(saved, now)
    finally:
        drop(str(d.get("path") or "") for d in saved)


def _after_upload(saved: list[dict], now: float) -> list[dict]:
    out = []
    with _state_lock:
        with _pending_lock:                                   # (read under the lock: a parallel request already
            waiting = set(_pending)                           # checked is a match, one still to check is not)
        waiting |= {str(d.get("path") or "") for d in saved}
        st = _state()
        for d in saved:
            p = str(d.get("path") or "")
            waiting.discard(p)
            drop([p])                                         # checked now: recorded below, a match for the others
            owner = owner_of(p)
            if owner is None:
                out.append(d)
                continue
            root = config.workspace() / owner / "attachments" if owner else config.workspace() / "attachments"
            try:
                same = _same_in(root, Path(p), int(d.get("size") or os.lstat(p).st_size), waiting)
            except OSError:
                same = None
            with _pending_lock:
                if same in _pending:                          # a request that began after the list was taken
                    same = None
            if same and owner_of(same) is not None:
                try:
                    os.utime(same, None, follow_symlinks=False)   # renewed first: on failure the new file stays
                    os.unlink(p)
                except OSError:
                    same = None
            if same:
                d = {**d, "path": same, "name": os.path.basename(same)}
                rec = st["uploads"].get(same)
                if isinstance(rec, list) and len(rec) == 2:
                    rec[0], rec[1] = now, int(rec[1]) + 1         # sent again now: its 24 hours start again
                out.append(d)
                continue
            st["uploads"][p] = [now, 1]
            out.append(d)
        _write("state.json", st)
    return out


def held(paths: list[str]) -> int:
    """The files of a browser's drafts (localStorage): never swept for HELD_DAYS days."""
    now = time.time()
    cut = now - HELD_DAYS * 86400
    with _state_lock:
        st = _state()
        h = {p: at for p, at in st["held"].items() if isinstance(at, (int, float)) and at >= cut}
        for p in paths[:2000]:
            if isinstance(p, str) and "/attachments/" in p and len(p) < 4096 and owner_of(p) is not None:
                h[p] = now
        if len(h) > HELD_MAX:
            h = dict(sorted(h.items(), key=lambda kv: kv[1], reverse=True)[:HELD_MAX])
        st["held"] = h
        _write("state.json", st)
        return len(h)


def discard(paths: list[str]) -> list[str]:
    """Files removed from a message box before they were sent: deleted when each is an upload of ours, shared by no
    other upload (the same file sent twice is kept once) and named by no message. -> the paths deleted."""
    refs, metas = _fresh_refs()
    with _state_lock:
        st = _state()
        ctx = _Ctx(refs, metas, st)
        out = []
        for p in paths[:100]:
            rec = st["uploads"].get(p)
            if not isinstance(rec, list) or len(rec) != 2 or int(rec[1]) > 1 or p in ctx.named or p in ctx.busy_paths:
                continue
            if owner_of(p) is None:
                continue
            with contextlib.suppress(OSError):
                os.unlink(p)
                out.append(p)
            st["uploads"].pop(p, None)
            st["held"].pop(p, None)
        if out:
            _write("state.json", st)
    if out:
        _usage["at"] = 0.0
        bus.invalidate("files")
    return out


# ---- pictures --------------------------------------------------------------------------------------
_autorotate: dict[str, bool] = {}


def _jpeg_orientation(path: str) -> int:
    """EXIF orientation of a JPEG (1 = as stored), read from its APP1 segment."""
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return 1
            for _ in range(32):
                head = f.read(4)
                if len(head) < 4 or head[0] != 0xFF:
                    return 1
                marker, length = head[1], struct.unpack(">H", head[2:])[0]
                if marker == 0xDA:
                    return 1
                data = f.read(length - 2)
                if marker == 0xE1 and data[:6] == b"Exif\0\0":
                    t = data[6:]
                    e = "<" if t[:2] == b"II" else ">"
                    ifd = struct.unpack(e + "I", t[4:8])[0]
                    count = struct.unpack(e + "H", t[ifd:ifd + 2])[0]
                    for i in range(count):
                        entry = t[ifd + 2 + 12 * i: ifd + 14 + 12 * i]
                        if struct.unpack(e + "H", entry[:2])[0] == 0x0112:
                            return struct.unpack(e + "H", entry[8:10])[0]
                    return 1
    except (OSError, struct.error, IndexError):
        return 1
    return 1


def _jpeg_size(path: str) -> tuple[int, int] | None:
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return None
            while True:
                head = f.read(4)
                if len(head) < 4 or head[0] != 0xFF:
                    return None
                marker, length = head[1], struct.unpack(">H", head[2:])[0]
                if marker in (0xC0, 0xC1, 0xC2):
                    d = f.read(5)
                    h, w = struct.unpack(">HH", d[1:5])
                    return w, h
                f.seek(length - 2, 1)
    except (OSError, struct.error):
        return None


def _ffmpeg_turns_jpegs(ff: str) -> bool:
    """Does this ffmpeg apply a JPEG's EXIF orientation when it decodes it (recent ones do)? Tried once on a tiny
    picture: an older one would write a turned phone photo without its orientation tag, shown sideways."""
    if ff in _autorotate:
        return _autorotate[ff]
    ok = False
    tmp = config.state_dir("attachments") / ".probe"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        tmp.mkdir()
        src, out = tmp / "in.jpg", tmp / "out.jpg"
        subprocess.run([ff, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", "color=c=red:s=32x16", "-frames:v", "1",
                        str(src)], capture_output=True, timeout=30, check=True)
        d = src.read_bytes()
        tiff = b"MM\x00\x2a" + struct.pack(">I", 8) + struct.pack(">H", 1) + \
            struct.pack(">HHII", 0x0112, 3, 1, 6 << 16) + struct.pack(">I", 0)
        app1 = b"Exif\x00\x00" + tiff
        src.write_bytes(d[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + d[2:])
        subprocess.run([ff, "-v", "error", "-nostdin", "-y", "-i", str(src), "-frames:v", "1", str(out)],
                       capture_output=True, timeout=30, check=True)
        ok = _jpeg_size(str(out)) == (16, 32)
    except (OSError, subprocess.SubprocessError):
        ok = False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _autorotate[ff] = ok
    return ok


def _animated(path: str, ext: str) -> bool:
    """An animated PNG (acTL chunk) or WebP (ANIM chunk): re-encoding one frame would lose the others."""
    try:
        with open(path, "rb") as f:
            head = f.read(256 * 1024)
    except OSError:
        return True
    if ext == ".png":
        i = head.find(b"IDAT")
        return b"acTL" in (head if i < 0 else head[:i])
    return ext == ".webp" and head[:4] == b"RIFF" and b"ANIM" in head[12:4096]


class _Later(Exception):
    """The picture could not be looked at now (no ffmpeg, too slow, disk full...): tried again at a later pass."""


def _slim(path: str) -> str | None:
    """A lighter copy of a picture, same format, written next to it (hidden name) -> its path, or None when it is
    not worth it (the caller marks the picture as looked at). _Later: cannot be made now."""
    ff = shutil.which("ffmpeg")
    if not ff:
        raise _Later("no ffmpeg")
    ext = os.path.splitext(path)[1].lower()
    if ext in (".jpg", ".jpeg") and _jpeg_orientation(path) not in (0, 1) and not _ffmpeg_turns_jpegs(ff):
        return None
    if _animated(path, ext):
        return None
    codec = {".jpg": ["-q:v", "4", "-f", "mjpeg"], ".jpeg": ["-q:v", "4", "-f", "mjpeg"],
             ".png": ["-c:v", "png", "-compression_level", "9", "-f", "image2", "-update", "1"],
             ".webp": ["-c:v", "libwebp", "-quality", "80", "-f", "webp"]}[ext]
    fmt = ",format=rgba|rgb24" if ext == ".png" else ""
    d, name = os.path.split(path)
    try:                                           # a new file of our own (never one already there, nor a link)
        fd, tmp = tempfile.mkstemp(prefix=f".{name}.", suffix=f".slim{ext}", dir=d)
        os.close(fd)
    except OSError as e:
        raise _Later(str(e)) from None
    from .api.files import IMAGE_FORMATS, _capped, _nice
    # picture demuxers only, and no "%" pattern: a text file named .png would else be read as a list of other files
    # (ffconcat) and one of them drawn into the attachment (as in api/files._ffmpeg_thumb)
    single = ["-f", "image2", "-pattern_type", "none"] if "%" in path else []
    cmd = [*_nice(), *_capped(), ff, "-v", "error", "-nostdin", "-y", "-protocol_whitelist", "file",
           "-format_whitelist", IMAGE_FORMATS, "-filter_threads", "1", "-threads", "1", *single, "-i", path,
           "-frames:v", "1", "-map_metadata", "-1",
           "-vf", f"scale='min({IMAGE_PX},iw)':'min({IMAGE_PX},ih)':force_original_aspect_ratio=decrease{fmt}",
           "-threads", "1", *codec, tmp]
    later = None
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        size, new = os.path.getsize(path), os.path.getsize(tmp)
        if r.returncode == 0 and 0 < new <= size * (1 - SLIM_MIN):
            return tmp
        if r.returncode != 0 and b"No space left" in (r.stderr or b""):
            later = "disk full"
    except (OSError, subprocess.SubprocessError) as e:
        later = str(e)
    with contextlib.suppress(OSError):
        os.unlink(tmp)
    if later:
        raise _Later(later)
    return None


# ---- the pass ----------------------------------------------------------------------------------
_DICTATION = re.compile(r"/attachments/voice/[^/]+/voice-\d{8}-\d{6}(?:-\d+)?\.\w+$")


def _since(path: str, mt: int) -> float:
    """When the file arrived, in seconds: its mtime, or its ctime when later. unzip / tar give back the dates of the
    archive, so an extracted file looks years old by its mtime alone (the ctime only says when it was written here)."""
    try:
        ct = os.stat(path, follow_symlinks=False).st_ctime_ns
    except OSError:
        ct = 0
    return max(mt, ct) / 1e9


def _kind(path: str, size: int, ctx: _Ctx, big: int) -> str:
    # a voice message, a dictation (api/voice keeps the audio only once transcribed) or a Telegram / messaging voice
    # note sent in a message (one whose transcription failed is never sent: kept like any file)
    if path in ctx.voice or _DICTATION.search(path) or ("/attachments/voice/" in path and path in ctx.sent):
        return "voice"
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXT or ext in ARCHIVE_EXT or size > big:
        return "big"
    if ext in IMAGE_EXT:
        return "picture"
    return "other"


def _unlink(paths: list[str]) -> set[str]:
    done = set()
    for p in paths:
        if owner_of(p) is None:
            continue
        with contextlib.suppress(OSError):
            os.unlink(p)
            done.add(p)
    return done


def run_pass(manual: bool = False) -> dict:
    """One pass (see the module docstring) -> what it did. `manual`: Free up space - the rules run whatever the
    setting, into the trash."""
    with _pass_lock:
        return _run(manual)


def _same_file(p: str, size: int, mt: int) -> bool:
    """Still the file the listing saw (not sent again, rewritten or replaced since)."""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size == size and st.st_mtime_ns == mt


def _run(manual: bool) -> dict:
    t0 = time.time()
    cfg = config.load_config()
    s = settings(cfg)
    on = s["attachments_cleanup"] or manual
    idx = _read("files.json")
    files = _scan(idx)
    refs, metas = _fresh_refs()
    with _state_lock:
        st = _state()
    ctx = _Ctx(refs, metas, st)
    out: dict[str, Any] = {"at": t0, "unsent": 0, "voice": 0, "pictures": 0, "big": 0, "archived": 0, "freed": 0}
    to_trash = manual or not st.get("first_done")
    kept = {p for p in st["kept"] if p in files}   # put back from the trash by hand: never aged again

    # sessions unarchived another way (a message sent to an archived session, an agent going on): files back
    for sid in [k for k in st["archived"] if k in metas and not metas[k].get("archived")]:
        restore_for(sid)

    # files never sent (always)
    sweep, drop = [], []
    for p, rec in list(st["uploads"].items()):
        if not isinstance(rec, list) or len(rec) != 2 or not isinstance(rec[0], (int, float)) or isinstance(rec[0], bool):
            drop.append(p)                          # (a damaged record: forgotten, the file stays an attachment)
            continue
        if p not in files:
            if not os.path.lexists(p):              # (one saved while the folders were listed: seen next pass)
                drop.append(p)
            continue
        if p in ctx.sent:
            drop.append(p)                          # sent: an attachment like the others from now on
        elif p not in ctx.named and t0 - float(rec[0]) >= UNSENT_H * 3600 and p not in ctx.held and \
                not ctx.busy(p, files[p][2]) and _same_file(p, *files[p][:2]):
            sweep.append(p)                         # (named by a queue only: waits, still an upload)
    swept = set(sweep)
    if sweep:
        _item, moved = _to_trash(sweep, "Attachments never sent")
        out["unsent"] = len(moved)
        out["freed"] += sum(files[p][0] for p in moved)
        drop += list(moved)

    slim = idx.get("slim") if isinstance(idx.get("slim"), dict) else {}
    slim = {p: v for p, v in slim.items() if p in files}
    archived_done: dict[str, float] = {}
    first_left = False
    if on:
        held = ctx.held - ctx.sent                  # a draft holding a file already sent: not a reason to keep it
        # archived sessions first: their attachments to the trash (restorable), before any age rule takes one
        taken: set[str] = set()
        for sid, m in metas.items():
            if not m.get("archived") or _busy(m):
                continue
            at = float(m.get("archived_at") or m.get("updated") or 0)
            if st["archived"].get(sid) == at:
                continue
            mine = {p for p in ctx.live.get(sid, set()) if p in files}
            later = False
            if mine:
                others = set(held)
                for k, e in refs.items():
                    if k == "s:" + sid:
                        continue
                    if k.startswith("s:"):
                        om = metas.get(k[2:])
                        if om is None or om.get("archived"):
                            continue                # an archived session, or one in the trash: not a live one
                    if k.startswith("t:"):
                        continue
                    others |= _named(e)
                for osid, om in metas.items():
                    if osid != sid and not om.get("archived"):
                        others |= _queue_refs(om)
                free = [p for p in mine if p not in others]
                go = [p for p in free if not ctx.busy(p, files[p][2])]
                later = len(go) < len(free)         # a turn of the topic runs: the rest at a later pass
                if go:
                    title = str(m.get("title") or "session")[:60]
                    _item, moved = _to_trash(go, f"Attachments - {title}", sid=sid, where=str(m.get("path") or ""))
                    taken |= moved
                    out["archived"] += len(moved)
                    out["freed"] += sum(files[p][0] for p in moved)
                    later = later or len(moved) < len(go)
            if not later:
                archived_done[sid] = at

        big = s["attachments_big_mb"] * MB
        voice_s, image_s, big_s = s["attachments_voice_hours"] * 3600, s["attachments_image_hours"] * 3600, \
            s["attachments_big_days"] * 86400
        gone, pictures = [], []
        for p, (size, mt, owner) in files.items():
            if p in taken or p in swept or p in kept or p in held or ctx.busy(p, owner):
                continue
            kind = _kind(p, size, ctx, big)
            age = t0 - mt / 1e9
            if kind == "voice":
                at = ctx.voice_ok.get(p) if p in ctx.voice else _since(p, mt)
                if at is not None and t0 - at >= voice_s:
                    gone.append((p, "voice"))
            elif kind == "big" and age >= big_s and t0 - _since(p, mt) >= big_s:
                gone.append((p, "big"))
            elif kind == "picture" and age >= image_s and size >= SLIM_MIN_BYTES and t0 - _since(p, mt) >= image_s:
                mark = slim.get(p)
                if not (isinstance(mark, list) and mark[:2] == [size, mt]):
                    pictures.append(p)
        gone = [(p, k) for p, k in gone if _same_file(p, *files[p][:2])]
        if gone:
            paths = [p for p, _k in gone]
            if to_trash:
                _item, done = _to_trash(paths, "Old attachments")
            else:
                done = _unlink(paths)
            for p, k in gone:
                if p in done:
                    out[k] += 1
                    out["freed"] += files[p][0]
        # pictures (the longest part, last): a lighter copy at the same path; the first pass keeps a copy of the
        # originals in the trash, the picture never missing meanwhile
        made: list[tuple[str, str]] = []
        for p in sorted(pictures, key=lambda x: files[x][1]):
            if time.time() - t0 > (SLIM_BUDGET_S // 3 if manual else SLIM_BUDGET_S):   # Free up space waits for it
                first_left = True
                break
            size, mt, _o = files[p]
            try:
                tmp = _slim(p)
            except _Later as e:
                log.info("attachments: %s left for later (%s)", p, e)
                first_left = True
                continue
            if tmp is None:
                slim[p] = [size, mt, "k"]           # looked at: not worth it (or cannot be read)
                continue
            made.append((p, tmp))
        if made:
            if to_trash:
                _item, saved = _to_trash([p for p, _t in made], "Original pictures", copy=True)
            else:
                saved = {p for p, _t in made}
            for p, tmp in made:
                size, mt, _o = files[p]
                try:
                    if p not in saved or not _same_file(p, size, mt) or owner_of(p) is None:
                        raise OSError("original not kept in the trash, or changed meanwhile")
                    os.replace(tmp, p)              # never through a link standing at p: rename replaces the name
                    os.utime(p, ns=(mt, mt), follow_symlinks=False)
                    nst = os.lstat(p)
                    slim[p] = [nst.st_size, nst.st_mtime_ns, "s"]
                    out["pictures"] += 1
                    out["freed"] += size - nst.st_size
                except OSError:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp)
    idx["slim"] = slim
    _write("files.json", idx)
    with _state_lock:
        st = _state()
        for p in drop:
            st["uploads"].pop(p, None)
        cut = time.time() - HELD_DAYS * 86400
        st["held"] = {p: at for p, at in st["held"].items() if isinstance(at, (int, float)) and at >= cut}
        st["archived"] = {k: v for k, v in {**st["archived"], **archived_done}.items()
                          if k in metas and metas[k].get("archived")}
        st["kept"] = {p: at for p, at in st["kept"].items() if p in files or os.path.lexists(p)}
        if s["attachments_cleanup"] and not first_left:
            st["first_done"] = True                 # (pictures left by the time budget: still to the trash next time)
        out["s"] = round(time.time() - t0, 2)
        st["last"] = out
        _write("state.json", st)
    if any(out[k] for k in ("unsent", "voice", "pictures", "big", "archived")):
        log.info("attachments: %s", out)
        _usage["at"] = 0.0
        bus.invalidate("files")
    return out


def switched_on() -> None:
    """Settings -> Attachments switched on: the first pass after it keeps what it removes in the trash again."""
    with _state_lock:
        st = _state()
        st.pop("first_done", None)
        _write("state.json", st)
    kick()


# ---- sessions going away ---------------------------------------------------------------------------
def session_trashed(sid: str, item: Path, meta: dict) -> int:
    """A session just moved to the trash (`item`: its trash folder): with the setting on, its attachments no live
    session names go to the trash too (restored with it). -> files moved."""
    if not settings()["attachments_cleanup"]:
        return 0
    with _refs_lock:
        r = _read("refs.json")
        refs = r.get("refs") if isinstance(r.get("refs"), dict) else {}
        refs.pop("s:" + sid, None)
        metas, _t = _refresh_refs(refs)
        e = refs.get("t:" + str(item / f"{sid}.log")) or {}
        refs["s:" + sid] = {**e, "gone": time.time()}           # kept under the session's id for restore_for
        _write("refs.json", {"refs": refs})
    with _state_lock:
        st = _state()
    ctx = _Ctx(refs, metas, st)
    others = set(ctx.held)
    for k, x in refs.items():
        if k.startswith("s:") and k != "s:" + sid and k[2:] in metas and not metas[k[2:]].get("archived"):
            others |= _named(x)
        elif k.startswith("f:"):
            others |= _named(x)
    for om in metas.values():
        if not om.get("archived"):
            others |= _queue_refs(om)
    go = [p for p in _named(e) if p not in others and (o := owner_of(p)) is not None and not ctx.busy(p, o)]
    title = str(meta.get("title") or "session")[:60]
    _id, moved = _to_trash(go, f"Attachments - {title}", sid=sid, where=str(meta.get("path") or ""))
    return len(moved)


# ---- sizes (Settings -> Attachments, Disk space) ------------------------------------------------------
_usage: dict[str, Any] = {"at": 0.0, "data": None}


def _listing() -> tuple[dict, dict[str, tuple[int, int, str]]]:
    """(files.json, the files): listed again when no pass runs, else as the last pass left it (never waits for a
    pass, which may be re-encoding pictures for minutes)."""
    if _pass_lock.acquire(blocking=False):
        try:
            idx = _read("files.json")
            files = _scan(idx)
            _write("files.json", idx)
            return idx, files
        finally:
            _pass_lock.release()
    idx = _read("files.json")
    files: dict[str, tuple[int, int, str]] = {}
    ws = str(config.workspace()).rstrip("/") + "/"
    for d, row in (idx.get("dirs") or {}).items():
        if not (isinstance(row, list) and len(row) == 3 and isinstance(row[1], dict)) or "/attachments" not in d:
            continue
        rel = d[len(ws):] if d.startswith(ws) else ""
        owner = rel.split("/attachments")[0] if not rel.startswith("attachments") else ""
        for name, v in row[1].items():
            with contextlib.suppress(TypeError, ValueError, IndexError):
                files[os.path.join(d, name)] = (int(v[0]), int(v[1]), owner)
    return idx, files


def usage(max_age: float = 60) -> dict:
    """{total, files, owners: [{path, bytes, files}]} (biggest first) from the listing."""
    if _usage["data"] is not None and time.time() - _usage["at"] < max_age:
        return _usage["data"]
    _idx, files = _listing()
    per: dict[str, list[int]] = {}
    for size, _mt, owner in files.values():
        row = per.setdefault(owner, [0, 0])
        row[0] += size
        row[1] += 1
    owners = sorted(({"path": o, "bytes": b, "files": n} for o, (b, n) in per.items()), key=lambda x: -x["bytes"])
    data = {"total": sum(r["bytes"] for r in owners), "files": sum(r["files"] for r in owners), "owners": owners}
    _usage.update(at=time.time(), data=data)
    return data


def due_bytes() -> int:
    """Roughly what the rules would free now (Free up space): the files they would delete, half of the pictures they
    would re-encode (archived sessions' attachments left out: they go to the trash, not away)."""
    s = settings()
    idx, files = _listing()
    refs = _read("refs.json").get("refs")
    with _state_lock:
        st = _state()
    ctx = _Ctx(refs if isinstance(refs, dict) else {}, {}, st)
    now, big = time.time(), s["attachments_big_mb"] * MB
    slim = idx.get("slim") if isinstance(idx.get("slim"), dict) else {}
    total = 0
    kept = st["kept"]
    for p, (size, mt, _owner) in files.items():
        if p in ctx.held or p in kept:                  # (put back from the trash by hand: never aged again)
            continue
        kind, age = _kind(p, size, ctx, big), now - mt / 1e9
        if kind == "voice":
            at = ctx.voice_ok.get(p) if p in ctx.voice else mt / 1e9
            if at is not None and now - at >= s["attachments_voice_hours"] * 3600:
                if p in ctx.voice or now - _since(p, mt) >= s["attachments_voice_hours"] * 3600:
                    total += size
        elif kind == "big" and age >= s["attachments_big_days"] * 86400:
            if now - _since(p, mt) >= s["attachments_big_days"] * 86400:    # (a stat only for a file old by its mtime)
                total += size
        elif kind == "picture" and age >= s["attachments_image_hours"] * 3600 and size >= SLIM_MIN_BYTES:
            mark = slim.get(p)
            if not (isinstance(mark, list) and mark[:2] == [size, mt]) and \
                    now - _since(p, mt) >= s["attachments_image_hours"] * 3600:
                total += size // 2
    return total


def public() -> dict:
    with _state_lock:
        st = _state()
    return {**settings(), "usage": usage(), "last": st.get("last"), "first_done": bool(st.get("first_done"))}


# ---- background ----------------------------------------------------------------------------------------
def kick() -> None:
    """Something changed (a turn ended, a session archived): a pass soon, while the setting is on."""
    _kick.set()


def _on_turn_end(session: dict, _result: dict | None) -> None:
    if settings()["attachments_cleanup"]:
        kick()


def start_background() -> None:
    global _started
    if _started or os.environ.get("MAXXING_ATTACHMENTS_LOOP") == "0":
        return
    _started = True
    from .sessions import service
    service.on_turn_end(_on_turn_end)

    def loop() -> None:
        wait = FIRST_PASS_S
        while True:
            if _kick.wait(wait):
                _kick.clear()
                time.sleep(KICK_S)                  # a few turn ends in a row: one pass
                _kick.clear()
            try:
                run_pass()
            except Exception:
                log.exception("attachments pass failed")
            wait = PASS_S
    threading.Thread(target=loop, name="attachments", daemon=True).start()
