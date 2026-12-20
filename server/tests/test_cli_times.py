"""Times printed by the command line are in the workspace time zone (Settings -> General), not in the server's clock."""
from __future__ import annotations

import os
import time

import pytest

from maxxing import cli, config

AT = 1_800_000_000          # 2027-01-15 08:00 UTC = 17:00 in Tokyo


@pytest.fixture
def tokyo(mx):
    """The server's own clock in UTC and the workspace in Tokyo, so the zone used shows."""
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    config.update_config(timezone="Asia/Tokyo")
    yield
    if previous is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = previous
    time.tzset()


def test_local_time_uses_the_workspace_zone(tokyo):
    assert cli.local_time(AT, "%Y-%m-%d %H:%M") == "2027-01-15 17:00"
    assert cli.local_time(str(AT), "%H:%M") == "17:00"


def test_local_time_falls_back_to_utc_for_an_unknown_zone(tokyo):
    config.update_config(timezone="Nowhere/Atlantis")
    assert cli.local_time(AT, "%H:%M") == "08:00"


def test_listing_helpers_use_the_workspace_zone(tokyo):
    from maxxing import cmd_backup, cmd_community, cmd_mail, cmd_search
    assert cmd_mail._when(AT) == "2027-01-15 17:00" and cmd_mail._when(None) == "?"
    assert cmd_backup._when(AT) == "2027-01-15 17:00" and cmd_backup._when("") == "-"
    assert cmd_backup._when("damaged") == "-"
    late = AT + 16 * 3600                                  # 2027-01-16 00:00 UTC: already the 16th in Tokyo
    assert cmd_search._day(late - 1) == "2027-01-16" and cmd_search._day("x") == ""
    assert cmd_community._day(late - 1) == "2027-01-16" and cmd_community._day(None) == "?"


def test_feed_list_prints_the_workspace_time(tokyo, monkeypatch, capsys):
    from maxxing import cmd_feed
    ev = {"at": AT, "count": 1, "read": True, "level": "info", "source": "mail", "title": "Invoice"}
    monkeypatch.setattr(cmd_feed, "_list", lambda feed, a: {"events": [ev], "unread": 0})
    assert cli.main(["feed", "list"]) == 0
    assert "01-15 17:00  info" in capsys.readouterr().out


def test_session_trace_prints_the_workspace_time(tokyo, monkeypatch, capsys):
    from maxxing.sessions import service, trace
    turn = {"n": 1, "at": AT, "state": "done", "duration_s": 2.0, "model_calls": 1, "tool_calls": 0, "errors": 0,
            "total_tokens": 10, "cost_usd": None, "prompt": "hello"}
    monkeypatch.setattr(service, "find_session", lambda to: {"id": "s1"})
    monkeypatch.setattr(trace, "turns", lambda sid: [turn])
    assert cli.main(["sessions", "trace", "s1"]) == 0
    assert "01-15 17:00:00" in capsys.readouterr().out


def test_custom_status_dates_the_pending_update_in_the_workspace_zone(tokyo, monkeypatch, capsys):
    from maxxing import cmd_custom
    monkeypatch.setattr(cmd_custom.customs, "summary", lambda: {
        "git": True, "customs": [], "dirty": [], "rebase": False,
        "pending": {"at": AT, "reason": "conflict", "target_version": "9.9.9"}})
    monkeypatch.setattr(cmd_custom.webbuild, "status", lambda: {"customized": []})
    monkeypatch.setattr(cmd_custom.customs, "web_leftovers", lambda: [])
    assert cli.main(["custom", "status"]) == 0
    assert "(2027-01-15 17:00)" in capsys.readouterr().out


def test_role_history_prints_the_workspace_time(client, topic, tokyo, monkeypatch, capsys):
    from test_agents import A, _create, _on

    from maxxing import agent_role
    _on(client)
    _create(client)
    monkeypatch.setattr(agent_role, "history", lambda path: [{"version": 1, "at": AT, "chars": 42, "by": "owner",
                                                              "why": "first"}])
    assert cli.main(["agents", "role-history", A]) == 0
    assert "2027-01-15 17:00" in capsys.readouterr().out


def test_local_time_says_a_missing_or_impossible_date_and_never_raises(tokyo):
    assert cli.local_time(None, "%Y") == "?" and cli.local_time(True, "%Y") == "?"
    assert cli.local_time("x", "%Y", "-") == "-" and cli.local_time(float("nan"), "%Y") == "?"
    assert cli.local_time(253402300800 * 10, "%Y") == "?"          # past year 9999 (a Date header of 9999 in Tokyo)
    assert cli.local_time(0, "%Y-%m-%d %H:%M") == "1970-01-01 09:00"   # 0 is an instant; "not set" is None
    from maxxing import cmd_mail
    assert cmd_mail._when(253402297200) == "?"                       # 9999-12-31 23:00 UTC: past 9999 in Tokyo
