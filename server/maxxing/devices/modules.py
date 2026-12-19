"""Harness Link modules: optional packs a paired computer installs (the first one renders videos on a Mac).

A module is a card `<workspace>/link-modules/<id>.json` plus its files under `ARCHIVE_ROOT/<id>/<version>/<name>`.
The card lists every file with its SHA-256 and the install steps, which come from a closed set (`unpack`, `chmod`,
`symlink`, `write_file`): the device never runs anything the card does not name, and every path stays inside the
module folder (the only exception is a `symlink` link under `~/`).
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from .. import config

log = logging.getLogger(__name__)

ARCHIVE_ROOT = Path("/root/stockage/link-modules")     # module files; tests point it elsewhere
OPS = ("unpack", "chmod", "symlink", "write_file")
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_MODE = re.compile(r"^0?[0-7]{3,4}$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")


class ModuleError(Exception):
    """A module card is invalid, unknown or its file is missing."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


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
    """The place of a symlink: inside the module folder, or under `~/` (never elsewhere, never `..`)."""
    if isinstance(path, str) and path.startswith("~/"):
        _rel(path[2:], "symlink.link")
        return path
    return _rel(path, "symlink.link")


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
    verify = doc.get("verify") or []
    if not isinstance(verify, list) or not all(isinstance(a, str) for a in verify):
        raise ModuleError("verify must be a list of strings (a command and its arguments)")
    commands = doc.get("commands") or {}
    if not isinstance(commands, dict):
        raise ModuleError("commands must be an object")
    for v in commands.values():
        _rel(v, "commands")
    out = dict(doc)
    out.update(id=mid, version=version, files=files, steps=[_step(s, names) for s in doc.get("steps") or []],
               verify=verify, commands=commands, platforms=list(doc.get("platforms") or []),
               caps=list(doc.get("caps") or []))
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
        except (OSError, ValueError, ModuleError) as e:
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
    except (OSError, ValueError) as e:
        raise ModuleError(f"unreadable module card: {e}") from None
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
