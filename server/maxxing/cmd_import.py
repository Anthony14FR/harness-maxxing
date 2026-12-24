"""`maxxing import <zip> [--dry-run]` / `maxxing import --prompt [agent]` - import another agent's memory."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import cli


def _configure(p) -> None:
    p.add_argument("zip", nargs="?", help="the zip made by the old agent (see --prompt)")
    p.add_argument("--dry-run", action="store_true", help="only show what would be imported")
    p.add_argument("--prompt", nargs="?", const="other", metavar="AGENT",
                   help="print the prompt to give the old agent (hermes, claude-code, openclaw, codex, cursor, "
                        "grok-bot, openbot, orca, mercury, other; full names work too)")
    p.add_argument("--json", action="store_true", help="machine-readable output")


def _fail(a, code: str, msg: str, text: str | None = None) -> None:
    print(json.dumps({"error": code, "message": msg}) if a.json else (text or msg))


def _handler(a) -> int:
    from . import importer
    if a.prompt is not None:                             # "" is a value, not an absent option
        if a.zip:                                        # `--prompt Grok Build` leaves "Build" as the zip
            _fail(a, "usage", "Give either a zip or --prompt, not both (a name of several words goes between "
                  'quotes: --prompt "Grok Build")')
            return 2
        print(importer.prompt(a.prompt))
        return 0
    if not a.zip:
        print("Usage: maxxing import <export.zip> [--dry-run]   |   maxxing import --prompt [agent]")
        return 2
    src = Path(a.zip).expanduser()
    if not src.is_file():
        _fail(a, "not_found", f"No such file: {src}")
        return 2
    tmp = None                                           # the copy this command made (never the user's zip)
    try:
        if a.dry_run:
            res = importer.inspect(src)
        else:
            try:
                _, tmp = importer.new_upload()
                shutil.copyfile(src, tmp)
            except OSError as e:                         # a full disk, a read-only state folder
                raise importer.ImportFailed(500, "write_failed", f"Could not copy the zip: {e}") from None
            res = importer.apply(tmp)
            res["finish_prompt"] = importer.finish_prompt(res)
    except importer.ImportFailed as e:
        _fail(a, e.code, e.message, f"Import refused: {e.message}")
        return 1
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    if a.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if a.dry_run:
        for pr in res["projects"]:
            tps = ", ".join(("" if t["exists"] else "+") + t["name"] for t in pr["topics"]) or "-"
            print(f"{'merge' if pr['exists'] else 'new  '}  {pr['name']}: {tps}")
        print(f"skills: {', '.join(res['skills']) or '-'} · aside: {', '.join(res['aside']) or '-'} · "
              f"{res['files']} files")
    else:
        print(f"Imported: {len(res['projects'])} new projects, {len(res['topics'])} new topics, {res['files']} files.")
        print(f"Report: {res['report']}")
    for s in res["secrets"]:
        print(f"refused (contains {', '.join(s['kinds'])}): {s['file']}")
    for s in res["skipped"]:
        print(f"skipped ({s['reason']}): {s['file']}")
    if not a.dry_run:
        print("\nLast step: open a session in general/inbox and send it this message, so that Claude tidies the "
              "memory, creates the tasks, proposes the scheduled jobs and lists the keys to add:\n")
        print(res["finish_prompt"])
    return 0


cli.register("import", "Import the memory of another agent from a zip", _configure, _handler)
