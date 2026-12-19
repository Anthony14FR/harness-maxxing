"""Harness Link modules: optional packs a paired computer installs (the first one renders videos on a Mac).

A module is a card `<workspace>/link-modules/<id>.json` plus its files under `ARCHIVE_ROOT/<id>/<version>/<name>`.
The card lists every file with its SHA-256 and the install steps, which come from a closed set (`unpack`, `chmod`,
`symlink`, `write_file`): the device never runs anything the card does not name, and every path stays inside the
module folder (the only exception is a `symlink` link `~/harness-<name>`, directly in the home folder). The `verify`
command is a file of the module (`./name` or `dir/name`), run by the device without a shell: never a program of the
system (`/bin/sh`, a bare name looked up in the PATH) and never a file a `write_file` step writes (audit E1/F5,
2026-12-19; the Link agent checks the same rules on its side).
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from .. import config

log = logging.getLogger(__name__)

ARCHIVE_ROOT = Path("/root/stockage/link-modules")     # module files; tests point it elsewhere
OPS = ("unpack", "chmod", "symlink", "write_file")
# every pattern below ends with \Z, not $: `$` also matches before a final newline (re-review N2)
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


def valid_id(mid: str) -> bool:
    """A module id as cards and devices must write it (also used to filter what a device reports)."""
    return isinstance(mid, str) and bool(_ID.match(mid))


def valid_version(v: str) -> bool:
    """A module version as cards write it."""
    return isinstance(v, str) and bool(_VERSION.match(v))


def cards_dir() -> Path:
    """Folder of the module cards, inside the configured workspace."""
    return config.workspace() / "link-modules"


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
        if "/" in name:
            raise ModuleError(f"file.name: {name!r} must be a bare file name")
        sha = f.get("sha256")
        if not isinstance(sha, str) or not _SHA.match(sha.lower()):
            raise ModuleError(f"file {name}: sha256 is required (64 hex digits)")
        size = f.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ModuleError(f"file {name}: size must be a number of bytes")
        files.append({"name": name, "sha256": sha.lower(), "size": size})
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
        # shown to Claude as a file to run (audit M4): a plain name and a plain relative path, no shell character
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
    out = dict(doc)
    out.update(id=mid, version=version, files=files, steps=steps,
               verify=verify, commands=commands, platforms=list(doc.get("platforms") or []),
               caps=list(caps), skills=list(skills))
    return out


def load_all() -> list[dict]:
    """Every valid card of the workspace, sorted by id; an invalid card is logged and skipped."""
    out = []
    for p in sorted(cards_dir().glob("*.json")) if cards_dir().is_dir() else []:
        try:
            doc = validate(json.loads(p.read_text("utf-8")))
            if doc["id"] != p.stem:
                raise ModuleError(f"id {doc['id']!r} does not match the file name")
            out.append(doc)
        except Exception as e:      # noqa: BLE001 - one malformed card (e.g. "files": "x") never breaks the list
            log.warning("link module card %s ignored: %s", p.name, e)
    return out


def get(mid: str) -> dict:
    """One module card by id; ModuleError (404) when unknown."""
    if not isinstance(mid, str) or not _ID.match(mid):
        raise ModuleError("unknown module", 404)
    p = cards_dir() / f"{mid}.json"
    try:
        doc = validate(json.loads(p.read_text("utf-8")))
    except FileNotFoundError:
        raise ModuleError("unknown module", 404) from None
    except ModuleError:
        raise
    except Exception as e:      # noqa: BLE001 - detail (paths) to the log only, a generic message out (audit F6)
        log.warning("link module card %s unreadable: %s", p.name, e)
        raise ModuleError("unreadable module card") from None
    if doc["id"] != mid:
        raise ModuleError("module card id does not match its file name")
    return doc


def file_path(mid: str, name: str) -> tuple[Path, str]:
    """Path and SHA-256 of a file the card lists (never a name it does not list); ModuleError 404 otherwise."""
    doc = get(mid)
    for f in doc["files"]:
        if f["name"] == name:
            p = ARCHIVE_ROOT / mid / doc["version"] / name
            if not p.is_file():
                raise ModuleError("module file missing on the server", 404)
            return p, f["sha256"]
    raise ModuleError("unknown module file", 404)
