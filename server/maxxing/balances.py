"""Credit readings shared by settings, the focused session and the alert watcher."""
from __future__ import annotations

import json
import logging
import math
import threading
import time
import urllib.request

from . import config, providers, vault

log = logging.getLogger("maxxing.balances")

SOURCES = ("deepseek", "openrouter")
_locks = {source: threading.Lock() for source in SOURCES}
_cache: dict[str, dict] = {}
_state_lock = config.ProcessLock("balance-alerts")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _amount(value) -> float | None:
    if isinstance(value, (str, float, int)) and not isinstance(value, bool):
        try:
            n = float(value)
            if math.isfinite(n):
                return n
        except (ValueError, OverflowError):
            pass
    return None


def _read(pid: str, key: str) -> list[dict]:
    if pid == "openrouter":
        q = providers.openrouter_usage(key)
        if q and q.get("remaining") is not None and (q.get("limit") or 0) > 0:
            return [{"scope": "key", "currency": "USD", "amount": q["remaining"], "limit": q["limit"]}]
        return []
    if pid != "deepseek":
        return []
    req = urllib.request.Request("https://api.deepseek.com/user/balance", headers={"Authorization": f"Bearer {key}"})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=6) as response:
        payload = json.loads(response.read(65536))
    rows = {}
    for item in payload.get("balance_infos") or []:
        unit = item.get("currency")
        n = _amount(item.get("total_balance"))
        if unit in ("USD", "CNY") and n is not None:
            rows[unit] = {"scope": "account", "currency": unit, "amount": n,
                          "granted": _amount(item.get("granted_balance")), "paid": _amount(item.get("topped_up_balance"))}
    return list(rows.values())


def thresholds(cfg: dict, pid: str, currency: str) -> dict:
    name = providers.chosen_key(cfg, pid)
    rules = cfg.get("balance_alerts")
    rule = rules.get(f"{pid}:{name}:{currency}") if isinstance(rules, dict) else None
    if isinstance(rule, dict):
        low, critical = _amount(rule.get("low")), _amount(rule.get("critical"))
        if low is not None and critical is not None and min(low, critical) >= 0:
            return {"low": low, "critical": critical}
    return {"low": 5.0, "critical": 1.0}


def readings(cfg: dict, pid: str) -> list[dict]:
    if pid not in SOURCES:
        return []
    with _locks[pid]:
        name = providers.chosen_key(cfg, pid)
        ref = vault.connection_ref(name)
        key = providers.key_value(cfg, pid)
        if not ref or not key:
            _cache.pop(pid, None)
            return []
        now = time.time()
        entry = _cache.get(pid, {})
        if entry.get("ref") != ref:
            entry = _cache[pid] = {"ref": ref, "rows": [], "at": 0}
        if now >= entry.get("retry", 0) or now < entry["at"]:
            try:
                rows = _read(pid, key)
            except Exception:  # no response or credential in error logs
                rows = []
            if rows:
                entry.update(rows=rows, at=now, delay=0, retry=now + 120)
            else:
                delay = min(1800, max(120, entry.get("delay", 0) * 2))
                entry.update(delay=delay, retry=now + delay)
        stale = bool(entry["delay"]) or now - entry["at"] > 300
        result = []
        for row in entry["rows"]:
            limits = thresholds(cfg, pid, row["currency"])
            level = 0
            if not stale:
                for i, threshold in enumerate((limits["low"], limits["critical"]), 1):
                    if threshold and row["amount"] < threshold:
                        level = i
            result.append({**row, **limits, "level": level, "at": entry["at"], "stale": stale, "ref": ref})
        return result


def _notify(pid: str, row: dict) -> None:
    from . import feed
    if row["stale"]:
        return
    path = config.STATE / "balance-alerts.json"
    unit = row["currency"]
    ident = f"{pid}:{row['ref']}:{unit}"
    with _state_lock:
        state = config.read_json(path, {})
        if not isinstance(state, dict):
            state = {}
        old = state.get(ident, 0)
        old = old if isinstance(old, int) and not isinstance(old, bool) else 0     # a damaged state: never said
        level = row["level"]
        if level > old:
            label = (providers.get(pid) or {})["label"]
            severity = "critically low" if level == 2 else "low"
            feed.post(f"{label} credits are {severity}", f"Check the remaining credits in {unit}.",
                      "error" if level == 2 else "warning", "system", f"/settings/usage#credits-{pid}",
                      actions=[{"id": "open", "label": "Open", "style": "link"}])
        else:
            rearm = row["low"] or row["critical"]
            if level or not old or (rearm and row["amount"] <= rearm):
                return
        state[ident] = level
        config.write_json(path, state)


def check() -> None:
    cfg = config.load_config()
    for pid in SOURCES:
        if not providers.connected(cfg, pid):
            continue
        units = ("USD",) if pid == "openrouter" else ("USD", "CNY")
        if not any(any(thresholds(cfg, pid, u).values()) for u in units):
            continue
        for row in readings(cfg, pid):
            if vault.connection_ref(providers.chosen_key(config.load_config(), pid)) == row["ref"]:
                try:
                    _notify(pid, row)
                except Exception:  # noqa: BLE001 - one alert that fails never stops the others
                    log.exception("balances: alert of %s", pid)
