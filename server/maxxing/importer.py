"""Import the memory of another agent (Hermes, Claude Code, OpenClaw, Codex, Cursor...) from a zip.

The user copies PROMPT (or `prompt(agent)`) into their old agent, which builds this tree and zips it:

    memory.md                                   who the user is, preferences, global facts
    projects/<project>/CLAUDE.md, memory.md     what the project is / its facts and decisions
    projects/<project>/topics/<topic>/CLAUDE.md, memory.md, any useful files
    skills/<name>/SKILL.md (+ files)            reusable procedures (also read in skills/<category>/<name>/)
    tasks.md, crons.md, SECRETS.md, anything else   kept aside in imports/<stamp>/ for Claude

Flow: `inspect(zip)` -> preview (what will be created / merged / skipped) -> `apply(zip)`.
Nothing is ever overwritten: an existing memory.md / CLAUDE.md gets an "## Imported" section
appended, another existing file is written as "<name> (imported).<ext>", an existing skill folder
as "<name>-imported". Files that contain a secret-shaped string are skipped (reported by kind,
never by value): keys go to Settings -> Keys. Claude Code settings are never imported either: under
`.claude/` only skills and Markdown notes are kept, not hooks, `.mcp.json`, sub-agents (`.claude/agents/`)
or commands (`.claude/commands/`). A report is written in imports/<stamp>/IMPORT_REPORT.md.
"""
from __future__ import annotations

import contextlib
import lzma
import re
import secrets as _secrets
import stat
import struct
import threading
import time
import unicodedata
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any

from . import bus, config, workspace_time

MAX_FILES = 20000
MAX_TOTAL = 500 * 1024 * 1024          # uncompressed
MAX_FILE = 100 * 1024 * 1024
SCAN_MAX = 5 * 1024 * 1024             # files scanned for secrets (larger: binary data, kept)
TEXT_EXT = frozenset({".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".env", ".cfg", ".ini", ".csv", ".log",
                      ".py", ".js", ".ts", ".sh", ".html", ".xml", ".jsonl"})   # text over SCAN_MAX is refused, not kept unchecked
SCAN_TOTAL = 50 * 1024 * 1024          # bytes scanned per zip; files past it are not imported
JUNK_PARTS = {"__MACOSX", ".git", "node_modules", ".venv", "venv", "__pycache__", ".DS_Store", "Thumbs.db"}
# Harness's own folder settings (a topic's permission mode, the project order): set in the app, never by an export.
FOLDER_SETTINGS = {".maxxing.json", ".order.json"}
MEMORY_NAMES = {"memory.md", "MEMORY.md", "USER.md", "user.md"}
UPLOAD_TTL = 24 * 3600

AGENTS = ("hermes", "claude-code", "openclaw", "codex", "cursor", "grok-bot", "openbot", "orca", "mercury", "other")
# the other names people know them by, once in lower case with dashes (`agent_id`)
ALIASES = {"hermes-agent": "hermes", "claude": "claude-code", "open-claw": "openclaw", "codex-cli": "codex",
           "openai-codex": "codex", "cursor-agent": "cursor", "grok-build": "cursor", "grok": "grok-bot",
           "open-bot": "openbot", "orca-ide": "orca", "mercury-agent": "mercury"}
HINTS = {
    "hermes": "You are Hermes Agent: everything is in ~/.hermes/ (or ~/.hermes/profiles/<name>/ when I use a "
              "profile). Read SOUL.md, memories/MEMORY.md and memories/USER.md, the skills written for me in "
              "skills/, my scheduled jobs (`hermes cron list`, cron/jobs.json) and what our past sessions "
              "(state.db, sessions/) say about my projects. Never copy .env or auth.json.",
    "claude-code": "You are Claude Code: read every CLAUDE.md and memory file you use (~/.claude/CLAUDE.md, "
                   "the project folders, ~/.claude/projects/*/memory/), your skills (~/.claude/skills/, "
                   ".claude/skills/) and anything the user keeps notes in.",
    "openclaw": "You are OpenClaw: read your workspace (by default ~/.openclaw/workspace/: AGENTS.md, SOUL.md, "
                "USER.md, IDENTITY.md, TOOLS.md, HEARTBEAT.md, MEMORY.md, memory/*.md, skills/), the skills I "
                "added in ~/.openclaw/skills/ and my scheduled jobs (they are not in the workspace: list them "
                "with your cron tool or `openclaw cron list`). Never copy openclaw.json or credentials/.",
    "codex": "You are Codex: read ~/.codex/AGENTS.md and the AGENTS.md of my project folders, your memories "
             "(~/.codex/memories*/ when it exists), my skills (~/.codex/skills/ and ~/.agents/skills/, not the hidden .system "
             "folder), my automations (~/.codex/automations/*/automation.toml, active or paused) and what our past "
             "sessions say about my projects. Never copy auth.json or config.toml.",
    "cursor": "You are Cursor, now called Grok Build: read the AGENTS.md, rules and skills of ~/.cursor/ and ~/.grok/, my "
              "skills in ~/.agents/skills/, and in each project folder AGENTS.md, .cursorrules, and the rules/ and "
              "skills/ of .cursor/, .grok/ and .agents/. Add the User Rules you were given in this conversation: "
              "they are kept in the settings, not in a file. Drop the header of the .mdc files. Never copy mcp.json, "
              "cli-config.json or auth.json.",
    "grok-bot": "You are a Grok Bot: nothing of this is in files, so write down what you see of yourself - your "
                "role and instructions, what you remember about me, your skills and your routines (instruction, "
                "schedule, time zone, active or paused; for a routine started by an event, say which one). Do the "
                "same for my other Bots and groups if you can see them; otherwise tell me to send this message to "
                "each of them. Build the zip on your own computer and attach it to this conversation.",
    "openbot": "You are an OpenBot agent: read AGENTS.md or CLAUDE.md and the skills (.agents/skills/, .claude/skills/ or "
               "the skills/ of another hidden folder; one with a .openbot-managed.json came with the app) in your folder "
               "and in the folder of each other agent (~/OpenBot/Agents/<id>/). The descriptions, memories "
               "and routines are in openbot.db (~/Library/Application Support/OpenBot, ~/.config/OpenBot or "
               "%APPDATA%\\OpenBot): copy it to a temporary file, read only the copy, then delete it. Never copy "
               "the env or headers of an MCP server.",
    "orca": "You are a bot of Orca: read your home folder - SOUL.md, MEMORY.md, memory/ and the abilities in "
            "skills/ (.claude/skills/ and .agents/skills/ for an older bot) - your automations (`orca "
            "automations list --json`) and MCP servers (`orca mcp list`). You only know yourself: tell me to send "
            "this message to each of my other bots.",
    "mercury": "You are Mercury Agent: read ~/.mercury/soul/*.md, my skills in ~/.mercury/skills/, "
               "~/.mercury/schedules.yaml, the persona.md of each bot in ~/.mercury/bots/, everything your Second "
               "Brain holds about me and my projects (use your memory tools) and what our past conversations say "
               "(~/.mercury/sessions/, ~/.mercury/memory/). Never copy .env, mercury.yaml or permissions.yaml.",
    "other": "Read every place where you keep memory, notes, instructions, skills and scheduled jobs.",
}

PROMPT = """I am moving to Harness Maxxing, a control room for Claude Code. Please export everything you know \
and keep about me and my work into ONE zip file that it can import. {hint}

Build a folder `harness-maxxing-export/` with exactly this layout (Markdown, UTF-8):

harness-maxxing-export/
  memory.md                          # who I am, how I like to work, global facts and preferences
  projects/<project>/CLAUDE.md       # 2-5 lines: what this project is, its rules
  projects/<project>/memory.md       # durable facts, decisions, status, people, links
  projects/<project>/topics/<topic>/CLAUDE.md   # what this topic is for and how to work on it
  projects/<project>/topics/<topic>/memory.md   # facts, decisions, current state, next steps
  projects/<project>/topics/<topic>/...         # useful files (docs, plans, scripts, notes)
  skills/<skill-name>/SKILL.md       # each reusable procedure (front matter: name, description)
  tasks.md                           # my open to-dos, one per line, with project and due date if known
  crons.md                           # every recurring job: schedule (cron syntax + time zone), what it does,
                                     # active or paused, any change I asked for that is not done yet
  SECRETS.md                         # the NAMES of the API keys / tokens / passwords I use and what for,
                                     # and the services (MCP servers) connected to you

Rules:
- A project = one area of my life or work (a business, a client, a side project). A topic = one ongoing
  subject inside it (blog, seo, orders, design...). Folder names: lowercase, digits and dashes only.
- Put each fact in the most specific place (topic > project > root). Concise, factual, dated when useful
  ("2026-05-02: switched to Stripe"). Keep what is still true; drop chit-chat and obsolete details.
- Only what you really know: never invent a rule, a role or a fact to fill a file, and keep my exact words for
  a deadline ("before 2027-01-15"). When several of you worked for me, say in the project which one did what.
- Do not link to tasks.md, crons.md or SECRETS.md from the other files: the import stores them elsewhere.
- Write in the language I use with you. Only the file and folder names above stay as they are.
- Skills: only the procedures written for me or for my work, one folder per skill directly under `skills/` -
  not the stock skills that came with you.
- NEVER write a secret value (API key, token, password, cookie, private key) anywhere - only their names
  in SECRETS.md. Files containing secrets will be refused by the import.
- Config files (.env, mcp.json, config.toml...) hold values: never copy them. List only the names of their
  keys (the ones filled in) and MCP servers, with a command that does not print the values.
- Leave out huge data, caches, media and generated files (keep the zip under 50 MB).
- Then zip it: `cd <parent> && zip -r harness-maxxing-export.zip harness-maxxing-export` (no `zip` command:
  `python3 -m zipfile -c harness-maxxing-export.zip harness-maxxing-export`) and give me the file, or its
  full path. Finish with a short summary: how many projects, topics and skills.
"""


class ImportFailed(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def agent_id(name: str) -> str:
    """The agent of AGENTS someone means: "Hermes Agent" and "hermes" are the same; "other" when unknown."""
    n = re.sub(r"[\s_-]+", "-", name.strip().lower())
    n = ALIASES.get(n, n)
    return n if n in AGENTS else "other"


def prompt(agent: str = "other") -> str:
    return PROMPT.format(hint=HINTS[agent_id(agent)])


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:48].strip("-")
    return s or "imported"


# ---- uploads -------------------------------------------------------------------------------
def uploads_dir() -> Path:
    return config.state_dir("import")


def new_upload() -> tuple[str, Path]:
    for p in uploads_dir().glob("*.zip"):                # forget stale uploads
        with contextlib.suppress(OSError):               # applied or discarded meanwhile
            if time.time() - p.stat().st_mtime > UPLOAD_TTL:
                p.unlink(missing_ok=True)
    uid = _secrets.token_hex(8)
    return uid, uploads_dir() / f"{uid}.zip"


def upload_path(uid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", uid or ""):
        raise ImportFailed(400, "bad_id", "Invalid import id")
    p = uploads_dir() / f"{uid}.zip"
    try:
        fresh = time.time() - p.stat().st_mtime <= UPLOAD_TTL    # a zip past its 24 h is gone, swept or not
    except OSError:
        fresh = False
    if not fresh:
        raise ImportFailed(404, "not_found", "This upload expired - send the zip again")
    return p


def discard(uid: str) -> None:
    upload_path(uid).unlink(missing_ok=True)


# ---- reading the zip -----------------------------------------------------------------------
EMPTY = ("Nothing to import: the zip has no projects/, skills/ or memory.md (Claude Code settings, sub-agents "
         "and commands are never imported)")


def _claude_config(p: PurePosixPath) -> bool:
    """Claude Code configuration in the export (`.claude/settings.json` with hooks, hook scripts,
    `.mcp.json`): it would run commands in every session of that folder. Under `.claude/` only skills
    and Markdown notes are kept - not `agents/` and `commands/`, whose `.md` files are Claude Code
    sub-agents and slash commands (their own prompt and allowed tools), not notes."""
    parts = tuple(x.lower() for x in p.parts)          # a case-insensitive disk (macOS) opens .CLAUDE as .claude
    if ".mcp.json" in parts:
        return True
    return any(part == ".claude" and parts[k + 1:k + 2] != ("skills",)
               and (p.suffix.lower() != ".md" or parts[k + 1:k + 2] in (("agents",), ("commands",)))
               for k, part in enumerate(parts))


def _entries(zf: zipfile.ZipFile) -> tuple[list[tuple[zipfile.ZipInfo, PurePosixPath]], list[dict]]:
    """Safe file entries (path inside the export) + skipped ones {file, reason}."""
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > MAX_FILES:
        raise ImportFailed(413, "too_many_files", f"More than {MAX_FILES} files in the zip")
    if sum(i.file_size for i in infos) > MAX_TOTAL:
        raise ImportFailed(413, "too_big", f"More than {MAX_TOTAL // 1024 // 1024} MB once unzipped")
    if len({i.filename for i in infos}) != len(infos):
        # the scan and the write both go by name: a second entry of the same name would be written unscanned
        raise ImportFailed(400, "bad_zip", "This zip has two files with the same name")
    skipped: list[dict] = []
    ok: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
    for i in infos:
        p = PurePosixPath(i.filename.replace("\\", "/"))
        if p.is_absolute() or ".." in p.parts or not p.parts:
            skipped.append({"file": i.filename, "reason": "unsafe path"})
            continue
        if stat.S_ISLNK(i.external_attr >> 16):
            skipped.append({"file": i.filename, "reason": "symbolic link"})
            continue
        if any(part in JUNK_PARTS for part in p.parts):
            continue
        if _claude_config(p):
            skipped.append({"file": i.filename, "reason": "Claude Code settings (not imported)"})
            continue
        if any(part.lower() in FOLDER_SETTINGS for part in p.parts):
            skipped.append({"file": i.filename, "reason": "Harness folder settings (not imported)"})
            continue
        if i.file_size > MAX_FILE:
            skipped.append({"file": i.filename, "reason": "larger than 100 MB"})
            continue
        ok.append((i, p))
    # the export folder at the top ("harness-maxxing-export/...") is stripped, and the folders above it when
    # the zip was made from higher up ("out/harness-maxxing-export/...")
    # (how many in one pass, then each path cut once: a zip nested 1000 deep cost files x depth^2 before)
    k = 0
    while ok:
        first = ok[0][1].parts
        if len(first) <= k + 1 or first[k] in ("projects", "skills"):
            break
        if any(len(p.parts) <= k + 1 or p.parts[k] != first[k] for _, p in ok):
            break
        k += 1
    if k:
        ok = [(i, PurePosixPath(*p.parts[k:])) for i, p in ok]
    from . import backup
    for s in skipped:
        # a skipped file is listed in the report and the API answer: its name must not carry a secret
        if any(rx.search(s["file"].encode("utf-8", "replace")) for _, rx in backup.LEAKS):
            s["file"] = "(name hidden: it holds a secret)"
    return ok, skipped


def _plan(zf: zipfile.ZipFile, scans: dict[str, list[str] | None]) -> dict[str, Any]:
    """What the import would do, without writing anything. `scans` (zip name -> secret kinds,
    None = over SCAN_TOTAL) is filled in and reused, so applying does not scan the zip again."""
    from . import backup, workspace
    entries, skipped = _entries(zf)
    scanned = 0
    root = workspace.root()
    at = time.time()                    # one instant for the folder, the merged sections and the report
    stamp = workspace_time.stamp(at) + "-" + _secrets.token_hex(2)    # two imports in one second never share a folder
    projects: dict[str, dict] = {}
    skills: dict[str, dict] = {}
    items: list[dict] = []
    secrets_found: list[dict] = []
    renamed: list[dict] = []
    memo: dict[tuple, str] = {}                  # (names in use, slug, source) -> name already given
    next_n: dict[tuple, int] = {}                # (names in use, slug) -> first "-N" not tried yet

    def unique(raw: str, taken: dict[str, dict], on_disk: Path, source: str = "") -> str:
        """Each source folder gets its own name: "Блог" and "Продажи" (or "My Blog" and "my-blog") both slug
        to one name, and the second CLAUDE.md would overwrite the first. Only the plain name merges into a folder
        already in `on_disk`: a "-2" picked here never lands in an unrelated existing one. `source` tells two
        folders of the same name apart (skills in two categories)."""
        base = name = slug(raw)
        key = (id(taken), base, source or raw)
        if key in memo and memo[key] in taken:
            return memo[key]
        n = next_n.get((id(taken), base), 2) if name in taken or (on_disk / name).exists() else 2
        while ((name in taken and taken[name]["source"] != (source or raw))
               or (name != base and name not in taken and (on_disk / name).exists())):
            name = f"{base[:44].rstrip('-')}-{n}"
            n += 1
        if name != base:
            next_n[(id(taken), base)] = n
        memo[key] = name
        return name

    def proj(raw: str) -> dict:
        name = unique(raw, projects, root / "projects")
        if name not in projects:
            projects[name] = {"name": name, "source": raw, "exists": (root / "projects" / name).is_dir(), "topics": {}}
            if name != raw:
                renamed.append({"from": raw, "to": name})
        return projects[name]

    # a skill is the folder that holds SKILL.md: Hermes sorts its skills in categories (skills/<category>/<name>/)
    skill_roots = {p.parts[1:-1] for _, p in entries
                   if p.parts[0] == "skills" and len(p.parts) >= 3 and p.name == "SKILL.md"}

    def skill_root(parts: tuple[str, ...]) -> tuple[str, ...] | None:
        """The skill folder of this file (path under skills/), None when it is in a category but in no skill."""
        inside = parts[1:-1]
        for n in range(1, len(inside) + 1):
            if inside[:n] in skill_roots:
                return inside[:n]
        return None if any(r[0] == parts[1] for r in skill_roots) else inside[:1]

    for info, p in entries:
        parts = p.parts
        name_b = info.filename.encode("utf-8", "replace")
        if name_kinds := sorted({kind for kind, rx in backup.LEAKS if rx.search(name_b)}):
            # a secret in the NAME of a file would be written to the disk, the report and the API answer
            secrets_found.append({"file": "(name hidden: it holds a secret)", "kinds": name_kinds})
            continue
        low = [x.lower() for x in parts[:5]]
        if low[0] == "projects" and len(parts) >= 6 and low[2] == "topics" and low[4] == "agents":
            # an agent runs by itself (triggers, permissions): never planted by an import, created in Harness
            skipped.append({"file": info.filename, "reason": "agent folder (not imported: create agents in Harness)"})
            continue
        if low[0] == "projects" and len(parts) >= 4 and low[2] == "groups":
            # a group makes agents of the project talk together: never planted in a project by an import
            skipped.append({"file": info.filename, "reason": "agent group (not imported: create groups in Harness)"})
            continue
        if parts[0] == "projects" and len(parts) >= 3:
            pr = proj(parts[1])
            if parts[2] == "topics" and len(parts) >= 5:
                tname = unique(parts[3], pr["topics"], root / "projects" / pr["name"] / "topics")
                if tname not in pr["topics"]:
                    pr["topics"][tname] = {"name": tname, "source": parts[3], "files": 0,
                                           "exists": (root / "projects" / pr["name"] / "topics" / tname).is_dir()}
                    if tname != parts[3]:
                        renamed.append({"from": f"{parts[1]}/{parts[3]}", "to": f"{pr['name']}/{tname}"})
                pr["topics"][tname]["files"] += 1
                dest = PurePosixPath("projects", pr["name"], "topics", tname, *parts[4:])
                data_kind = "topic"
            else:
                dest = PurePosixPath("projects", pr["name"], *parts[2:])
                data_kind = "project"
        elif parts[0] == "skills" and len(parts) >= 3 and (sroot := skill_root(parts)):
            sname = unique(sroot[-1], skills, root / ".claude" / "skills", "/".join(sroot))
            skills.setdefault(sname, {"source": "/".join(sroot)})
            dest = PurePosixPath(".claude", "skills", sname, *parts[1 + len(sroot):])
            data_kind = "skill"
        elif parts[-1] in MEMORY_NAMES and (len(parts) == 1 or parts[:-1] == ("memories",)):
            # at the root, or in memories/ (where Hermes keeps MEMORY.md and USER.md)
            dest = PurePosixPath("memory.md")
            data_kind = "root_memory"
        else:
            dest = PurePosixPath("imports", stamp, *parts)       # tasks.md, crons.md, SECRETS.md, the rest
            data_kind = "aside"
        if info.file_size > SCAN_MAX and (p.suffix.lower() in TEXT_EXT or _looks_like_text(zf, info)):
            skipped.append({"file": info.filename,
                            "reason": f"text file over {SCAN_MAX // 1024 // 1024} MB (cannot be checked for secrets)"})
            continue
        if info.file_size <= SCAN_MAX:
            if info.filename not in scans:
                if scanned + info.file_size > SCAN_TOTAL:
                    scans[info.filename] = None
                else:
                    scanned += info.file_size
                    scans[info.filename] = backup.scan_bytes(zf.read(info))
            kinds = scans[info.filename]
            if kinds is None:                                  # unchecked: it could hold a secret
                skipped.append({"file": info.filename,
                                "reason": f"not checked for secrets (over {SCAN_TOTAL // 1024 // 1024} MB to check)"})
                continue
            if kinds:                                          # never imported (SECRETS.md must hold names only)
                secrets_found.append({"file": str(p), "kinds": kinds})
                continue
        items.append({"src": info.filename, "dest": str(dest), "kind": data_kind, "size": info.file_size})
    skills = sorted({PurePosixPath(i["dest"]).parts[2] for i in items if i["kind"] == "skill"})
    aside = sorted(str(PurePosixPath(i["dest"]).relative_to(PurePosixPath("imports", stamp)))
                   for i in items if i["kind"] == "aside")
    return {
        "stamp": stamp, "at": at,
        "projects": [{"name": pr["name"], "exists": pr["exists"],
                      "topics": sorted(pr["topics"].values(), key=lambda t: t["name"])}
                     for pr in sorted(projects.values(), key=lambda x: x["name"])],
        "skills": skills, "aside": aside, "root_memory": any(i["kind"] == "root_memory" for i in items),
        "files": len(items), "size": sum(i["size"] for i in items),
        "skipped": skipped, "secrets": secrets_found, "renamed": renamed, "_items": items,
    }


_PRECHECK = 4          # x MAX_FILES entries declared (folders count there, `_entries` counts files only)


def _declared_entries(path: Path) -> int:
    """How many entries the end of the zip says it has (the zip64 record when the plain one is full), 0 when it
    cannot be told. The count is capped by what the central directory could hold (46 bytes an entry): a lying
    count never makes this refuse a small directory, and never saves a big one: `_entries` counts again."""
    try:
        with path.open("rb") as f:
            size = f.seek(0, 2)
            n = min(size, 22 + 0xFFFF)
            f.seek(size - n)
            tail = f.read(n)
            at = tail.rfind(b"PK\x05\x06")
            if at < 0 or len(tail) - at < 22:
                return 0
            count, cd_size = struct.unpack_from("<HI", tail, at + 10)
            if count == 0xFFFF or cd_size == 0xFFFFFFFF:
                loc = size - n + at - 20                               # the zip64 locator sits before the end record
                if loc < 0:
                    return 0
                f.seek(loc)
                head = f.read(20)
                if len(head) < 20 or head[:4] != b"PK\x06\x07":
                    return 0
                f.seek(struct.unpack_from("<Q", head, 8)[0])
                rec = f.read(56)
                if len(rec) < 56 or rec[:4] != b"PK\x06\x06":
                    return 0
                count, cd_size = struct.unpack_from("<QQ", rec, 32)
            return min(count, cd_size // 46)
    except (OSError, struct.error, OverflowError):
        return 0


def _open(path: Path) -> zipfile.ZipFile:
    if _declared_entries(path) > MAX_FILES * _PRECHECK:           # before ZipFile reads every entry into memory
        raise ImportFailed(413, "too_many_files", f"More than {MAX_FILES} files in the zip")
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):   # ValueError: an entry name that is not
        # valid UTF-8; NotImplementedError: a zip version or a compression this Python cannot read
        raise ImportFailed(400, "bad_zip", "This file is not a valid zip archive") from None


_SCANS: dict[tuple, dict[str, list[str] | None]] = {}
_SCANS_LOCK = threading.Lock()


def _scans(path: Path) -> dict[str, list[str] | None]:
    """Secret scan results of this upload, kept while the file is unchanged (inspect, then apply)."""
    try:
        st = path.stat()
    except OSError:
        return {}
    key = (str(path), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    with _SCANS_LOCK:
        if key not in _SCANS:
            while len(_SCANS) >= 8:
                del _SCANS[next(iter(_SCANS))]
            _SCANS[key] = {}
        return _SCANS[key]


# zf.read() of an encrypted (RuntimeError, NotImplementedError) or damaged (BadZipFile: bad CRC, zlib.error,
# EOFError) entry
_UNREADABLE = (zipfile.BadZipFile, RuntimeError, zlib.error, EOFError, OSError, lzma.LZMAError, NotImplementedError,
               ValueError)                              # ValueError: a local name flagged UTF-8 that is not


def _unreadable() -> ImportFailed:
    return ImportFailed(400, "bad_zip", "A file of the zip cannot be read (encrypted or damaged)")


def _checked_plan(zf: zipfile.ZipFile, path: Path) -> dict[str, Any]:
    try:
        plan = _plan(zf, _scans(path))
    except _UNREADABLE:
        raise _unreadable() from None
    if not plan["files"]:
        raise ImportFailed(400, "empty", EMPTY)
    return plan


def inspect(path: Path) -> dict[str, Any]:
    with _open(path) as zf:
        plan = _checked_plan(zf, path)
    plan.pop("_items")
    return plan


# ---- applying ------------------------------------------------------------------------------
def _section(title: str, body: str, at: float | None = None) -> str:
    """A merged block, dated with the workspace's day of the import."""
    return f"\n\n## {title} ({workspace_time.day_key(at)})\n\n{body.strip()}\n"


def _is_template(p: Path) -> bool:
    """A memory.md nobody wrote in yet (only the generated "# ... - memory" heading)."""
    try:
        lines = [ln for ln in p.read_text(errors="replace").splitlines() if ln.strip()]
    except OSError:
        return True
    return p.name == "memory.md" and all(ln.startswith("#") for ln in lines)


def _free(p: Path) -> Path:
    if not p.exists():
        return p
    n = 1
    while True:
        tag = f" (imported{'' if n == 1 else ' ' + str(n)}){p.suffix}"
        room = max(255 - len(tag.encode()), 1)               # a file name is at most 255 bytes
        stem = p.stem.encode()[:room].decode(errors="ignore")
        cand = p.with_name(f"{stem}{tag}")
        if not cand.exists():
            return cand
        n += 1


def _check_dest(dest: Path, root: Path) -> None:
    """The real place the file would be written stays in the workspace (or its skills folder, which may be a
    link to a shared one): a link already in the workspace must not carry an import elsewhere."""
    if dest.is_symlink():                                # followed by the write, dangling or not
        raise PermissionError(f"{dest} is a link")
    real = dest.resolve()
    if not any(real.is_relative_to(b) for b in (root.resolve(), (root / ".claude" / "skills").resolve())):
        raise PermissionError(f"{dest} leads outside the workspace")
    if real.is_relative_to(root.resolve()):              # a linked folder must not lead to what is never imported
        rel = PurePosixPath(real.relative_to(root.resolve()).as_posix())
        if _claude_config(rel) or any(part.lower() in FOLDER_SETTINGS for part in rel.parts):
            raise PermissionError(f"{dest} leads to settings that are never imported")


_APPLY_LOCK = threading.Lock()


def _looks_like_text(zf, info) -> bool:
    """A big file without a known extension (a log, `.conf`, `.markdown`) is text when its first MB has no NUL byte."""
    try:
        with zf.open(info) as f:
            return b"\0" not in f.read(1024 * 1024)
    except (RuntimeError, NotImplementedError):                 # encrypted or unsupported; a damaged entry still raises BadZipFile
        return True                                            # unreadable: never kept unchecked


# Claude Code reads `@path` up to the first space that is not escaped (`@a\ b/../x` is one path): same grammar here
# JavaScript's `\s` (what Claude Code splits on) counts U+FEFF and more than Python's does: spell it out
_JS_SPACE = "\\s\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_IMPORT_REF_RE = re.compile(
    r"(?<![^" + _JS_SPACE + r"])@(?!memory\.md(?![^" + _JS_SPACE + r"\\]|\\ ))"
    r"(?=(?:[^" + _JS_SPACE + r"\\]|\\ )*[~/.])(?:[^" + _JS_SPACE + r"\\]|\\ )+")


def _defang_imports(text: str) -> str:
    """Claude Code loads `@path` in a CLAUDE.md / memory.md into the context: an imported file must not pull in
    another file of this server (a key, a credential). A backslash before the `@` (Claude Code only reads an `@`
    at the start of a line or after a space): the reference stays readable. Not backticks: inside a code span they
    pair with the span's own and put the reference back outside it."""
    return _IMPORT_REF_RE.sub(lambda m: "\\" + m.group(0), text)


_HOOKS_KEY_RE = re.compile(r"""\s*["']?hooks["']?\s*:""", re.I)
_PLAIN_KEY_RE = re.compile(r"""(?:[A-Za-z_][\w.-]*|"[\w .-]*"|'[\w .-]*')\s*:(?:\s|$)""")


def _strip_skill_hooks(text: str) -> str:
    """Remove the `hooks:` field of the front matter of a SKILL.md: a hook runs a command by itself. A top-level
    line that is not a plain `key:` goes too (a flow mapping `{hooks: ...}`, an escaped key `"hoo\\x6bs"`, a complex
    key `? hooks`, an anchor, a merge): they are the other ways YAML has to spell that key."""
    lines = text.removeprefix("\ufeff").split("\n")
    if not lines or lines[0].strip() != "---":
        return text
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return text
    indent = lambda ln: len(ln) - len(ln.lstrip(" \t"))      # noqa: E731
    top = next((indent(ln) for ln in lines[1:end] if ln.strip() and not ln.lstrip().startswith("#")), 0)
    out, skipping = [lines[0]], False
    for ln in lines[1:end]:
        body = ln.lstrip(" \t")
        nested = not body or body[0] in "#-" or indent(ln) > top
        if _HOOKS_KEY_RE.match(ln) or not (nested or _PLAIN_KEY_RE.match(body)):
            skipping = True
            continue
        if skipping and nested:
            continue
        skipping = False
        out.append(ln)
    return "\n".join(out + lines[end:])


def apply(path: Path) -> dict[str, Any]:
    """One import applied at a time (a double click on Apply raced on the projects and topics it creates)."""
    from . import workspace
    if not _APPLY_LOCK.acquire(blocking=False):
        raise ImportFailed(409, "busy", "An import is already being applied")
    try:
        if not path.is_file():
            raise ImportFailed(404, "not_found", "This upload expired - send the zip again")
        return _apply(path)
    except workspace.WorkspaceError as e:
        raise ImportFailed(409, "conflict", str(e)) from None
    finally:
        _APPLY_LOCK.release()


def _apply(path: Path) -> dict[str, Any]:
    from . import workspace
    workspace.ensure_root()
    root = workspace.root()
    created_projects: list[str] = []
    created_topics: list[str] = []
    written: list[str] = []
    merged: list[str] = []
    renamed_files: list[dict] = []
    skill_dirs: dict[str, str] = {}
    with _open(path) as zf:
        plan = _checked_plan(zf, path)
        try:
            for item in plan["_items"]:                      # big files are not read by the plan: check them before any write
                if item["size"] > SCAN_MAX:
                    with zf.open(item["src"]) as src:
                        while src.read(1024 * 1024):
                            pass
        except _UNREADABLE:
            raise _unreadable() from None
        making: tuple[list[str], str, Path] | None = None    # the level being made: half made when its call fails
        try:
            for pr in plan["projects"]:
                d = root / "projects" / pr["name"]
                if not d.is_dir():
                    making = (created_projects, pr["name"], d)
                    workspace.create_project(pr["name"])
                    created_projects.append(pr["name"])
                    making = None
                for t in pr["topics"]:
                    d = root / "projects" / pr["name"] / "topics" / t["name"]
                    if not d.is_dir():
                        making = (created_topics, f"{pr['name']}/{t['name']}", d)
                        workspace.create_topic(pr["name"], t["name"])
                        created_topics.append(f"{pr['name']}/{t['name']}")
                        making = None
        except Exception as e:                               # a topic that cannot be made: no half-created project is left behind
            if making and not isinstance(e, workspace.WorkspaceError) and making[2].is_dir():
                making[0].append(making[1])                  # a full disk after its folder: without CLAUDE.md for good
            _undo_levels(created_projects, created_topics)
            if isinstance(e, OSError):
                raise ImportFailed(507, "write_failed", f"the import could not be written ({e.strerror or e}): "
                                   "nothing was changed, free some space and apply it again") from None
            raise
        new_levels = {f"projects/{p}" for p in created_projects} | {
            f"projects/{t.split('/')[0]}/topics/{t.split('/')[1]}" for t in created_topics}
        # the files this import made and the text of those it changed: a failed write (a full disk) puts all
        # back, so Apply again does not merge the same memory twice
        made: list[Path] = []
        before: dict[Path, bytes] = {}
        report_dir = root / "imports" / plan["stamp"]
        report = report_dir / "IMPORT_REPORT.md"
        try:
            _write_items(plan, zf, root, new_levels, skill_dirs, written, merged, renamed_files, made, before)
            _mkdirs(report_dir, made)                        # the report too: a full disk here also puts all back
            made.append(report)
            report.write_text(_report(plan, created_projects, created_topics, written, merged, renamed_files,
                                      skill_dirs))
            path.unlink(missing_ok=True)
        except BaseException as e:
            for f in reversed(made):                         # the files, then the folders this import made (only
                with contextlib.suppress(OSError):           # those: an empty folder the user had stays); a skill
                    f.rmdir() if f.is_dir() and not f.is_symlink() else f.unlink()  # folder left would make "-imported"
            for f, old in before.items():
                with contextlib.suppress(OSError):
                    f.write_bytes(old)
            _undo_levels(created_projects, created_topics)
            if isinstance(e, OSError):
                raise ImportFailed(507, "write_failed", f"the import could not be written ({e.strerror or e}): "
                                   "nothing was changed, free some space and apply it again") from None
            raise
    bus.invalidate("workspace", "files")
    return {"ok": True, "projects": created_projects, "topics": created_topics, "files": len(written),
            "merged": merged, "renamed": renamed_files, "skills": sorted(skill_dirs.values()),
            "aside": plan["aside"], "secrets": plan["secrets"], "skipped": plan["skipped"],
            "folder": str(report_dir.relative_to(root)), "report": str(report.relative_to(root))}


def _mkdirs(d: Path, made: list[Path]) -> None:
    """Make the folder d and record in made each folder that did not exist, the outermost first."""
    missing = []
    while not d.exists() and not d.is_symlink() and d.parent != d:
        missing.append(d)
        d = d.parent
    if not d.is_dir():                                   # a file in the way of a folder
        raise NotADirectoryError(str(d))
    for m in reversed(missing):
        m.mkdir()
        made.append(m)


def _undo_levels(projects: list[str], topics: list[str]) -> None:
    from . import workspace
    for t in reversed(topics):
        with contextlib.suppress(Exception):
            workspace.delete_topic(*t.split("/"))
    for name in reversed(projects):
        with contextlib.suppress(Exception):
            workspace.delete_project(name)


def _write_items(plan: dict, zf, root: Path, new_levels: set[str], skill_dirs: dict[str, str], written: list[str],
                 merged: list[str], renamed_files: list[dict], made: list[Path], before: dict[Path, bytes]) -> None:
    """Write the plan's files; `made` / `before` say what to undo when one write fails."""
    for item in plan["_items"]:
        try:
            data = zf.read(item["src"])
        except _UNREADABLE:
            raise _unreadable() from None
        dest = root / item["dest"]
        if item["kind"] == "skill":                      # a whole skill folder: never mixed with an existing one
            name = PurePosixPath(item["dest"]).parts[2]
            if name not in skill_dirs:
                target = root / ".claude" / "skills" / name
                n = 1
                while target.exists():
                    target = target.with_name(f"{name}-imported" + ("" if n == 1 else f"-{n}"))
                    n += 1
                skill_dirs[name] = target.name
            dest = root / ".claude" / "skills" / skill_dirs[name] / PurePosixPath(*PurePosixPath(item["dest"]).parts[3:])
        try:
            _check_dest(dest, root)
            _mkdirs(dest.parent, made)
            if dest.is_dir():
                raise IsADirectoryError(str(dest))
        except (OSError, ValueError):
            plan["skipped"].append({"file": item["src"],
                                    "reason": "a folder, a file or a link is in the way (not imported)"})
            continue
        dparts = PurePosixPath(item["dest"]).parts
        if dest.name.lower() == "skill.md":              # at any level: a topic can carry its own .claude/skills
            data = _strip_skill_hooks(data.decode("utf-8", errors="replace")).encode("utf-8")
        elif dest.name.lower() in ("claude.md", "claude.local.md", "memory.md") or (
                dest.suffix.lower() == ".md" and ".claude" in dparts and "skills" not in dparts):
            data = _defang_imports(data.decode("utf-8", errors="replace")).encode("utf-8")
        rel_parent = str(PurePosixPath(item["dest"]).parent)
        is_md_level = dest.name in ("memory.md", "CLAUDE.md") and item["kind"] in ("project", "topic", "root_memory") \
            and len(PurePosixPath(item["dest"]).parts) in (1, 3, 5)
        if is_md_level and dest.exists():
            text = data.decode("utf-8", errors="replace")
            fresh = rel_parent in new_levels
            if dest not in before:
                before[dest] = dest.read_bytes()
            if dest.name == "CLAUDE.md":
                body = text if "@memory.md" in text else text.rstrip() + "\n\n@memory.md\n"
                if fresh:
                    # the text under the first "# " heading is the description shown in the app: without a
                    # heading in the imported file, the generated one ("# Topic blog") stays above it
                    head = dest.read_text(errors="replace").splitlines()[:1]
                    if head and head[0].startswith("# ") and not re.search(r"^# ", text, re.M):
                        body = head[0] + "\n\n" + body.lstrip()
                    dest.write_text(body)
                else:
                    dest.write_text(dest.read_text(errors="replace").rstrip() + _section("Imported instructions", text.replace("@memory.md", ""), plan.get("at")))
            elif fresh or _is_template(dest):
                head = dest.read_text(errors="replace").strip()
                dest.write_text((head + "\n\n" if head else "") + text.strip() + "\n")
            else:
                dest.write_text(dest.read_text(errors="replace").rstrip() + _section("Imported", text, plan.get("at")))
            (written if fresh else merged).append(item["dest"])
            continue
        if dest.exists():
            if dest.read_bytes() == data:
                continue
            new = _free(dest)
            renamed_files.append({"from": item["dest"], "to": str(new.relative_to(root))})
            dest = new
        made.append(dest)
        dest.write_bytes(data)
        written.append(str(dest.relative_to(root)))


def _report(plan: dict, projects: list[str], topics: list[str], written: list[str], merged: list[str],
            renamed: list[dict], skills: dict[str, str]) -> str:
    out = [f"# Import of {workspace_time.fmt(plan.get('at') or time.time(), '%Y-%m-%d %H:%M %Z')}", "",
           f"- Projects created: {', '.join(projects) or '-'}",
           f"- Topics created: {', '.join(topics) or '-'}",
           f"- Files written: {len(written)}",
           f"- Memory / instructions merged into existing files: {', '.join(merged) or '-'}",
           f"- Skills: {', '.join(sorted(skills.values())) or '-'}"]
    if renamed:
        out += ["", "## Files kept next to an existing one", ""] + [f"- {r['from']} -> {r['to']}" for r in renamed]
    if plan["renamed"]:
        out += ["", "## Names changed to valid folder names", ""] + [f"- {r['from']} -> {r['to']}" for r in plan["renamed"]]
    if plan["aside"]:
        out += ["", "## Kept aside in this folder (to do: tasks, scheduled jobs, keys)", ""] + [f"- {a}" for a in plan["aside"]]
    if plan["secrets"]:
        out += ["", "## Refused: contain a secret (add the keys in Settings -> Keys instead)", ""] + \
               [f"- {s['file']} ({', '.join(s['kinds'])})" for s in plan["secrets"]]
    if plan["skipped"]:
        out += ["", "## Skipped", ""] + [f"- {s['file']}: {s['reason']}" for s in plan["skipped"]]
    return "\n".join(out) + "\n"


FINISH_PROMPT = """An import from my previous agent was just applied. Read {report} first, then finish it with me:
1. Look through the imported memory: merge duplicates into the right memory.md (topic > project > root), \
fix anything contradictory, keep it concise. The sections titled "## Imported" were appended to files that \
already had content.
2. tasks.md (if present in {folder}): create the open tasks in tasks.json (skill maxxing-tasks).
3. crons.md (if present): propose each recurring job as a scheduled job (skill maxxing-cron) - ask me before \
creating or enabling any. One that was paused there stays off here, and a change I had asked for that was never made \
is settled with me first.
4. SECRETS.md (if present): list the keys I need to add in Settings -> Keys (never ask me to paste them here), and \
the connected services (MCP servers) I may want to connect again (skill maxxing-mcp) - ask me before adding any.
5. Tell me in a few lines what was imported and what is left for me to do."""


def finish_prompt(result: dict[str, Any]) -> str:
    return FINISH_PROMPT.format(report=result.get("report", "imports/"), folder=result.get("folder", "imports/"))
