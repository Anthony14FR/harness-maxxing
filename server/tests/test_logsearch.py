"""Search in the journal: a period, a minimum level, a text, the units of one session (logsearch.py)."""
from __future__ import annotations

import json

import pytest

from maxxing import logsearch
from maxxing.sessions import store


def _j(msg, unit="claude-maxxing.service", prio="6", at=1_700_000_000):
    return json.dumps({"MESSAGE": msg, "_SYSTEMD_UNIT": unit, "PRIORITY": prio, "__REALTIME_TIMESTAMP": str(at * 1_000_000)})


JOURNAL = "\n".join([
    _j("INFO maxxing.app: started"),
    _j("WARNING maxxing.cron: job c_1 is late"),
    _j("ERROR maxxing.sessions: turn failed for 12345678"),
    _j("Traceback (most recent call last):"),
    _j('  File "x.py", line 1, in f'),
    _j("ValueError: boom"),
    _j("INFO:     127.0.0.1 - GET /api/health 200"),
    _j("plain line of a turn", unit="maxxing-12345678.service"),
    _j("the kernel killed it", unit="maxxing-12345678.service", prio="3"),
    _j([104, 105, 255], unit="maxxing-12345678.service"),
    "not json",
])


@pytest.fixture
def journal(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(logsearch, "_run", lambda args: calls.append(args) or JOURNAL)
    return calls


def test_levels_and_tracebacks(journal):
    rows = logsearch.search(["claude-maxxing"])["rows"]
    assert [r["level"] for r in rows] == ["info", "warning", "error", "error", "error", "error", "info", "info", "error", "info"]
    assert rows[0]["unit"] == "claude-maxxing" and rows[-1]["text"].startswith("hi")
    r = logsearch.search(["claude-maxxing"], level="error")
    assert r["matched"] == 5 and r["scanned"] == 10 and not r["truncated"]
    assert "ValueError: boom" in r["lines"][3] and r["lines"][3].startswith("2023-11-")
    assert logsearch.search(["claude-maxxing"], level="warning")["matched"] == 6


def test_text_period_and_limit(journal):
    assert logsearch.search(["claude-maxxing"], q="BOOM")["matched"] == 1
    assert len(logsearch.search(["claude-maxxing"], lines=2)["lines"]) == 2
    logsearch.search(["a", "b"], since="1h")
    args = journal[-1]
    assert args[:5] == ["-o", "json", "--no-pager", "-n", str(logsearch.SCAN_MAX)]
    assert args[5:9] == ["-u", "a", "-u", "b"] and args[9] == "--since" and args[10].startswith("@")
    for bad in ({"level": "loud"}, {"since": "1 hour ago; reboot"}):
        with pytest.raises(ValueError):
            logsearch.search(["claude-maxxing"], **bad)


def test_secrets_are_masked_again(monkeypatch):
    monkeypatch.setattr(logsearch, "_run", lambda args: _j("token ghp_" + "a" * 36, unit="maxxing-12345678.service"))
    assert "ghp_<redacted>" in logsearch.search(["x"])["lines"][0]


def test_api_search_and_session(client, journal):
    r = client.get("/api/system/logs?level=error&q=boom").json()
    assert r["matched"] == 1 and r["lines"][0].endswith("ValueError: boom") and r["scanned"] == 10
    m = store.new_meta("", "S")
    m["id"] = "12345678" + m["id"][8:]
    store.create(m)
    r = client.get(f"/api/system/logs?session={m['id']}").json()
    # the turn unit's lines + the server's lines that name the session
    assert [ln.split(": ", 1)[1] for ln in r["lines"]] == ["ERROR maxxing.sessions: turn failed for 12345678",
                                                         "plain line of a turn", "the kernel killed it", "hi�"]
    assert journal[-1][5:9] == ["-u", "claude-maxxing", "-u", "maxxing-12345678"]
    assert client.get("/api/system/logs?session=00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get("/api/system/logs?session=a;b").status_code == 404
    assert client.get("/api/system/logs?level=loud").json()["error"] == "bad_level"
    assert client.get("/api/system/logs?since=1y").json()["error"] == "bad_since"
    assert client.get("/api/system/logs?unit=ssh&q=x").status_code == 400


def test_entries_of_several_lines_are_not_taken_for_a_cut_journal(monkeypatch):
    """SCAN_MAX counts journal entries: 5,000 tracebacks of 5 lines are 5,000 entries read, nothing cut."""
    tb = "ERROR maxxing.x: failed\nTraceback (most recent call last):\n  File \"x.py\", line 1\n    f()\nValueError: boom"
    monkeypatch.setattr(logsearch, "_run", lambda args: "\n".join([_j(tb)] * 5000))
    r = logsearch.search(["claude-maxxing"], level="error")
    assert r["scanned"] == 5000 and not r["truncated"] and r["matched"] == 25000
    monkeypatch.setattr(logsearch, "_run", lambda args: "\n".join([_j("one")] * logsearch.SCAN_MAX))
    assert logsearch.search(["claude-maxxing"])["truncated"]


def test_long_lines_are_masked_before_the_cut_and_entries_below_the_level_are_not_masked(monkeypatch):
    from maxxing import logs
    key = "sk-ant-api03-" + "k" * 40
    long_line = "x" * 3950 + " " + key + " " + "y" * 44_000                        # the key ends past LINE_MAX
    monkeypatch.setattr(logsearch, "_run", lambda args: "\n".join(
        [_j("ERROR maxxing.app: " + long_line)] + [_j("INFO maxxing.app: " + "z" * 48_000)] * 50))
    masked: list[int] = []
    real = logs.redact
    monkeypatch.setattr(logs, "redact", lambda t: masked.append(len(t)) or real(t))
    r = logsearch.search(["x"], level="error")
    assert r["matched"] == 1 and "sk-ant-api03-<redacted>" in r["rows"][0]["text"] and "kkkk" not in r["rows"][0]["text"]
    assert len(masked) == 1 and masked[0] <= logsearch.MESSAGE_MAX


def test_a_private_key_over_several_lines_is_masked_whole(monkeypatch):
    import re
    from maxxing import logs
    monkeypatch.setattr(logs, "_PATTERNS", [*logs._PATTERNS, (re.compile(     # a rule that needs the whole text
        r"(-----BEGIN [A-Z ]{0,40}PRIVATE KEY(?: BLOCK)?-----).*?(?:-----END [A-Z ]{0,40}-----|\Z)", re.S), r"\1<redacted>")])
    key = "-----BEGIN PRIVATE KEY-----\nMIIFAKEFAKEFAKE\nQRSTUVWXYZfakefake\n-----END PRIVATE KEY-----"
    rows = logsearch.parse(_j("failed\n" + key + "\nafter"))
    text = "\n".join(r["text"] for r in rows)
    assert "FAKEFAKE" not in text and "fakefake" not in text and "END PRIVATE" not in text
    assert text.startswith("failed") and text.endswith("after")


def test_a_user_install_filters_on_the_user_service_not_on_user_at_uid(monkeypatch):
    def entry(msg, **f):
        return json.dumps({"MESSAGE": msg, "PRIORITY": "6", "__REALTIME_TIMESTAMP": "1700000000000000", **f})
    user = "\n".join([
        entry("other turn", _SYSTEMD_UNIT="user@1000.service", _SYSTEMD_USER_UNIT="claude-maxxing.service"),
        entry("started for 12345678", _SYSTEMD_UNIT="user@1000.service", _SYSTEMD_USER_UNIT="claude-maxxing.service"),
        entry("another turn", _SYSTEMD_UNIT="user@1000.service", _SYSTEMD_USER_UNIT="claude-maxxing.service"),
    ])
    monkeypatch.setattr(logsearch, "_run", lambda args: user)
    r = logsearch.search(["claude-maxxing"], mention={"claude-maxxing": "12345678"})
    assert [x["unit"] for x in r["rows"]] == ["claude-maxxing"] and r["matched"] == 1
    system = "\n".join(entry(m, _SYSTEMD_UNIT="claude-maxxing.service") for m in ("a", "b for 12345678", "c"))
    monkeypatch.setattr(logsearch, "_run", lambda args: system)
    assert logsearch.search(["claude-maxxing"], mention={"claude-maxxing": "12345678"})["matched"] == 1


@pytest.mark.parametrize("n,refused", [(199, False), (200, False), (201, True), (240, True)])
def test_cli_grep_longer_than_the_api_limit_is_refused_not_cut(monkeypatch, capsys, n, refused):
    import argparse

    from maxxing import cmd_observe
    monkeypatch.setattr(logsearch, "_run", lambda args: JOURNAL)
    a = argparse.Namespace(unit="", session="", since="", level="", grep="x" * n, lines=200, json=True)
    code = cmd_observe._logs(a)
    out = capsys.readouterr()
    if refused:
        assert code == 2 and "at most 200 characters" in out.err and out.out == ""
    else:
        assert code == 0 and json.loads(out.out)["matched"] == 0


def test_levels_follow_their_lines_when_masking_folds_a_block(monkeypatch):
    block = "-----BEGIN PRIVATE KEY-----\nabcdef\nghijkl\n-----END PRIVATE KEY-----"
    monkeypatch.setattr(logsearch.logs, "redact", lambda t: t.replace(block, "<key>").replace("abc", "<x>"))
    monkeypatch.setattr(logsearch, "_run", lambda args: _j(f"INFO maxxing.app: start\n{block}\nERROR maxxing.app: stopped"))
    rows = logsearch.search(["claude-maxxing"])["rows"]
    assert [(r["level"], r["text"]) for r in rows] == [("info", "INFO maxxing.app: start"), ("info", "<key>"),
                                                       ("error", "ERROR maxxing.app: stopped")]
    only = logsearch.search(["claude-maxxing"], level="error")["rows"]
    assert [r["text"] for r in only] == ["ERROR maxxing.app: stopped"]
    monkeypatch.setattr(logsearch, "_run", lambda args: _j(f"INFO maxxing.app: a\n{block}\nb\nERROR maxxing.app: c"))
    assert [r["text"] for r in logsearch.search(["claude-maxxing"], level="error")["rows"]] == ["ERROR maxxing.app: c"]


_CHAINED = ("Traceback (most recent call last):\n  File \"x.py\", line 1, in f\nValueError: initial cause\n\n"
            "The above exception was the direct cause of the following exception:\n\n"
            "Traceback (most recent call last):\n  File \"x.py\", line 2, in g\nRuntimeError: final detail")


@pytest.mark.parametrize("per_line", [False, True])
def test_chained_exceptions_keep_the_final_one(monkeypatch, per_line):
    """A blank line or "The above exception..." between two exceptions reset the level: the errors-only search stopped
    at the initial cause. The next ordinary line stays info."""
    msgs = _CHAINED.split("\n") if per_line else [_CHAINED]
    journal = "\n".join([_j("INFO maxxing.app: before")] + [_j("ERROR maxxing.app: failed", prio="3")] +
                        [_j(m) for m in msgs] + [_j("plain line after")])
    monkeypatch.setattr(logsearch, "_run", lambda args: journal)
    r = logsearch.search(["claude-maxxing"], level="error")
    assert "RuntimeError: final detail" in r["lines"][-1]
    assert not any("plain line after" in x or "before" in x for x in r["lines"])
    assert [x["level"] for x in logsearch.search(["claude-maxxing"])["rows"]][-1] == "info"


@pytest.mark.parametrize("n", [200, 5000])
def test_the_zone_is_resolved_once_per_search(monkeypatch, n):
    """Each timestamped row used to ask for the workspace zone again (a config read per row)."""
    from maxxing import workspace_time
    journal = "\n".join([_j(f"line {k}", at=1_700_000_000 + k) for k in range(n)] +
                        [_j("too far", at=10**17), json.dumps({"MESSAGE": "no date", "_SYSTEMD_UNIT": "claude-maxxing.service"})])
    monkeypatch.setattr(logsearch, "_run", lambda args: journal)
    real, calls = workspace_time.zone, []
    monkeypatch.setattr(workspace_time, "zone", lambda: calls.append(1) or real())
    r = logsearch.search(["claude-maxxing"], lines=n + 2)
    assert len(calls) == 1 and len(r["lines"]) == n + 2
    assert r["lines"][0] == f"{workspace_time.fmt(1_700_000_000, '%Y-%m-%dT%H:%M:%S%z', '-')} claude-maxxing: line 0"
    assert r["lines"][-2].startswith("- claude-maxxing: too far") and r["lines"][-1].startswith("- claude-maxxing: no date")
