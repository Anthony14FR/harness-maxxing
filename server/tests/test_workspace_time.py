"""The workspace's clock (maxxing/workspace_time.py) with the server's clock in UTC: days, bounds, fallbacks, and the
places that decide a day or a time with it (mail quota, restore + crontab, task dates, child processes)."""
from __future__ import annotations

import json
import math
import os
import time
from datetime import date, datetime, timezone

import pytest

from maxxing import config, workspace_time

LATE = datetime(2026, 1, 31, 23, 30, tzinfo=timezone.utc).timestamp()     # 1 Feb 00:30 in Paris, 05:15 in Kathmandu


@pytest.fixture
def utc_server():
    """The server's own clock in UTC, so a workspace zone that differs from it shows."""
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    if previous is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = previous
    time.tzset()


def _zone(name: str) -> None:
    config.update_config(timezone=name)


@pytest.mark.parametrize("zone, day, clock", [("Europe/Paris", "2026-02-01", "00:30"),
                                              ("Asia/Kathmandu", "2026-02-01", "05:15"),
                                              ("UTC", "2026-01-31", "23:30")])
def test_the_day_and_the_time_are_the_workspaces(mx, utc_server, zone, day, clock):
    _zone(zone)
    assert workspace_time.day_key(LATE) == day
    assert workspace_time.fmt(LATE, "%H:%M") == clock
    assert workspace_time.month_key(LATE) == day[:7]
    assert workspace_time.stamp(LATE).startswith(day.replace("-", ""))


def test_zero_is_a_real_instant_and_none_is_now(mx, utc_server):
    _zone("Europe/Paris")
    assert workspace_time.day_key(0) == "1970-01-01"
    assert workspace_time.fmt(None, default="?") == "?" and workspace_time.fmt(math.nan, default="?") == "?"
    assert workspace_time.fmt(1e20, default="?") == "?"                     # out of range: the default, no error
    assert abs(workspace_time.at().timestamp() - time.time()) < 5


@pytest.mark.parametrize("day, hours", [("2026-03-29", 23), ("2026-10-25", 25), ("2026-06-01", 24)])
def test_day_bounds_follow_the_clock_changes(mx, utc_server, day, hours):
    _zone("Europe/Paris")
    start, end = workspace_time.day_bounds(day)
    assert end - start == hours * 3600
    assert datetime.fromtimestamp(start, workspace_time.zone()).strftime("%Y-%m-%d %H:%M") == f"{day} 00:00"
    assert workspace_time.day_bounds(date.fromisoformat(day)) == (start, end)


@pytest.mark.parametrize("bad", ["Mars/Olympus", "localtime", "Factory", "../../etc/passwd", ""])
def test_an_unknown_zone_is_utc_everywhere(mx, utc_server, bad):
    _zone(bad)
    from maxxing import crons
    from maxxing.sessions import store
    assert workspace_time.zone().key == "UTC" and crons.tz().key == "UTC"
    assert store.day_of(LATE) == "2026-01-31" and workspace_time.env() == {"TZ": "UTC"}


def test_an_unknown_zone_gives_child_processes_the_same_utc_fallback(mx, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        _zone("Mars/Olympus")
        assert workspace_time.zone().key == "UTC"
        assert workspace_time.env() == {"TZ": "UTC"}    # not {}: a cron script's `date` would give Tokyo's time
    finally:
        monkeypatch.undo()
        time.tzset()


def test_an_old_zone_name_is_read_under_its_new_one(mx):
    _zone("Asia/Calcutta")
    assert workspace_time.zone().key == "Asia/Kolkata" and workspace_time.valid_zone("Asia/Katmandu") == "Asia/Kathmandu"


def test_iso_dates_without_an_offset_are_the_workspaces(mx, utc_server):
    _zone("Europe/Paris")
    assert workspace_time.to_ts("2026-01-31T23:30") == LATE - 3600           # typed in Paris
    assert workspace_time.to_ts("2026-01-31T23:30:00Z") == LATE
    assert workspace_time.to_ts("2026-01-31T23:30:00+00:00") == LATE
    assert workspace_time.to_ts("2026-01-31T23:30", workspace_time.UTC) == LATE   # a machine stamp
    with pytest.raises(ValueError):
        workspace_time.to_ts("yesterday")


# ---- P0: the mail quota of a day -------------------------------------------------------------------------------
def test_mail_quota_restarts_at_the_workspaces_midnight_and_refunds_the_reserved_day(mx, utc_server, monkeypatch):
    from maxxing.mail import send
    MailError = send.MailError
    _zone("Europe/Paris")
    config.update_config(mail_send_per_day=5)
    clock = {"now": LATE - 3600 - 1}                                         # 31 Jan 23:29:59 in Paris
    monkeypatch.setattr(workspace_time.time, "time", lambda: clock["now"])
    first = send._take("acc", 5)
    assert first == "2026-01-31" and send.sent_today("acc") == 5
    with pytest.raises(MailError):
        send._take("acc", 1)                                                 # the day's cap
    clock["now"] = LATE                                                      # 1 Feb 00:30 in Paris, still 31 Jan in UTC
    assert send.sent_today("acc") == 0
    second = send._take("acc", 2)
    assert second == "2026-02-01"
    send._give_back("acc", 5, first)                                         # the first send failed after midnight
    assert send.sent_today("acc") == 2                                       # never taken off the new day
    send._give_back("acc", 2, second)
    assert send.sent_today("acc") == 0


# ---- P0: a restored zone decides the crontab -------------------------------------------------------------------
def _keep_utc_server(monkeypatch):
    monkeypatch.setenv("MAXXING_SYSTEM_ZONE", "UTC")
    config.update_config(system_clock="keep", timezone="UTC")


def test_a_restore_sets_the_zone_before_writing_the_crontab(mx, utc_server, monkeypatch):
    from maxxing import backup, crons
    _keep_utc_server(monkeypatch)
    jobs = {"jobs": [{"id": "j1", "name": "Night", "schedule": "30 0 * * *", "kind": "shell", "command": "true",
                      "enabled": True}]}
    r = backup._apply({f"{backup.META_DIR}/crons/jobs.json": json.dumps(jobs).encode(),
                       f"{backup.META_DIR}/config.json": json.dumps({"timezone": "Europe/Paris"}).encode()})
    assert r["ok"] and r["crons"] and config.load_config()["timezone"] == "Europe/Paris"
    lines = [ln for ln in crons.read_crontab().splitlines() if " cron run j1" in ln]
    # the server clock stays UTC: the line checks 00:30 Paris itself, never "30 0 * * *" of the UTC clock
    assert lines and all(ln.startswith("30 * * * * ") and "--if-due" in ln for ln in lines)


def test_a_restore_of_the_settings_alone_rewrites_the_crontab(mx, utc_server, monkeypatch):
    from maxxing import backup, crons
    _keep_utc_server(monkeypatch)
    crons.create_job({"name": "Night", "schedule": "30 0 * * *", "kind": "shell", "command": "true"})
    assert any(ln.startswith("30 0 * * * ") for ln in crons.read_crontab().splitlines())
    backup._apply({f"{backup.META_DIR}/config.json": json.dumps({"timezone": "Europe/Paris"}).encode()})
    line = next(ln for ln in crons.read_crontab().splitlines() if " cron run " in ln)
    assert line.startswith("30 * * * * ") and "--if-due" in line


def test_a_restored_zone_that_is_not_one_is_left_out(mx, monkeypatch):
    from maxxing import backup
    _keep_utc_server(monkeypatch)
    backup._apply({f"{backup.META_DIR}/config.json": json.dumps({"timezone": "localtime", "language": "fr"}).encode()})
    cfg = config.load_config()
    assert cfg["timezone"] == "UTC" and cfg["language"] == "fr"


def test_zones_with_other_clock_change_days_are_guarded(mx, monkeypatch):
    from maxxing import crons
    monkeypatch.setenv("MAXXING_SYSTEM_ZONE", "Europe/Athens")
    config.update_config(system_clock="keep", timezone="Asia/Jerusalem")
    # the same offset most of the year, not in the week before the end of March (Jerusalem changes on a Friday)
    assert crons.guarded() and {0.0, 3600.0} <= set(crons._offset_gaps())
    config.update_config(timezone="Europe/Athens")
    assert not crons.guarded()


# ---- P0: task dates written without an offset --------------------------------------------------------------------
def test_a_task_date_without_an_offset_is_the_workspaces_and_a_new_zone_reads_it_again(mx, utc_server):
    from maxxing.api import tasks
    _zone("Europe/Paris")
    (config.workspace() / "tasks.json").write_text(json.dumps({"version": 1, "projects": [], "tasks": [
        {"id": "t1", "title": "Done by hand", "status": "done", "done_at": "2026-01-31T23:30"},
        {"id": "t2", "title": "In UTC", "status": "done", "done_at": "2026-01-31T23:30:00Z"}]}))
    by = {t["id"]: t for t in tasks.load()["tasks"]}
    assert by["t1"]["done_at"] == LATE - 3600 and by["t2"]["done_at"] == LATE
    _zone("Asia/Kathmandu")
    t1 = next(t for t in tasks.load()["tasks"] if t["id"] == "t1")
    assert t1["done_at"] == datetime(2026, 1, 31, 23, 30, tzinfo=workspace_time.zone()).timestamp()


# ---- P0: what a cron script, a check and a model's shell read with `date` ----------------------------------------
def test_child_processes_get_the_workspace_zone(mx, utc_server, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    from maxxing import crons
    from maxxing.engines import claude_code
    _zone("Europe/Paris")
    env = crons._job_env({"id": "c_1", "name": "Report", "topic_path": ""})
    assert env["TZ"] == "Europe/Paris" and claude_code.claude_env()["TZ"] == "Europe/Paris"
    ok, code, out = crons._run_shell({"id": "c_1", "name": "Report", "topic_path": "", "kind": "shell",
                                      "command": "date -d @%d +%%F" % LATE, "timeout_s": 10}, keep=200)
    assert ok and out.strip() == "2026-02-01"
    assert os.environ.get("TZ") == "UTC"                                     # the server's own clock is untouched
