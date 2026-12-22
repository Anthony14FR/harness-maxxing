"""Cross-engine questions, provider balances, and exact usage filters."""
import json
import time
from concurrent.futures import ThreadPoolExecutor


from conftest import wait_for
from maxxing import approval_mcp, approvals, balances, config, feed, providers, stats, vault
from maxxing.sessions import store


def test_questions_are_not_permissions(client, mx, monkeypatch):
    monkeypatch.setattr(approvals, "_running", lambda sid: True)
    args = {"tool_name": "AskUserQuestion", "tool_kind": "ask_user",
            "input": {"questions": [{"question": "Which?", "multiSelect": True,
                                     "options": [{"label": "A"}, {"label": "B"}]},
                                    {"question": "Why?", "options": []}]}}
    ctx = {"folder": str(approvals.folder()), "session": "s1", "timeout": 5}
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(approval_mcp.ask, args, 0.01, ctx)
        card = wait_for(lambda: approvals.pending("s1"))[0]
        url = "/api/approvals/" + card["id"]
        assert card["kind"] == "question" and card["questions"][0]["multi"]
        for invalid in ({"decision": "allow"}, {"decision": "allow", "always": True},
                        {"decision": "answer", "answers": [{"choices": [1, 1]}, {"text": "test"}]},
                        {"decision": "answer", "answers": [{"choices": [True]}, {"text": "test"}]},
                        {"decision": "answer", "answers": [{"choices": [2]}, {"text": "test"}]}):
            assert client.post(url, json=invalid).status_code == 400
        body = {"decision": "answer", "answers": [{"choices": [0, 1]}, {"text": "Both"}]}
        assert client.post(url, json=body).status_code == 200
        assert future.result()["updatedInput"]["answers"] == {"Which?": "A, B", "Why?": "Both"}
        assert client.post(url, json=body).status_code == 409
        assert not approvals.pending("s1")


def test_feed_answer_keeps_duplicate_option_identity(mx, monkeypatch):
    posted = []
    monkeypatch.setattr(feed, "post", lambda *a, **kw: posted.append(kw))
    args = {"tool_name": "ask_user", "tool_kind": "ask_user", "input": {"question": "Pick", "options": ["A", "A"]}}
    ctx = {"folder": str(approvals.folder()), "session": "s2", "timeout": 5}
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(approval_mcp.ask, args, 0.01, ctx)
        rid = wait_for(lambda: approvals.pending("s2"))[0]["id"]
        approvals._feed_new(approvals.get(rid))
        assert [a["id"] for a in posted[0]["actions"]] == ["pick0", "pick1", "open"]
        approvals.feed_action(rid, "pick1", "telegram", {})
        assert future.result() == {"behavior": "answer", "choice": 1}


def test_qwen_answers_in_question_order(mx):
    from test_engine_maxxing_code import _answering
    from test_engines_acp_more import _run
    folder = mx["tmp"] / "questions"
    seen = _answering(folder, "answer", answers=[{"text": "Blue"}])
    _, call, _ = _run(mx, "qwen", "ASK me", question_context={"folder": str(folder), "session": "s", "timeout": 5})
    assert seen[0]["questions"][0]["prompt"] == "Which one?"
    assert call["answers"] == {"0": "Blue"} and call["question"]["optionId"] == "proceed_once"


def test_balance_reader_currency_and_invalid_values(monkeypatch):
    from io import BytesIO
    class Reader:
        def open(self, request, timeout):
            assert request.full_url == "https://api.deepseek.com/user/balance"
            return BytesIO(json.dumps({"balance_infos": [
                {"currency": "USD", "total_balance": "0", "granted_balance": "0"},
                {"currency": "CNY", "total_balance": "4.25", "topped_up_balance": "3"},
                {"currency": "USD", "total_balance": "NaN"}]}).encode())
    monkeypatch.setattr(balances.urllib.request, "build_opener", lambda *a: Reader())
    a, b = balances._read("deepseek", "fixture")
    assert a["amount"] == 0 and b["amount"] == 4.25 and b["paid"] == 3
    monkeypatch.setattr(providers, "openrouter_usage", lambda key: {"remaining": 3, "limit": 10})
    assert balances._read("openrouter", "fixture")[0]["scope"] == "key"


def test_alerts_rotation_backoff_and_settings(client, mx, monkeypatch):
    vault.put("MY_TEST_KEY", "fixture")
    cfg = config.update_config(providers={"deepseek": {"key": "MY_TEST_KEY"}})
    calls, posts = [], []
    def read(pid, key):
        calls.append(pid)
        return [{"amount": 4, "currency": "USD", "scope": "account"}]
    monkeypatch.setattr(balances, "_read", read)
    monkeypatch.setattr(balances, "_cache", {})
    monkeypatch.setattr(feed, "post", lambda *a, **kw: posts.append(a))
    row, = balances.readings(cfg, "deepseek")
    assert row["level"] == 1 and "fixture" not in json.dumps(row)
    balances.check()
    balances.check()
    assert len(calls) == len(posts) == 1
    for value, level in [(0, 2), (2, 1), (0, 2), (5, 0), (0, 2), (6, 0), (4, 1)]:
        balances._notify("deepseek", {**row, "level": level, "amount": value})
    assert [a[2] for a in posts] == ["warning", "error", "warning"]
    monkeypatch.setattr(balances, "_read", lambda *a: [])
    balances._cache["deepseek"]["retry"] = 0
    stale, = balances.readings(cfg, "deepseek")
    assert stale["stale"] and stale["level"] == 0
    payload = {"ref": row["ref"], "currency": "USD", "low": 0, "critical": 0}
    assert client.put("/api/providers/deepseek/alerts", json=payload).is_success
    assert balances.thresholds(config.load_config(), "deepseek", "USD") == {"low": 0, "critical": 0}
    vault.put("MY_TEST_KEY", "replacement")
    assert balances.readings(cfg, "deepseek") == []
    assert client.put("/api/providers/deepseek/alerts", json=payload).status_code == 409


def test_a_damaged_alert_state_does_not_stop_the_credit_alerts(mx, monkeypatch):
    vault.put("MY_TEST_KEY", "fixture")
    cfg = config.update_config(providers={"deepseek": {"key": "MY_TEST_KEY"}})
    monkeypatch.setattr(balances, "_read", lambda pid, key: [{"amount": 0.5, "currency": "USD", "scope": "account"}])
    monkeypatch.setattr(balances, "_cache", {})
    posts = []
    monkeypatch.setattr(feed, "post", lambda *a, **kw: posts.append(a))
    row, = balances.readings(cfg, "deepseek")
    (config.STATE / "balance-alerts.json").write_text(json.dumps({f"deepseek:{row['ref']}:USD": "1"}))
    balances.check()
    assert [a[2] for a in posts] == ["error"]


def test_joint_filters_and_exports(client, mx):
    m = store.new_meta("projects/acme/topics/blog", "Changing models")
    at = time.time() - 3 * 86400
    for i, count in enumerate([10, 20, 30]):
        store.add_usage(m, {"input": count, "cache_read": i}, i, at + i * 86400, "opencode" if i else "codex",
                        "deepseek" if i else "openai", {"model": "one" if i < 2 else "two",
                        "funding": "api", "key": f"KEY@{i}", "pricing": "estimated"})
    m.update(cost_usd=3, turns=3)
    store.create(m)
    params = dict(provider="deepseek", engine="opencode", key="KEY@1", model="one", funding="api", pricing="estimated")
    data = client.get("/api/stats/tokens", params=params).json()
    assert data["totals"]["total"] == 21 and data["totals"]["cache_read"] == 1
    assert data["billing"][0]["key"] == "KEY" and data["days"][0]["tokens"] == 21
    assert data["facets"]["key"] == ["KEY@0", "KEY@1", "KEY@2"]
    for group in ("projects", "topics", "sessions", "payers", "models", "engines"):
        rows = client.get("/api/stats/export", params={**params, "format": "json", "group": group}).json()["rows"]
        assert len(rows) == 1 and rows[0]["total"] == 21 and rows[0]["cost_usd"] == 1
    day = store.day_of(at + 2 * 86400)
    data = stats.tokens(since=day, until=day)
    assert data["totals"]["input"] == 30 and data["totals"]["cache_read"] == 2
    assert stats.tokens(filters={"key": "KEY@0", "provider": "deepseek"})["totals"]["total"] == 0
    assert stats.tokens()["totals"]["total"] == 63


def test_local_source_is_separate(mx):
    from maxxing import local_models_usage as local
    config.update_config(local_models_feature=True)
    local.record("model-a", ok=True, tokens_in=12, tokens_out=3, who="key:one")
    assert stats.compute()["totals"]["total"] == 0
    data = stats.compute(filters={"funding": "local", "model": "model-a"})
    assert data["totals"]["total"] == 15 and data["models"][0]["turns"] == 1 and not data["sessions"]


def test_mixed_history_is_not_assigned_to_the_new_key(mx):
    m = store.new_meta("", "Before and after")
    at = time.time()
    store.add_usage(m, {"input": 42}, 1, at, "opencode", "openrouter")
    store.add_usage(m, {"output": 8}, 2, at, "opencode", "deepseek",
                    {"model": "one", "key": "NEW@1", "funding": "api", "pricing": "reported"})
    m.update(cost_usd=3, turns=2)
    store.create(m)
    assert stats.compute(filters={"key": "NEW@1"})["totals"]["total"] == 8
    assert stats.compute(filters={"key": "unknown"})["totals"]["total"] == 42
    assert stats.compute()["totals"]["total"] == 50
    assert {r["id"]: r["total"] for r in stats.compute()["billing"]} == {"openrouter": 42, "deepseek": 8}


def test_key_rotation_keeps_different_revisions_and_metadata_edits_do_not(mx):
    vault.put("TEST_CONNECTION", "first")
    cfg = config.update_config(providers={"openrouter": {"key": "TEST_CONNECTION"}})
    def ref():
        return providers.billing_source(cfg, "opencode", "openrouter/example", False)[1]["key"]
    first = ref()
    vault.put("TEST_CONNECTION", note="Updated")
    assert ref() == first
    vault.put("TEST_CONNECTION", "second")
    assert ref() != first and "first" not in first and "second" not in ref()


def test_expired_question_and_wrong_decision(mx):
    import pytest
    approvals.folder().mkdir(exist_ok=True)
    rid = "1234567890abcdef"
    path = approvals.folder() / (rid + ".json")
    d = {"id": rid, "session": "s1", "tool": "test", "status": "pending", "expires": time.time() - 10}
    approval_mcp.write_atomic(path, d)
    with pytest.raises(approvals.ApprovalError) as error:
        approvals.decide(rid, "answer", answers=[{"text": "No"}])
    assert error.value.status == 400
    approval_mcp.write_atomic(path, {**d, "kind": "question", "questions": []})
    with pytest.raises(approvals.ApprovalError) as error:
        approvals.decide(rid, "answer", answers=[{"text": "No"}])
    assert error.value.status == 409


def test_a_damaged_usage_dimensions_counter_never_stops_a_turn_from_being_recorded(mx):
    at = time.time()
    day = store.day_of(at)
    dims = {"model": "one", "funding": "api"}
    for damaged in ([], {"k": None}, {"k": {"2020-01-01": 1}}, {"k": []},
                    {"k": {day: {"input": "abc", "cost": True, "turns": float("nan"), "output": float("inf")}}}):
        m = store.new_meta("", "Damaged")
        m["usage_dimensions"] = damaged
        store.add_usage(m, {"input": 5, "output": 2}, 0.5, at, "claude", "sub", dims)
        assert m["days"][day]["tokens"] == 7
        rows = [r for series in m["usage_dimensions"].values() for r in series.values()]
        new = [r for series in m["usage_dimensions"].values() for d, r in series.items() if d == day and r.get("input") == 5]
        assert new, damaged
        assert new[0]["output"] == 2 and new[0]["turns"] == 1 and new[0]["cost"] == 0.5
        assert all(isinstance(r, dict) for r in rows)
    # valid counters keep their sums and rounding, expired days still fold into the "" total
    m = store.new_meta("", "Valid")
    store.add_usage(m, {"input": 1}, 0.1, at, "claude", "sub", dims)
    store.add_usage(m, {"input": 2}, 0.2, at, "claude", "sub", dims)
    row = next(iter(m["usage_dimensions"].values()))[day]
    assert (row["input"], row["turns"], row["cost"]) == (3, 2, 0.3)
