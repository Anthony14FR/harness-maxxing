"""GPT (Codex) in Settings -> Usage: its turns in the totals and in the right payer block (ChatGPT plan / OpenAI key),
a built-in price when its catalogue has none, the ChatGPT plan's windows (/api/stats/plans) and their alert."""
from __future__ import annotations

import json
import time

import pytest

from maxxing import config, feed, model_prices, providers, stats, usage_alerts
from maxxing.engines import codex

from conftest import wait_idle
from test_engines import _openai, cx  # noqa: F401 - the fake Codex fixture


def _chatgpt(mode: dict | None = None) -> None:
    """Codex signed in to a ChatGPT plan (or, with `mode`, the auth.json given: an API key of its own)."""
    codex.codex_home().mkdir(parents=True, exist_ok=True)
    (codex.codex_home() / "auth.json").write_text(json.dumps(mode or {"auth_mode": "chatgpt", "tokens": {"refresh_token": "r"}}))
    codex._status.update(key=None, ok=False)
    config.update_config(engine="codex")


def _turn(client, topic, model: str) -> dict:
    s = client.post("/api/sessions", json={"path": topic, "message": "hi", "model": model}).json()
    done = wait_idle(client, s["id"])
    assert done["state"] == "idle", done
    return done


def _usage(client) -> dict:
    stats.invalidate()
    return client.get("/api/stats/tokens?force=1").json()


def test_a_codex_turn_on_a_chatgpt_plan_is_counted_as_the_subscription(client, topic, cx, mx):  # noqa: F811
    _chatgpt()
    _turn(client, topic, "gpt-6-luna")
    r = _usage(client)
    assert r["totals"]["total"] == 1230 and r["totals"]["turns"] == 1
    assert [e["engine"] for e in r["engines"]] == ["codex"]
    (row,) = r["billing"]
    assert row["id"] == "chatgpt" and row["kind"] == "subscription" and row["total"] == 1230
    assert row["cost_usd"] == pytest.approx(400 * 2e-6 + 800 * 2e-7 + 30 * 1e-5)     # the same tokens at the API price
    assert r["days"][-1]["tokens"] == 1230
    assert client.get("/api/stats/budget").json()["spent_today"] > 0


def test_a_codex_turn_on_an_openai_key_is_counted_as_the_key(client, topic, cx, mx):  # noqa: F811
    _openai()
    _turn(client, topic, "gpt-6-luna")
    (row,) = _usage(client)["billing"]
    assert row["id"] == "openai" and row["kind"] == "key" and not row["plan"] and row["key"] == "MY_OPENAI"


def test_codex_signed_in_with_its_own_api_key_is_never_the_chatgpt_plan(client, cx, mx):  # noqa: F811
    cfg = config.load_config()
    assert providers.billing(cfg, "codex", "") == "chatgpt"                 # nothing yet: its plan, to sign in to
    _chatgpt({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-own"})
    assert providers.billing(config.load_config(), "codex", "") == "openai"
    _chatgpt()
    assert providers.billing(config.load_config(), "codex", "") == "chatgpt"


def test_a_gpt_model_the_catalogue_does_not_list_gets_the_built_in_price(client, topic, cx, mx):  # noqa: F811
    _chatgpt()
    done = _turn(client, topic, "gpt-6.2-astra")                             # not in the (fake) catalogue
    want = model_prices.estimate("gpt-6.2-astra", {"input": 400, "cache_read": 800, "output": 30})
    assert want == pytest.approx((400 * 8 + 800 * 0.4 + 30 * 40) / 1e6)
    assert done["cost_usd"] == pytest.approx(want, abs=1e-4)
    (row,) = _usage(client)["billing"]
    assert row["id"] == "chatgpt" and row["cost_usd"] == pytest.approx(want)
    done = _turn(client, topic, "gpt-9-unpriced")                            # no price anywhere: tokens, $0
    assert done["cost_usd"] == 0
    assert _usage(client)["totals"]["total"] == 2460


def test_built_in_prices():
    assert model_prices.price("openrouter/openai/gpt-6.2-sol") == model_prices.price("gpt-6.2-sol") == (2, 10, 0.1)
    assert model_prices.price("gpt-unknown") is None and model_prices.estimate("gpt-unknown", {"input": 5}) == 0.0
    assert model_prices.estimate("gpt-5.5", {"input": "x", "output": -3, "cache_write": 1_000_000}) == 5.0
    assert model_prices.estimate("gpt-5.5", None) == 0.0


def test_the_chatgpt_plan_block(client, cx, mx):  # noqa: F811
    assert client.get("/api/stats/plans").json() == {"plans": []}             # not signed in: no block
    _chatgpt({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-own"})
    assert client.get("/api/stats/plans").json() == {"plans": []}             # an API key: no plan
    _chatgpt()
    (p,) = client.get("/api/stats/plans").json()["plans"]
    assert p["id"] == "chatgpt" and p["engine"] == "codex" and p["windows"] == [] and p["seen_at"] is None
    reset = time.time() + 3600
    codex.record_rate_limits({"primary": {"used_percent": 42.5, "window_minutes": 10080, "resets_at": reset},
                              "secondary": {"used_percent": 7, "window_minutes": 300, "resets_at": reset}, "plan_type": "pro"})
    (p,) = client.get("/api/stats/plans").json()["plans"]
    assert p["plan"] == "pro" and p["seen_at"]
    assert [(w["minutes"], w["pct"]) for w in p["windows"]] == [(300, 7.0), (10080, 42.5)]


def test_the_chatgpt_plan_alert_is_said_once_per_window(client, cx, mx):  # noqa: F811
    def said() -> list[dict]:
        return [e for e in feed.list_events(source="system")["events"] if "chatgpt plan" in e["title"].lower()]
    _chatgpt()
    reset = time.time() + 3600
    codex.record_rate_limits({"primary": {"used_percent": 85, "window_minutes": 43200, "resets_at": reset}, "plan_type": "go"})
    usage_alerts.subscription_plan_check("codex")
    usage_alerts.subscription_plan_check("codex")
    (ev,) = said()
    assert "30-day" in ev["title"] and "85 %" in ev["title"]
    config.update_config(plan_alert_pct=90)                                  # under the threshold: nothing more
    codex.record_rate_limits({"primary": {"used_percent": 88, "window_minutes": 300, "resets_at": reset}})
    usage_alerts.subscription_plan_check("codex")
    assert len(said()) == 1
    _chatgpt({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-own"})           # an API key: no plan to fill
    codex.record_rate_limits({"primary": {"used_percent": 99, "window_minutes": 300, "resets_at": reset}})
    usage_alerts.subscription_plan_check("codex")
    assert len(said()) == 1


def test_export_by_engine_and_by_payer(client, topic, cx, mx):  # noqa: F811
    _chatgpt()
    _turn(client, topic, "gpt-6-luna")
    stats.invalidate()
    r = client.get("/api/stats/export?group=payers&format=json").json()
    assert r["columns"] == ["id", "label", "kind", "plan", "total", "cost_usd", "sessions"]
    assert r["rows"][0]["id"] == "chatgpt" and r["rows"][0]["kind"] == "subscription" and r["rows"][0]["total"] == 1230
    csv = client.get("/api/stats/export?group=engines&format=csv").text.splitlines()
    assert csv[0] == "engine,label,total,cost_usd,sessions" and csv[1].startswith("codex,Codex,1230,")
