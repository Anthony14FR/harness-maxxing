"""The interface reads every date in the workspace time zone (Settings -> General), never the browser's: the helpers of
web/src/lib/workspaceTime.ts run by Node in several browser zones, and a static guard on the web sources."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web" / "src"
WT = WEB / "lib" / "workspaceTime.ts"
FORMAT = WEB / "lib" / "format.ts"


def _run(tmp_path: Path, source: Path, script: str, browser_tz: str = "UTC"):
    """Import `source` as `m` in a Node whose own zone (the "browser's") is `browser_tz`; JSON of `script`'s value."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    (tmp_path / "mod.ts").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        f"import * as m from './mod.ts'\nconsole.log(JSON.stringify(await (async () => {{ {script} }})()))\n", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path, capture_output=True,
                       text=True, timeout=60, env={**os.environ, "TZ": browser_tz})
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


BROWSERS = ["UTC", "Europe/Paris", "Pacific/Auckland", "America/Los_Angeles"]


@pytest.mark.parametrize("browser", BROWSERS)
def test_days_are_the_workspace_zone_whatever_the_browser(tmp_path, browser):
    # server in UTC, workspace in Paris: A = 31 Jan 23:30 UTC (1 Feb 00:30 Paris), B = 22:30 UTC, C = 1 Feb 00:00 UTC
    out = _run(tmp_path, WT, """const P = 'Europe/Paris'
        const A = Date.UTC(2026, 0, 31, 23, 30) / 1000, B = Date.UTC(2026, 0, 31, 22, 30) / 1000, C = Date.UTC(2026, 1, 1) / 1000
        return [m.dayKey(A, P), m.dayKey(B, P), m.dayKey(C, P), m.todayIn(P, A), m.yesterdayIn(P, A), m.fileStamp(A, P),
                m.partsIn(A, P).hour, m.formatIn(A, 'en', P, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })]""", browser)
    assert out == ["2026-02-01", "2026-01-31", "2026-02-01", "2026-02-01", "2026-01-31", "20260201-003000", 0, "00:30"]


@pytest.mark.parametrize("browser", ["UTC", "Europe/Paris"])
def test_paris_daylight_saving_days_have_23_and_25_hours(tmp_path, browser):
    out = _run(tmp_path, WT, """const P = 'Europe/Paris'
        const len = (d) => (m.startOfDay(m.addDays(d, 1), P) - m.startOfDay(d, P)) / 3600
        const iso = (t) => new Date(t * 1000).toISOString()
        const after = Date.UTC(2026, 2, 29, 22, 30) / 1000          // 30 March 00:30 in Paris (summer time)
        return [len('2026-03-29'), len('2026-10-25'), len('2026-06-01'), iso(m.startOfDay('2026-03-29', P)),
                iso(m.startOfDay('2026-10-25', P)), m.yesterdayIn(P, after), iso(m.nextMidnight(P, after)),
                m.addDays('2026-03-28', 1), m.addDays('2026-10-25', 1),
                m.todayIn(P, Date.UTC(2026, 9, 25, 22, 59) / 1000), m.todayIn(P, Date.UTC(2026, 9, 25, 23, 0) / 1000)]""", browser)
    assert out == [23, 25, 24, "2026-03-28T23:00:00.000Z", "2026-10-24T22:00:00.000Z", "2026-03-29",
                   "2026-03-30T22:00:00.000Z", "2026-03-29", "2026-10-26", "2026-10-25", "2026-10-26"]


def test_kathmandu_and_a_midnight_the_clocks_skip(tmp_path):
    out = _run(tmp_path, WT, """const K = 'Asia/Kathmandu'
        return [m.offsetIn(Date.UTC(2026, 0, 31) / 1000, K), m.dayKey(Date.UTC(2026, 0, 31, 18, 14) / 1000, K),
                m.dayKey(Date.UTC(2026, 0, 31, 18, 15) / 1000, K), new Date(m.startOfDay('2026-02-01', K) * 1000).toISOString(),
                new Date(m.startOfDay('2026-09-06', 'America/Santiago') * 1000).toISOString(),
                m.fileStamp(Date.UTC(2026, 0, 31, 18, 15) / 1000, K), m.offsetIn(Date.UTC(2026, 6, 1) / 1000, 'Europe/Paris')]""")
    # Santiago moves from 00:00 to 01:00 on 6 Sep 2026: the day starts at 01:00 local (04:00 UTC)
    assert out == [345, "2026-01-31", "2026-02-01", "2026-01-31T18:15:00.000Z", "2026-09-06T04:00:00.000Z", "20260201-000000", 120]


@pytest.mark.parametrize("browser", ["UTC", "Pacific/Kiritimati", "Pacific/Pago_Pago"])
def test_civil_dates_and_labels_never_move(tmp_path, browser):
    out = _run(tmp_path, WT, """const P = 'Europe/Paris', now = Date.UTC(2026, 11, 20, 23, 30) / 1000   // 21 Dec 00:30 Paris
        const w = { today: 'T', yesterday: 'Y' }
        return [m.formatCivil('2026-03-29', 'en', { day: 'numeric', month: 'short' }), m.formatCivil('nope', 'en'),
                m.dayLabel(now - 60, 'en', P, w, now), m.dayLabel(now - 3600, 'en', P, w, now),
                m.dayLabel(Date.UTC(2026, 11, 19, 12) / 1000, 'en', P, w, now), m.dayLabel(Date.UTC(2025, 11, 31, 12) / 1000, 'en', P, w, now),
                m.formatIn(now, 'en', 'Factory', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }), m.formatIn(NaN, 'en', P), m.dayKey(NaN, P)]""", browser)
    assert out == ["Mar 29", "", "T", "Y", "Saturday, December 19", "Wednesday, December 31, 2025", "23:30", "", "1970-01-01"]


@pytest.mark.parametrize("browser", ["UTC", "America/Los_Angeles"])
def test_fmt_date_reads_the_workspace_zone_once_known(tmp_path, browser):
    out = _run(tmp_path, FORMAT, """const at = Date.UTC(2026, 0, 31, 23, 30) / 1000, o = { dateStyle: undefined, timeStyle: undefined, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }
        const before = m.fmtDate(at, 'en', undefined, o)
        m.setWorkspaceZone('Europe/Paris')
        m.setWorkspaceZone(undefined)                                 // a settings read without a zone keeps the known one
        return [before, m.fmtDate(at, 'en', undefined, o), m.fmtDate(at, 'en', 'Asia/Kathmandu', o), m.fmtDate(at, 'en', 'Factory', o), m.workspaceZone()]""",
               browser)
    assert out == ["23:30" if browser == "UTC" else "15:30", "00:30", "05:15", "23:30", "Europe/Paris"]


# ------------------------------------------------------------------------------------------------- static guard
# Reading a date in the browser's zone: these calls are refused outside the two helpers, except where listed.
OWNERS = {"lib/workspaceTime.ts", "lib/format.ts"}
ALLOW = {
    "features/browser/LiveView.tsx": "PASTE_MAX.toLocaleString(): a number, not a date",
    "features/agents/CutNote.tsx": "m.cut.toLocaleString(): a number, not a date",
    "features/voice/VoiceCallSettings.tsx": "(v / 1000).toLocaleString(): a number, not a date",
}
IMPLICIT = re.compile(r"\.(?:toLocaleString|toLocaleDateString|toLocaleTimeString|toDateString)\(|"
                      r"\.(?:getHours|getMinutes|getSeconds|getDate|getDay|getMonth|getFullYear)\(")
FILES = sorted(p for p in WEB.rglob("*") if p.suffix in (".ts", ".tsx"))


def _code(p: Path) -> str:
    s = p.read_text(encoding="utf-8")
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$|\s//\s.*$", "", s)


def _intl_without_zone(code: str) -> list[str]:
    """Each `new Intl.DateTimeFormat(...)` call whose arguments do not name a timeZone."""
    bad = []
    for m in re.finditer(r"new Intl\.DateTimeFormat\(", code):
        depth, i = 1, m.end()
        while depth and i < len(code):
            depth += {"(": 1, ")": -1}.get(code[i], 0)
            i += 1
        call = code[m.start():i]
        if not re.search(r"\btimeZone\b", call):
            bad.append(call[:80])
    return bad


def test_no_date_is_read_in_the_browser_zone():
    assert FILES
    bad = {}
    for p in FILES:
        rel = p.relative_to(WEB).as_posix()
        if rel in OWNERS or rel in ALLOW:
            continue
        code = _code(p)
        found = [m.group(0) for m in IMPLICIT.finditer(code)] + _intl_without_zone(code)
        if found:
            bad[rel] = found
    assert not bad, (f"dates read in the browser's zone: {bad}. Use useWorkspaceTime() / lib/workspaceTime.ts (or fmtDate), "
                     "or add the file to ALLOW with its reason when it is not a date")


def test_the_allowlist_has_no_stale_entry():
    for rel, why in ALLOW.items():
        p = WEB / rel
        assert p.is_file() and why, rel
        assert IMPLICIT.search(_code(p)), f"{rel} no longer needs its exception"


def test_the_guard_catches_what_it_should():
    assert _intl_without_zone("new Intl.DateTimeFormat(lang, { day: 'numeric' }).format(d)")
    assert not _intl_without_zone("new Intl.DateTimeFormat(lang, {\n  timeZone: tz,\n  day: f(x),\n})")
    assert IMPLICIT.search("d.getHours()") and not IMPLICIT.search("d.getUTCHours()")


def test_team_summary_presets_go_by_arrival_like_the_server():
    src = (WEB / "features" / "team" / "Chat.tsx").read_text(encoding="utf-8")
    assert "m.recv ?? m.at" in src and "arrival(m) > from" in src and "m.at > from" not in src
    assert re.search(r"recv\?: number", (WEB / "lib" / "queries" / "team.ts").read_text(encoding="utf-8"))
