"""Per-check health (`checks`, `status` of GET /api/system/health): green only for a recent successful check."""
import time

import pytest

from maxxing import config, cpu, health
from maxxing.telegram import gateway


@pytest.fixture
def calm(monkeypatch, mx):
    """Every measure healthy and verified: the services up, the engine checked a minute ago, Telegram off."""
    monkeypatch.setattr(health, "disk", lambda path=None: {"total": 100e9, "free": 50e9, "pct": 50.0})
    monkeypatch.setattr(health, "meminfo", lambda: {"total": 8 << 30, "avail": 4 << 30})
    monkeypatch.setattr(health, "_systemctl_show_all", lambda names: {n: {"LoadState": "loaded", "ActiveState": "active",
                                                                          "UnitFileState": "enabled"} for n in names})
    monkeypatch.setattr(health, "failed_crons", lambda hours=24: [])
    monkeypatch.setattr(cpu, "felt_pressure", lambda cfg=None: None)
    monkeypatch.setattr(cpu, "note_pressure", lambda p, now=None: 0.0)
    acct = {"ok": True, "method": "token", "error": "", "ends": "", "checked_at": time.time() - 60}
    from maxxing import engines
    monkeypatch.setattr(engines, "driver", lambda eng: type("D", (), {"account": lambda self: dict(acct)})())
    monkeypatch.setattr(gateway, "status", lambda: {"configured": False})
    return acct


def test_all_checks_ok_is_green(calm):
    h = health.collect(force=True)
    assert h["status"] == "ok" and h["ok"] is True
    assert set(h["checks"]) >= {"disk", "memory", "cpu", "services", "engine", "telegram", "backup", "crons", "logins"}
    for c in h["checks"].values():
        assert set(c) == {"status", "checked_at", "reason", "enabled"}
    assert h["checks"]["telegram"]["enabled"] is False and h["checks"]["backup"]["enabled"] is False
    assert h["engine_id"] and h["engine_label"]


def test_engine_never_verified_is_not_green(calm):
    calm["checked_at"] = None
    h = health.collect(force=True)
    assert h["checks"]["engine"]["status"] == "unknown" and h["status"] == "unknown"


def test_a_seen_failure_stays_red(calm, monkeypatch):
    monkeypatch.setattr(health, "_systemctl_show_all", lambda names: {n: {"LoadState": "loaded", "ActiveState": "failed",
                                                                          "UnitFileState": "enabled"} for n in names})
    h = health.collect(force=True)
    down = next(i for i in h["issues"] if i["code"] == "service_down")
    assert health.mark_seen(down["id"])
    h = health.collect(force=True)
    assert all(i["seen"] for i in h["issues"] if i["id"] == down["id"])
    assert h["status"] == "error" and h["checks"]["services"]["status"] == "error"


def test_a_seen_disk_warning_that_turns_critical_comes_back(calm, monkeypatch):
    monkeypatch.setattr(health, "disk", lambda path=None: {"total": 100e9, "free": 5e9, "pct": 95.0})
    warn = next(i for i in health.collect(force=True)["issues"] if i["code"] == "disk_full")
    assert warn["level"] == "warn" and health.mark_seen(warn["id"])
    monkeypatch.setattr(health, "disk", lambda path=None: {"total": 100e9, "free": 2e9, "pct": 98.0})
    h = health.collect(force=True)
    err = next(i for i in h["issues"] if i["code"] == "disk_full")
    assert err["level"] == "error" and err["id"] != warn["id"] and err["seen"] is False
    assert h["checks"]["disk"]["status"] == "error" and h["status"] == "error"


def test_unreadable_measures_are_unknown(calm, monkeypatch):
    monkeypatch.setattr(health, "disk", lambda path=None: {"total": 0, "free": 0, "pct": 0.0})
    monkeypatch.setattr(health, "meminfo", lambda: {"total": 0, "avail": 0})
    h = health.collect(force=True)
    assert h["checks"]["disk"]["status"] == "unknown" and h["checks"]["memory"]["status"] == "unknown"
    assert h["status"] == "unknown"


def test_cpu_waiting_and_ram_follow_the_server_thresholds(calm, monkeypatch):
    monkeypatch.setattr(cpu, "felt_pressure", lambda cfg=None: {"avg10": cpu.WAITING_PCT + 1, "avg60": 0, "avg300": 0})
    monkeypatch.setattr(health, "meminfo", lambda: {"total": 8 << 30, "avail": (8 << 30) // 10})   # 90 % used, 800 MB free
    h = health.collect(force=True)
    assert h["checks"]["cpu"]["status"] == "warn" and h["cpu_waiting"] is True
    assert h["checks"]["memory"]["status"] == "ok"


@pytest.mark.parametrize("st,status,code", [
    ({"configured": True, "running": False, "poll_error": None}, "error", "telegram_down"),
    ({"configured": True, "running": True, "poll_error": "Telegram unreachable: x", "poll_error_code": "unreachable"},
     "warn", "telegram_poll"),
    ({"configured": True, "running": True, "poll_error": None, "last_poll_ok": 1.0, "last_poll_age": 900}, "warn",
     "telegram_poll"),
    ({"configured": True, "running": True, "poll_error": None, "last_poll_ok": 1.0, "last_poll_age": 5}, "ok", None),
])
def test_telegram_poller(calm, monkeypatch, st, status, code):
    monkeypatch.setattr(gateway, "status", lambda: st)
    h = health.collect(force=True)
    assert h["checks"]["telegram"]["status"] == status and h["checks"]["telegram"]["enabled"] is True
    assert ({i["code"] for i in h["issues"]} & {"telegram_down", "telegram_poll"}) == ({code} if code else set())
    assert h["status"] == status


def test_backup_check_when_configured(calm):
    config.update_config(backup={"repo": "acme/memory"})
    h = health.collect(force=True)
    assert h["checks"]["backup"] == {**h["checks"]["backup"], "status": "warn", "enabled": True}
