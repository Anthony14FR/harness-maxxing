"""Settings -> Usage, a period: GET /api/stats/tokens?from=&to= (and the export)."""
from __future__ import annotations

from maxxing import stats
from maxxing.sessions import store


def _session(path: str, title: str, days: dict, tokens: dict, cost: float, turns: int, **extra) -> str:
    m = store.new_meta(path, title)
    m.update(days=days, tokens=tokens, tokens_v=store.TOKENS_V, cost_usd=cost, turns=turns, **extra)
    store.create(m)
    return m["id"]


def _seed():
    a = _session("projects/acme/topics/blog", "A",
                 {"2026-12-01": {"tokens": 300, "cost": 0.3}, "2026-12-05": {"tokens": 100, "cost": 0.1}},
                 {"input": 40, "output": 40, "cache_read": 300, "cache_write": 20}, 0.4, 4,
                 billing={"claude-sub": {"tokens": 400, "cost": 0.4}})
    b = _session("projects/shop/topics/web", "B", {"2026-11-20": {"tokens": 1000, "cost": 2.0}},
                 {"input": 500, "output": 500, "cache_read": 0, "cache_write": 0}, 2.0, 2)
    return a, b


def test_a_period_counts_only_its_days(client, mx):
    a, b = _seed()
    r = client.get("/api/stats/tokens?from=2026-12-05&to=2026-12-09").json()
    assert r["period"] == {"from": "2026-12-05", "to": "2026-12-09"} and r["today"]
    assert r["totals"]["total"] == 100 and abs(r["totals"]["cost_usd"] - 0.1) < 1e-9
    assert r["totals"]["sessions"] == 1 and r["totals"]["turns"] == 1               # 4 turns x 1/4 of the tokens
    assert r["totals"]["cache_read"] == 75 and r["totals"]["input"] == 10            # the session's own proportions
    assert [s["id"] for s in r["sessions"]] == [a] and [p["name"] for p in r["projects"]] == ["acme"]
    assert r["billing"][0]["total"] == 100 and abs(r["billing"][0]["cost_usd"] - 0.1) < 1e-9
    assert sum(e["total"] for e in r["engines"]) == 100
    assert [d["date"] for d in r["days"]] == ["2026-11-20", "2026-12-01", "2026-12-05"]   # the chart: every day
    one = client.get("/api/stats/tokens?from=2026-11-20&to=2026-11-20").json()
    assert one["totals"]["total"] == 1000 and [s["id"] for s in one["sessions"]] == [b]
    every = client.get("/api/stats/tokens").json()
    assert every["period"] is None and every["totals"]["total"] == 1400 and every["totals"]["sessions"] == 2
    empty = client.get("/api/stats/tokens?from=2025-01-01&to=2025-01-31").json()
    assert empty["totals"]["total"] == 0 and empty["sessions"] == []


def test_a_bad_period_is_refused(client, mx):
    for q in ("from=2026-12-05", "from=2026-12-09&to=2026-12-01", "from=2026-13-01&to=2026-13-02", "from=x&to=y",
              "from=20261201&to=20261202"):
        r = client.get(f"/api/stats/tokens?{q}")
        assert r.status_code == 400 and "bad_period" in r.text, q


def test_the_export_of_a_period(client, mx):
    _seed()
    csv = client.get("/api/stats/export?group=days&format=csv&from=2026-12-01&to=2026-12-31").text.splitlines()
    assert csv == ["date,tokens,cost_usd", "2026-12-01,300,0.3", "2026-12-05,100,0.1"]
    rows = client.get("/api/stats/export?group=sessions&format=json&from=2026-11-01&to=2026-11-30").json()["rows"]
    assert [r["title"] for r in rows] == ["B"]
    assert client.get("/api/stats/export?group=days&from=2026-12-05").status_code == 400


def test_each_period_is_cached_apart(client, mx):
    _seed()
    one = stats.tokens(since="2026-12-01", until="2026-12-01")
    assert stats.tokens(since="2026-12-01", until="2026-12-01") is one and stats.tokens() is not one
    for i in range(stats.PERIODS_KEPT + 2):
        stats.tokens(since=f"2026-10-{i + 1:02d}", until="2026-10-31")
    assert len(stats._cache_periods) == stats.PERIODS_KEPT
    stats.invalidate()
    assert stats.tokens(since="2026-12-01", until="2026-12-01") is not one


def test_an_old_period_keeps_its_days_in_the_chart_and_the_export(client, mx, monkeypatch):
    monkeypatch.setattr(store, "DAYS_KEPT", 2)
    _seed()
    _session("projects/acme/topics/news", "C", {"2026-12-10": {"tokens": 5, "cost": 0.0}},
             {"input": 5, "output": 0, "cache_read": 0, "cache_write": 0}, 0.0, 1)
    r = client.get("/api/stats/tokens?from=2026-11-20&to=2026-11-20").json()
    assert r["totals"]["total"] == 1000 and "2026-11-20" in [d["date"] for d in r["days"]]
    csv = client.get("/api/stats/export?group=days&format=csv&from=2026-11-20&to=2026-11-20").text.splitlines()
    assert csv == ["date,tokens,cost_usd", "2026-11-20,1000,2.0"]



def test_a_past_period_names_no_key(client, mx):
    import time

    from maxxing import config
    config.update_config(providers={"openrouter": {"key": "OR_NEW"}})
    today = store.day_of(time.time())
    _session("projects/acme/topics/blog", "A", {"2026-11-20": {"tokens": 10, "cost": 0.1}, today: {"tokens": 10, "cost": 0.1}},
             {"input": 20, "output": 0, "cache_read": 0, "cache_write": 0}, 0.2, 2, billing={"openrouter": {"tokens": 20, "cost": 0.2}})
    past = client.get("/api/stats/tokens?from=2026-11-20&to=2026-11-20").json()["billing"]
    assert past[0]["key"] == ""                                  # the key used then is not known: never today's name
    now = client.get(f"/api/stats/tokens?from={today}&to={today}").json()["billing"]
    assert now[0]["key"] == "OR_NEW"


def test_a_monthly_plan_is_not_counted_as_api_cost(client, mx):
    _session("projects/acme/topics/blog", "A", {"2026-12-01": {"tokens": 20, "cost": 0.2}},
             {"input": 20, "output": 0, "cache_read": 0, "cache_write": 0}, 0.2, 2,
             billing={"openrouter": {"tokens": 10, "cost": 0.1}, "opencode-go": {"tokens": 10, "cost": 0.1}})
    rows = {b["id"]: b for b in client.get("/api/stats/tokens?force=1").json()["billing"]}
    assert rows["opencode-go"]["plan"] is True and rows["openrouter"]["plan"] is False


def test_period_recovers_engine_before_switch_without_copying_new_model(mx):
    import json
    day = "2026-12-01"
    later = "2026-12-02"
    _session("", "Switch", {day: {"tokens": 42, "cost": 1}, later: {"tokens": 8, "cost": 2}},
             {"input": 50}, 3, 2, engine="codex",
             engine_usage={"claude-code": {"tokens": 42, "cost": 1}, "codex": {"tokens": 8, "cost": 2}},
             usage_dimensions={json.dumps({"engine": "codex", "model": "new"}):
                               {later: {"input": 8, "cost": 2, "turns": 1}}})
    data = stats.compute(since=day, until=day)
    assert [(r["engine"], r["total"], r["cost_usd"]) for r in data["engines"]] == [("claude-code", 42, 1)]
    assert data["models"][0]["model"] == "unknown"
    assert stats.compute(filters={"engine": "claude-code"})["totals"]["total"] == 42
    assert stats.compute(filters={"engine": "codex"})["totals"]["total"] == 8


def test_mixed_legacy_engines_are_not_guessed(mx):
    _session("", "Mixed", {}, {"input": 50}, 3, 2,
             engine_usage={"claude-code": {"tokens": 42, "cost": 1}, "codex": {"tokens": 8, "cost": 2}})
    assert stats.compute(filters={"engine": "unknown"})["totals"]["total"] == 50
def _cold(**kw):
    """The payload as if the process had just started: no parsed rows, no kept slice."""
    from maxxing.sessions import store as st
    stats._records_kept.clear(), stats._slices_kept.clear()
    stats._records_rows[0] = 0
    st._cache.clear()
    return stats.compute(**kw)


def _same(**kw):
    warm, cold = stats.compute(**kw), None
    cold = _cold(**kw)
    assert {**warm, "at": 0} == {**cold, "at": 0}, kw
    stats.compute(**kw)                                  # and the kept state is not changed by being used
    return warm


def test_what_is_kept_per_session_gives_the_numbers_of_a_cold_computation(mx):
    """Usage never rescans a session that did not change (a turn end, another filter or period): the payloads are
    those of a cold computation after every edit, a deletion, an archive, a filter, a period, a day boundary."""
    import time
    ids = []
    for i, (model, via) in enumerate([("opus", "claude"), ("gpt", "chatgpt"), ("qwen", "openrouter")]):
        m = store.new_meta(f"projects/p{i % 2}/topics/t{i}", f"S{i}")
        store.create(m)
        with store.edit(m["id"]) as cur:
            for j, when in enumerate((1_766_361_599.0, 1_766_361_601.0, 1_766_400_000.0)):   # around a midnight
                store.add_usage(cur, {"input": 100 + j, "output": 7 * j, "cache_read": 3}, 0.1234567 * (i + 1), when,
                                engine="claude-code", via=via,
                                dimensions={"model": model, "key": "k" if i == 2 else "", "funding": "subscription",
                                            "pricing": "plan"})
                cur["turns"] = cur.get("turns", 0) + 1
        ids.append(m["id"])
    ids.append(_session("projects/p0/topics/old", "legacy", {"2026-12-21": {"tokens": 50, "cost": 0.5}},
                        {"input": 25, "output": 25, "cache_read": 0, "cache_write": 0}, 0.5, 2))
    asks = [{}, {"filters": {"model": "opus"}}, {"filters": {"funding": "subscription", "key": "k"}},
            {"since": "2026-12-22", "until": "2026-12-23"}, {"since": "2026-12-21", "until": "2026-12-21"},
            {"since": "2026-12-22", "until": "2026-12-23", "filters": {"model": "gpt"}}, {"full": True}]
    for step in range(5):
        for kw in asks:
            _same(**kw)
        if step == 0:
            with store.edit(ids[0]) as cur:                # a turn ends in one session
                store.add_usage(cur, {"input": 9, "output": 9}, 0.01, time.time(), engine="claude-code", via="claude",
                                dimensions={"model": "opus", "key": "", "funding": "subscription", "pricing": "plan"})
        elif step == 1:
            with store.edit(ids[1]) as cur:                # a meta edited by hand
                cur["archived"], cur["title"] = True, "moved"
        elif step == 2:
            store.remove(ids[2])                           # a deleted session leaves no trace in the next payloads
            assert all(r["id"] != ids[2] for r in stats.compute(full=True)["sessions"])
        elif step == 3:
            with store.edit(ids[3]) as cur:
                cur["days"]["2026-12-21"]["tokens"] = 80
    assert all(k[0] != ids[2] for k in stats._slices_kept) and ids[2] not in stats._records_kept


def test_what_is_kept_per_session_is_bounded(mx, monkeypatch):
    monkeypatch.setattr(stats, "_SLICES_MAX", 3)
    monkeypatch.setattr(stats, "_RECORDS_MAX", 4)
    for i in range(6):
        m = store.new_meta(f"projects/p/topics/t{i}", f"S{i}")
        store.create(m)
        with store.edit(m["id"]) as cur:
            for j in range(3):
                store.add_usage(cur, {"input": 1}, 0.1, 1_766_361_599.0 + j * 86400, engine="claude-code", via="claude",
                                dimensions={"model": "m", "key": "", "funding": "subscription", "pricing": "plan"})
    _same()
    _same(filters={"model": "m"})
    assert len(stats._slices_kept) <= 3 and stats._records_rows[0] <= 4 and sum(v[2] for v in stats._records_kept.values()) == stats._records_rows[0]


def test_a_turn_end_rescans_only_the_session_that_ran_and_a_filter_does_not_parse_again(mx, monkeypatch):
    ids = []
    for i in range(4):
        m = store.new_meta(f"projects/p/topics/t{i}", f"S{i}")
        store.create(m)
        with store.edit(m["id"]) as cur:
            store.add_usage(cur, {"input": 5}, 0.1, 1_766_361_599.0, engine="claude-code", via="claude",
                            dimensions={"model": f"m{i % 2}", "key": "", "funding": "subscription", "pricing": "plan"})
        ids.append(m["id"])
    sliced, parsed = [], []
    real_slice, real_loads = stats._slice_of, stats.json.loads
    monkeypatch.setattr(stats, "_slice_of", lambda m, *a: sliced.append(m["id"]) or real_slice(m, *a))
    monkeypatch.setattr(stats.json, "loads", lambda raw, *a, **k: (parsed.append(raw) if str(raw).startswith('{"engine"') else None) or real_loads(raw, *a, **k))
    stats.compute()
    assert len(sliced) == 4
    sliced.clear(), parsed.clear()
    stats.compute()
    assert not sliced and not parsed                           # nothing changed: nothing read again
    with store.edit(ids[1]) as cur:                            # a turn ends in one session
        store.add_usage(cur, {"input": 1}, 0.1, 1_766_361_600.0, engine="claude-code", via="claude",
                        dimensions={"model": "m1", "key": "", "funding": "subscription", "pricing": "plan"})
    stats.compute()
    assert sliced == [ids[1]] and len(parsed) == 1
    sliced.clear(), parsed.clear()
    stats.compute(filters={"model": "m0"})                     # another filter: sliced again, never parsed again
    assert len(sliced) == 4 and not parsed
