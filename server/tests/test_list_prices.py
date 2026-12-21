"""List prices from public catalogues: a router listed at "-1" (no fixed price) is an unknown model, never a negative
cost, and one odd entry never throws the other prices away."""
from __future__ import annotations

import json
import time
import urllib.request

import pytest

from maxxing.engines import codex, pricelist

CATALOGUE = {"data": [
    {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
    {"id": "openai/gpt-6.2-sol", "pricing": {"prompt": "0.000004", "completion": "0.00002"}},
]}
USAGE = {"input": 1000, "output": 1000}


def _catalogue(mx) -> str:
    f = mx["tmp"] / "catalogue.json"
    f.write_text(json.dumps(CATALOGUE))
    return f.as_uri()


def test_a_router_without_a_fixed_price_costs_nothing_in_the_list_prices(mx, monkeypatch):
    monkeypatch.setattr(pricelist, "URL", _catalogue(mx))
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    assert "openrouter/auto" not in pricelist.table()
    assert pricelist.cost_of("openrouter/openrouter/auto", USAGE) == 0.0
    assert pricelist.cost_of("openrouter/openai/gpt-6.2-sol", USAGE) == 0.024


def test_a_router_without_a_fixed_price_costs_nothing_in_codex_prices(mx, monkeypatch):
    monkeypatch.setattr(codex, "PRICES_URL", _catalogue(mx))
    monkeypatch.setattr(codex, "_prices_mem", {"at": 0.0, "models": None})
    monkeypatch.setattr(codex, "_prices_failed", {"at": 0.0})
    assert "openrouter/auto" not in codex.prices()
    assert codex.cost_of("openrouter/openrouter/auto", USAGE) == 0.0
    assert codex.cost_of("gpt-6.2-sol", USAGE) == 0.024


ODD = {"data": ["openrouter/x", {"id": "odd/free", "pricing": "free"}, {"id": "odd/none", "pricing": None},
                {"id": "openai/gpt-6.2-sol", "pricing": {"prompt": "0.000004", "completion": "0.00002"}}]}


def _odd(mx) -> str:
    f = mx["tmp"] / "odd.json"
    f.write_text(json.dumps(ODD))
    return f.as_uri()


def test_an_odd_catalogue_entry_leaves_the_other_list_prices(mx, monkeypatch):
    """One entry that is not an object, or whose pricing is a word, used to throw the whole list away (no estimate
    for any model until the next try)."""
    monkeypatch.setattr(pricelist, "URL", _odd(mx))
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    assert list(pricelist.table()) == ["openai/gpt-6.2-sol"]
    assert pricelist.cost_of("openrouter/openai/gpt-6.2-sol", USAGE) == 0.024


def test_an_odd_catalogue_entry_leaves_the_other_codex_prices(mx, monkeypatch):
    """Codex prices raised on such an entry, so the cost of a Codex turn could not be computed at all."""
    monkeypatch.setattr(codex, "PRICES_URL", _odd(mx))
    monkeypatch.setattr(codex, "_prices_mem", {"at": 0.0, "models": None})
    monkeypatch.setattr(codex, "_prices_failed", {"at": 0.0})
    assert list(codex.prices()) == ["openai/gpt-6.2-sol"]
    assert codex.cost_of("gpt-6.2-sol", USAGE) == 0.024


def test_a_codex_catalogue_whose_data_is_not_a_list_is_no_list(mx, monkeypatch):
    f = mx["tmp"] / "notalist.json"
    f.write_text(json.dumps({"data": {"openai/gpt-6.2-sol": 1}}))
    monkeypatch.setattr(codex, "PRICES_URL", f.as_uri())
    monkeypatch.setattr(codex, "_prices_mem", {"at": 0.0, "models": None})
    monkeypatch.setattr(codex, "_prices_failed", {"at": 0.0})
    assert codex.prices() == {}
    assert codex._prices_failed["at"] > 0                      # noqa: SLF001 - not asked again on every event


def test_a_budget_is_refused_on_a_model_without_a_list_price(mx, monkeypatch):
    """An engine that estimates its cost from the list prices counted 0 dollars for a model the catalogue does not
    have, so an agent's budget never stopped it: the budget is refused for that model, as on Codex."""
    from maxxing import engines
    monkeypatch.setattr(pricelist, "URL", _catalogue(mx))
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    for eid in ("qwen", "grok", "vibe", "copilot", "deepseek-harness"):
        why = engines.unsupported(eid, agent=True, budget=True, model="openrouter/x/unpriced")
        assert "cannot put a price" in why, eid
        assert engines.unsupported(eid, agent=True, budget=True, model="openrouter/openai/gpt-6.2-sol") == "", eid
    assert "cannot put a price" in engines.unsupported("antigravity", agent=True, budget=True, model="gemini/x-9")


def test_a_cheap_codex_model_still_has_a_price_for_a_budget(mx, monkeypatch):
    """At $0.10 and $0.20 a million tokens, one token each way rounded to 0 dollars: the model passed for one
    without a list price and an agent's budget was refused on it."""
    monkeypatch.setattr(codex, "_prices_mem", {"at": 1e18, "models": {"openai/gpt-cheap": {
        "prompt": 1e-7, "completion": 2e-7, "cache_read": 1e-8}}})
    monkeypatch.setattr(codex, "subscription_signed_in", lambda: False)
    assert codex.Driver().can_price("gpt-cheap")


def test_an_empty_codex_catalogue_keeps_the_last_prices(mx, monkeypatch):
    """A catalogue that answered `{"data": []}` replaced the prices kept with nothing, for a day."""
    old = {"openai/gpt-6.2-sol": {"prompt": 4e-6, "completion": 2e-5, "cache_read": 4e-6}}
    f = codex.home() / "prices.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": 1.0, "models": old}))                 # out of date: fetched again
    empty = mx["tmp"] / "empty.json"
    empty.write_text(json.dumps({"data": []}))
    monkeypatch.setattr(codex, "PRICES_URL", empty.as_uri())
    monkeypatch.setattr(codex, "_prices_mem", {"at": 0.0, "models": None})
    monkeypatch.setattr(codex, "_prices_failed", {"at": 0.0})
    assert codex.prices() == old
    assert json.loads(f.read_text())["models"] == old


BROKEN = ['{"at": "x", "models": {}}', '{"at": 9e18, "models": ["a"]}', '{"at": [1], "providers": ["mistral"]}',
          '[1, 2]', '']


@pytest.mark.parametrize("content", BROKEN)
def test_a_broken_kept_price_file_is_no_list_not_an_error(mx, monkeypatch, content):
    """A prices.json / direct.json written by hand or by another version (a date that is not a number, a list that is
    not an object) made every cost throw instead of being unknown."""
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    monkeypatch.setattr(pricelist, "_dmem", {"at": 0.0, "providers": None, "failed": 0.0})
    f = pricelist._file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)
    f.with_name("direct.json").write_text(content.replace('"models"', '"providers"'))

    def offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(urllib.request, "urlopen", offline)
    assert pricelist.cost("x/y", USAGE) == 0.0
    assert pricelist.cost_of("openrouter/x/y", USAGE) == 0.0
    assert pricelist.cost_of("mistral/mistral-large", USAGE) == 0.0


@pytest.mark.parametrize("row", ["bad", {"prompt": 1}, {"prompt": "x", "completion": 1, "cache_read": 1}, None, [1]])
def test_a_hand_edited_price_row_costs_nothing_not_an_error(mx, monkeypatch, row):
    """A fresh prices.json with one row that is not prices (edited by hand, damaged) made the cost of a turn throw
    (TypeError, KeyError) instead of being unknown; the other rows keep their price."""
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    f = pricelist._file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": time.time(), "models": {"m": row, "ok": {"prompt": 1, "completion": 2, "cache_read": 1}}}))
    assert pricelist.cost("m", USAGE) == 0.0
    assert pricelist.cost("ok", {"input": 1, "output": 1}) == 3.0


def test_a_failed_fetch_keeps_a_fresh_list_written_meanwhile(mx, monkeypatch):
    """A fetch that failed wrote back the old list read before it, over the fresh one another process wrote while this
    one waited: every process stayed on the old prices."""
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    f = pricelist._file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": 1.0, "models": {"old/m": {"prompt": 1, "completion": 1, "cache_read": 1}}}))
    new = {"new/m": {"prompt": 2e-6, "completion": 2e-6, "cache_read": 2e-6}}

    def another_process_then_timeout(*a, **k):
        f.write_text(json.dumps({"at": time.time(), "models": new}))
        raise OSError("timeout")
    monkeypatch.setattr(urllib.request, "urlopen", another_process_then_timeout)
    assert pricelist.table() == new
    assert json.loads(f.read_text())["models"] == new


@pytest.mark.parametrize("row", ["bad", {"prompt": 1}, {"prompt": "abc", "completion": 1, "cache_read": 1},
                                 {"prompt": None, "completion": 1, "cache_read": 1}, None, [1]])
def test_a_damaged_price_row_costs_nothing_for_the_engines_that_estimate_it(mx, monkeypatch, row):
    """cost_of / price_of (grok, qwen, vibe, deepseek, agent costs) used a damaged row as is and threw
    (TypeError, KeyError) instead of counting an unknown model."""
    import importlib
    monkeypatch.setattr(pricelist, "_mem", {"at": time.time(), "models": {"x-ai/grok-4": row}, "failed": 0.0})
    assert pricelist.price_of("openrouter/x-ai/grok-4") == {}
    assert pricelist.cost_of("openrouter/x-ai/grok-4", USAGE) == 0.0
    for eng in ("grok", "qwen", "vibe"):
        assert importlib.import_module(f"maxxing.engines.{eng}").Driver().estimate_cost("openrouter/x-ai/grok-4", USAGE) == 0.0
    monkeypatch.setitem(pricelist._mem, "models", {"x-ai/grok-4": {"prompt": 1, "completion": 2, "cache_read": 1}})
    assert pricelist.cost_of("openrouter/x-ai/grok-4", {"input": 1, "output": 1}) == 3.0


@pytest.mark.parametrize("bad", ["NaN", "inf", "-inf", 1e400, -3, True])
def test_a_price_that_is_not_a_finite_positive_number_costs_nothing(mx, monkeypatch, bad):
    """A price row of NaN, inf or a negative price (catalogue, hand-edited prices.json) made a NaN or negative cost:
    `cost >= budget` was then never true and the agent's budget no longer stopped the turn."""
    import math
    row = {"prompt": bad, "completion": 0, "cache_read": 0}
    assert pricelist._prices(row) == {}
    assert math.isfinite(pricelist._priced(row, USAGE)) and pricelist._priced(row, USAGE) == 0.0
    monkeypatch.setattr(pricelist, "_mem", {"at": time.time(), "models": {"x/y": row}, "failed": 0.0})
    assert pricelist.cost_of("openrouter/x/y", USAGE) == 0.0


def test_a_catalogue_price_of_nan_or_inf_is_left_out(mx, monkeypatch):
    f = mx["tmp"] / "catalogue-nan.json"
    f.write_text('{"data": [{"id": "a/nan", "pricing": {"prompt": "NaN", "completion": "0"}},'
                 ' {"id": "a/inf", "pricing": {"prompt": "0", "completion": "inf"}},'
                 ' {"id": "a/ok", "pricing": {"prompt": "0.000004", "completion": "0.00002"}}]}')
    monkeypatch.setattr(pricelist, "URL", f.as_uri())
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    assert set(pricelist.table()) == {"a/ok"}


def test_a_turn_whose_cost_is_not_a_number_stops_at_its_budget():
    """A NaN cost (an inf price times 0 tokens) never reached `cost >= budget`: the turn ran without a ceiling."""
    from maxxing.engines import helper
    stops = []
    turn = helper.Turn.__new__(helper.Turn)
    turn.budget, turn.over_budget, turn.cost = 0.5, False, 0.0
    turn.interrupt = lambda: stops.append(1)
    turn.spend(float("inf") * 0)
    assert turn.over_budget and stops == [1] and turn.cost == 0.0


def test_negative_token_counts_never_lower_the_cost_of_a_turn(mx, monkeypatch):
    """A negative token count (an engine's usage line, accumulated with `+=`) made a negative cost: 10M input tokens
    at 40 $ cancelled by -10M output tokens, and `cost >= budget` was never true."""
    from maxxing.engines import contract, helper
    assert contract.usage(input=-5, output=-1, cache_read=-2, cache_write=-3) == {
        "input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    row = {"prompt": "0.000004", "completion": "0.00002", "cache_read": "0.000001"}
    usage = {"input": 10_000_000, "output": -10_000_000, "cache_read": -1, "cache_write": -1}
    assert pricelist._priced(row, usage) == pricelist._priced(row, {"input": 10_000_000}) == 40.0
    monkeypatch.setattr(pricelist, "_mem", {"at": time.time(), "models": {"openai/gpt-x": row}, "failed": 0.0})
    cost = pricelist.cost_of("openrouter/openai/gpt-x", usage)
    assert cost == 40.0
    stops = []
    turn = helper.Turn.__new__(helper.Turn)
    turn.budget, turn.over_budget, turn.cost = 1.0, False, 0.0
    turn.interrupt = lambda: stops.append(1)
    turn.spend(cost)
    assert turn.over_budget and stops == [1]


@pytest.mark.parametrize("bad", ["NaN", "Infinity", True, "1e400"])
def test_a_codex_price_of_nan_or_inf_is_left_out(mx, monkeypatch, bad):
    """Codex's own copy of the catalogue (and its prices.json) kept a NaN / inf price: the cost of a turn and the
    estimate of an agent's unbilled tokens were NaN or inf, and the budget never stopped the turn."""
    import math

    from maxxing import agent_cost
    f = mx["tmp"] / "catalogue-codex-bad.json"
    f.write_text(json.dumps({"data": [{"id": "openai/gpt-bad", "pricing": {"prompt": bad, "completion": "0.00002"}},
                                      {"id": "openai/gpt-6.2-sol", "pricing": {"prompt": "0.000004", "completion": "0.00002"}}]}))
    monkeypatch.setattr(codex, "PRICES_URL", f.as_uri())
    monkeypatch.setattr(codex, "_prices_mem", {"at": 0.0, "models": None})
    monkeypatch.setattr(codex, "_prices_failed", {"at": 0.0})
    assert set(codex.prices()) == {"openai/gpt-6.2-sol"}
    assert codex.cost_of("gpt-bad", USAGE) == 0.0
    assert math.isfinite(agent_cost.cost_of(USAGE, "gpt-bad", "codex"))
    assert codex.cost_of("gpt-6.2-sol", USAGE) == 0.024
    # the same row in a fresh prices.json (edited by hand, written by an older version): left out too
    kept = {"openai/gpt-bad": {"prompt": bad, "completion": 2e-5, "cache_read": 4e-6},
            "openai/gpt-6.2-sol": {"prompt": 4e-6, "completion": 2e-5, "cache_read": 4e-6}}
    (codex.home() / "prices.json").write_text(json.dumps({"at": time.time(), "models": kept}))
    monkeypatch.setattr(codex, "_prices_mem", {"at": 0.0, "models": None})
    assert set(codex.prices()) == {"openai/gpt-6.2-sol"}
    assert codex.cost_of("gpt-bad", USAGE) == 0.0
    assert math.isfinite(agent_cost.cost_of(USAGE, "gpt-bad", "codex"))


def test_a_claude_model_newer_than_the_table_takes_the_catalogue_price(mx, monkeypatch):
    """Opus 5.6 came out after the release: it was counted at the price of the last row."""
    from maxxing.engines import claude_code
    monkeypatch.setattr(pricelist, "_mem", {"at": 0.0, "models": None, "failed": 0.0})
    monkeypatch.setattr(pricelist, "URL", "http://127.0.0.1:9/never")             # pricing a turn never fetches
    assert claude_code.price("claude-opus-9-1") == claude_code.PRICES[-1][1]       # no list kept: its family's row
    row = {"prompt": 3e-6, "completion": 1.5e-5, "cache_read": 1.5e-7, "cache_write": 3.75e-6}
    f = pricelist._file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": 1.0, "models": {                                # an old list is still a price
        "anthropic/claude-opus-9.1": row, "anthropic/claude-sonnet-9": row, "anthropic/claude-opus-5.5": row,
        "anthropic/claude-haiku-9": {**row, "prompt": 0, "completion": 0}, "anthropic/claude-fable-9": "free"}}))
    listed = (3.0, 15.0, 0.15, 3.75)
    for model in ("claude-opus-9-1", "claude-opus-9-1-20270101", "claude-opus-9-1[1m]", "us.anthropic.claude-opus-9-1:0",
                  "claude-sonnet-9", "claude-sonnet-9-20270101"):
        assert claude_code.price(model) == listed, model
    assert claude_code.price("claude-opus-5-5") == (4.0, 20.0, 0.2, 5.0)            # a row of its own wins
    assert claude_code.price("claude-haiku-9") == (1.0, 5.0, 0.1, 1.25)             # free or damaged: the family's
    assert claude_code.price("claude-fable-9") == (10.0, 50.0, 1.0, 12.5)
    assert claude_code.price("opus") == claude_code.price("") == claude_code.PRICES[-1][1]


def test_the_prices_of_the_claude_5_6_models():
    """platform.claude.com pricing, read on 2026-12-21: those of the 5.5."""
    from maxxing.engines import claude_code
    assert claude_code.price("claude-opus-5-6") == (4.0, 20.0, 0.2, 5.0)
    assert claude_code.price("claude-sonnet-5-6") == (2.0, 10.0, 0.1, 2.5)
