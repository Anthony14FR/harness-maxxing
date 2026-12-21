"""GPT (Codex) in Settings -> Usage: its turns in the totals and in the right payer block (ChatGPT plan / OpenAI key),
a built-in price when its catalogue has none, the ChatGPT plan's windows (/api/stats/plans) and their alert."""
from __future__ import annotations

import json
import re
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


def test_the_payer_follows_the_credential_not_a_login_check(client, cx, mx, monkeypatch):  # noqa: F811
    """A `codex login status` that times out never moves a turn to the other payer."""
    monkeypatch.setattr(codex, "signed_in", lambda: False)
    _chatgpt({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-own"})
    assert providers.billing(config.load_config(), "codex", "") == "openai"
    _openai()                                                                # + a vault key: Codex keeps its ChatGPT
    _chatgpt()                                                               # sign-in (the key reaches it only without)
    assert providers.billing(config.load_config(), "codex", "") == "chatgpt"
    from maxxing import health
    _chatgpt({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-own"})
    config.update_config(providers={})
    assert health.engine_usage("codex")["provider"] == "openai"              # the sidebar agrees


def test_a_turn_with_no_known_payer_is_never_given_to_the_current_engine(client, mx):
    from maxxing.sessions import store
    m = store.new_meta("projects/acme/topics/blog", "local then codex")
    store.add_usage(m, {"input": 10_000}, 0.0, time.time(), engine="opencode", via=store.UNKNOWN_PAYER)
    store.add_usage(m, {"input": 3_000}, 0.1, time.time(), engine="codex", via="openai")
    m["engine"], m["cost_usd"] = "codex", 0.1
    store.create(m)
    rows = {r["id"]: r for r in _usage(client)["billing"]}
    assert set(rows) == {"unknown", "openai"} and rows["unknown"]["kind"] == "" and rows["openai"]["total"] == 3000


def test_a_gpt_model_the_catalogue_does_not_list_gets_the_built_in_price(client, topic, cx, mx):  # noqa: F811
    _chatgpt()
    done = _turn(client, topic, "gpt-6.2-astra")                             # not in the (fake) catalogue
    want = model_prices.estimate("gpt-6.2-astra", {"input": 400, "cache_read": 800, "output": 30})
    assert want == pytest.approx((400 * 8 + 800 * 0.4 + 30 * 40) / 1e6)
    assert done["cost_usd"] == pytest.approx(want, abs=1e-4)
    (row,) = _usage(client)["billing"]
    assert row["id"] == "chatgpt" and row["cost_usd"] == pytest.approx(want)
    from maxxing.sessions import journal
    (res,) = [e for e in journal.read(done["id"], ("result",))]
    assert res["cost_kind"] == "estimated" and res["cost_usd"] == pytest.approx(want)   # the journal says it too
    done = _turn(client, topic, "gpt-9-unpriced")                            # no price anywhere: tokens, $0
    assert done["cost_usd"] == 0
    assert _usage(client)["totals"]["total"] == 2460


def test_only_engines_that_report_a_turns_own_tokens_get_the_list_price(mx):
    """Kimi and the other ACP engines report the size of the context as usage: never priced from it."""
    from maxxing import agent_cost
    from maxxing.sessions.runner import Attempt, Runner
    r = Runner.__new__(Runner)
    ev = {"type": "result", "cost_kind": "none", "model": "gpt-5.5", "usage": {"input": 100_000}}
    r.engine = "kimi"
    assert r._list_price(ev, Attempt()) == 0.0
    r.engine = "codex"
    assert r._list_price(ev, Attempt()) == pytest.approx(0.5)
    assert agent_cost.cost_of({"input": 100_000}, "gpt-5.5", "kimi") == 0.0


def test_built_in_prices():
    assert model_prices.price("openrouter/openai/gpt-6.2-sol") == model_prices.price("gpt-6.2-sol") == (2, 10, 0.1)
    assert model_prices.price("gpt-5.4-2026-03-05") == model_prices.price("gpt-5.4")              # a dated snapshot
    assert model_prices.price("openrouter/openai/gpt-4.1-mini") == (0.4, 1.6, 0.1)
    # cached input at OpenAI's exact rate ($ per million)
    assert [model_prices.price(m)[2] for m in ("gpt-5-nano", "gpt-5-mini", "gpt-5.1-codex", "gpt-5.1-codex-mini")] == \
        [0.005, 0.025, 0.125, 0.025]
    assert model_prices.estimate("gpt-5-nano", {"cache_read": 1_000_000}) == 0.005
    assert model_prices.estimate("gpt-5.5", {"input": 10**400}) == 0.0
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
    codex.mark_signed_out("401 Unauthorized")                                # refused: no card, no alert
    assert client.get("/api/stats/plans").json() == {"plans": []}
    _chatgpt()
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
    usage_alerts.subscription_plan_check("codex", since=time.time() + 60)    # a reading from before that turn
    assert said() == []
    usage_alerts.subscription_plan_check("codex")
    usage_alerts.subscription_plan_check("codex")
    (ev,) = said()
    assert "30-day" in ev["title"] and "85 %" in ev["title"]
    far = usage_alerts._resets(time.time() + 20 * 86400)                   # a month window: its date, not a weekday
    assert re.search(r"\w{3} \d{2} \w{3} \d{2}:\d{2}", far), far
    config.update_config(plan_alert_pct=90)                                  # under the threshold: nothing more
    codex.record_rate_limits({"primary": {"used_percent": 88, "window_minutes": 300, "resets_at": reset}})
    usage_alerts.subscription_plan_check("codex")
    assert len(said()) == 1
    _chatgpt({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-own"})           # an API key: no plan to fill
    codex.record_rate_limits({"primary": {"used_percent": 99, "window_minutes": 300, "resets_at": reset}})
    usage_alerts.subscription_plan_check("codex")
    assert len(said()) == 1


def test_a_plan_alert_that_could_not_be_written_is_said_next_time(client, cx, mx, monkeypatch):  # noqa: F811
    _chatgpt()
    codex.record_rate_limits({"primary": {"used_percent": 95, "window_minutes": 300, "resets_at": time.time() + 3600}})
    real = feed.post
    monkeypatch.setattr(feed, "post", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    usage_alerts.subscription_plan_check("codex")
    monkeypatch.setattr(feed, "post", real)
    usage_alerts.subscription_plan_check("codex")
    assert len([e for e in feed.list_events(source="system")["events"] if "chatgpt plan" in e["title"].lower()]) == 1


def test_export_by_engine_and_by_payer(client, topic, cx, mx):  # noqa: F811
    _chatgpt()
    _turn(client, topic, "gpt-6-luna")
    stats.invalidate()
    r = client.get("/api/stats/export?group=payers&format=json").json()
    assert r["columns"] == ["id", "label", "kind", "plan", "total", "cost_usd", "sessions"]
    assert r["rows"][0]["id"] == "chatgpt" and r["rows"][0]["kind"] == "subscription" and r["rows"][0]["total"] == 1230
    csv = client.get("/api/stats/export?group=engines&format=csv").text.splitlines()
    assert csv[0] == "engine,label,total,cost_usd,sessions" and csv[1].startswith("codex,Codex,1230,")
