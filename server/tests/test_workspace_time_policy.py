"""No server clock where the workspace's is meant: an AST check of server/maxxing/**.

Dates a person or the model reads, file and folder names, calendar days go through maxxing/workspace_time.py. This
fails on a naive `datetime.now()` / `datetime.today()` / `date.today()`, a `fromtimestamp` without a zone, an
`astimezone()` without argument, `time.localtime`, `time.mktime` and `time.strftime` without an explicit time tuple,
anywhere but workspace_time.py. Import aliases are followed (`import datetime as dt`, `from datetime import
datetime as D`, `from time import strftime`).

A real exception goes in ALLOWED, keyed "file:function" (the innermost def, "<module>" at the top) with its reason.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "maxxing"
CENTRAL = "workspace_time.py"

ALLOWED: dict[str, str] = {
    "mail/imap.py:_idate": "imaplib.Internaldate2tuple returns a time.localtime() tuple of the instant: time.mktime "
                           "is its exact inverse, the result is an epoch",
}


def _aliases(tree: ast.AST) -> tuple[dict[str, str], dict[str, str]]:
    """(module aliases {name: "datetime"|"time"}, imported objects {name: "datetime.datetime"...}) of a file, every
    scope together (an import inside a function counts too)."""
    mods: dict[str, str] = {}
    objs: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in ("datetime", "time"):
                    mods[a.asname or a.name] = a.name
        elif isinstance(node, ast.ImportFrom) and node.module in ("datetime", "time") and not node.level:
            for a in node.names:
                objs[a.asname or a.name] = f"{node.module}.{a.name}"
    return mods, objs


def _qual(func: ast.AST, mods: dict[str, str], objs: dict[str, str]) -> str | None:
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if not isinstance(func, ast.Name):
        return None
    base = mods.get(func.id) or objs.get(func.id)
    return ".".join([base, *reversed(parts)]) if base else None


def _why(call: ast.Call, q: str | None) -> str | None:
    n, kws = len(call.args), {k.arg for k in call.keywords}
    if isinstance(call.func, ast.Attribute) and call.func.attr == "astimezone" and not n and not kws:
        return "astimezone() without a zone"
    if q in ("datetime.datetime.now",) and not n and "tz" not in kws:
        return "naive datetime.now()"
    if q in ("datetime.datetime.today", "datetime.date.today"):
        return f"{q.split('.', 1)[1]}()"
    if q == "datetime.datetime.fromtimestamp" and n < 2 and "tz" not in kws:
        return "fromtimestamp without a zone"
    if q == "datetime.date.fromtimestamp":
        return "date.fromtimestamp (server zone)"
    if q in ("time.localtime", "time.mktime"):
        return q
    if q == "time.strftime" and n < 2:
        return "time.strftime without a time tuple"
    return None


def scan(source: str, name: str) -> list[tuple[str, int, str]]:
    """[(file:function, line, why)] of one file's source."""
    tree = ast.parse(source, name)
    mods, objs = _aliases(tree)
    hits: list[tuple[str, int, str]] = []

    def visit(node: ast.AST, fn: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if isinstance(child, ast.Call):
                why = _why(child, _qual(child.func, mods, objs))
                if why:
                    hits.append((f"{name}:{fn}", child.lineno, why))
            visit(child, inner)
    visit(tree, "<module>")
    return hits


def _all_hits() -> list[tuple[str, int, str]]:
    out = []
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT).as_posix()
        if rel == CENTRAL:
            continue
        out += scan(p.read_text(encoding="utf-8"), rel)
    return out


def test_no_server_clock_outside_workspace_time():
    bad = [f"{key} line {line}: {why}" for key, line, why in _all_hits() if key not in ALLOWED]
    assert not bad, "use maxxing.workspace_time (or add a reasoned ALLOWED entry):\n" + "\n".join(bad)


def test_every_allowed_entry_is_still_needed():
    used = {key for key, _, _ in _all_hits()}
    assert not set(ALLOWED) - used, f"stale ALLOWED entries: {sorted(set(ALLOWED) - used)}"
    assert all(reason.strip() for reason in ALLOWED.values())


@pytest.mark.parametrize("src, found", [
    ("import datetime as dt\ndef f():\n    return dt.datetime.now()", ["f"]),
    ("from datetime import datetime as D\ndef f():\n    return D.now()", ["f"]),
    ("from datetime import datetime\nx = datetime.now(tz=None)", []),            # a zone argument, even None, is explicit
    ("from datetime import date\ndef f():\n    return date.today()", ["f"]),
    ("import datetime\ndef f(ts):\n    return datetime.datetime.fromtimestamp(ts)", ["f"]),
    ("import datetime\ndef f(ts, z):\n    return datetime.datetime.fromtimestamp(ts, z)", []),
    ("def f(d):\n    return d.astimezone()", ["f"]),
    ("def f(d, z):\n    return d.astimezone(z)", []),
    ("import time as t\ndef f():\n    return t.strftime('%Y')", ["f"]),
    ("import time\ndef f():\n    return time.strftime('%Y', time.gmtime())", []),
    ("from time import localtime\ndef f():\n    return localtime()", ["f"]),
    ("import time\nclass A:\n    def g(self):\n        return time.mktime(())", ["g"]),
])
def test_the_scan_follows_aliases(src, found):
    assert [k.split(":", 1)[1] for k, _, _ in scan(src, "x.py")] == found
