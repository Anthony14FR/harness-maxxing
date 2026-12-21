"""Built-in list prices of OpenAI's GPT models, for a turn its engine could not price (Settings -> Usage).

Codex prices its turns itself from OpenRouter's public catalogue (engines/codex.py `cost_of`): offline, or for a model
the catalogue does not list yet, the turn says no cost (cost_kind "none") and the Usage page counted its tokens at $0.
The runner then asks `estimate()` (sessions/runner.py): the same tokens at the prices below. On a ChatGPT plan that is
the value of the tokens at the API price (the "Subscription cost" block, like Claude's subscription), with an OpenAI
key it is the estimated real cost.

Source: OpenAI's API list prices as published in OpenRouter's catalogue (https://openrouter.ai/api/v1/models,
`openai/<model>`: prompt, completion, input_cache_read), read on 2026-12-21; the cached-input prices of gpt-5-mini,
gpt-5-nano, gpt-5.1-codex and gpt-5.1-codex-mini and the gpt-4.1 family from OpenAI's own model pages
(https://developers.openai.com/api/docs/models/<model>), which keep the exact rate OpenRouter rounds up. A dated
snapshot (`gpt-5.4-2026-03-05`) takes the price of its model. Long-context tiers are not applied: one result sums
several model calls, it never tells whether a call went past the tier's threshold (an estimate, maybe low). Dollars per MILLION tokens:
(input, output, cached input). Models with no published price (gpt-6.3-sol, gpt-6.3 on 2026-12-21) are left out:
no price is better than a guessed one.
"""
from __future__ import annotations

import math
import re

_DATED = re.compile(r"-\d{4}-\d{2}-\d{2}$")

SOURCE_DATE = "2026-12-21"



def applies(engine: str) -> bool:
    """Only an engine whose results carry the tokens of that turn alone (not a context size) is priced here: it says
    so itself (`LIST_PRICES = True` in its module), Harness never guesses it from its name."""
    try:
        from . import engines
        return bool(getattr(engines.module(engine), "LIST_PRICES", False))
    except Exception:  # noqa: BLE001 - an engine that cannot load is never priced
        return False

# model id (as Codex names it) -> (input, output, cached input) in $ per million tokens
OPENAI: dict[str, tuple[float, float, float]] = {
    "gpt-5": (1.25, 10, 0.125),
    "gpt-4.1": (2, 8, 0.5),
    "gpt-4.1-mini": (0.4, 1.6, 0.1),
    "gpt-4.1-nano": (0.1, 0.4, 0.025),
    "gpt-5-mini": (0.25, 2, 0.025),
    "gpt-5-nano": (0.05, 0.4, 0.005),
    "gpt-5.1": (1.25, 10, 0.125),
    "gpt-5.1-codex": (1.25, 10, 0.125),
    "gpt-5.1-codex-max": (1.25, 10, 0.125),
    "gpt-5.1-codex-mini": (0.25, 2, 0.025),
    "gpt-5.2": (1.75, 14, 0.175),
    "gpt-5.2-codex": (1.75, 14, 0.175),
    "gpt-5.3-codex": (1.75, 14, 0.175),
    "gpt-5.4": (2.5, 15, 0.25),
    "gpt-5.4-mini": (0.75, 4.5, 0.075),
    "gpt-5.4-nano": (0.2, 1.25, 0.02),
    "gpt-5.5": (5, 30, 0.5),
    "gpt-5.6-luna": (0.2, 1.2, 0.02),
    "gpt-5.6-sol": (5, 30, 0.5),
    "gpt-5.6-terra": (2, 12, 0.2),
    "gpt-6-astra": (10, 50, 1),
    "gpt-6-luna": (0.1, 0.5, 0.01),
    "gpt-6-sol": (2, 10, 0.2),
    "gpt-6.1-sol": (2, 10, 0.1),
    "gpt-6.1-terra": (1, 5, 0.05),
    "gpt-6.2-astra": (8, 40, 0.4),
    "gpt-6.2-sol": (2, 10, 0.1),
    "gpt-6.3-astra": (8, 40, 0.4),
}


def price(model: str) -> tuple[float, float, float] | None:
    """(input, output, cached input) $ per million tokens of a GPT model (`gpt-6.2-sol`, `openai/gpt-6.2-sol`,
    `openrouter/openai/gpt-6.2-sol`); None when it has no built-in price."""
    name = str(model or "").strip().lower()
    for prefix in ("openrouter/", "openai/"):
        name = name.removeprefix(prefix)
    return OPENAI.get(name) or OPENAI.get(_DATED.sub("", name))


def estimate(model: str, usage: dict | None) -> float:
    """The tokens of a turn (contract.usage: input = fresh input, cache_read, cache_write, output) at the built-in
    price of `model`; 0.0 when it has none. A cache write is billed as input (OpenAI has no separate price)."""
    p = price(model)
    if not p or not isinstance(usage, dict):
        return 0.0

    def n(k: str) -> int:
        try:
            v = int(usage.get(k) or 0)
        except (TypeError, ValueError, OverflowError):
            return 0
        return max(v, 0)
    try:
        usd = ((n("input") + n("cache_write")) * p[0] + n("output") * p[1] + n("cache_read") * p[2]) / 1e6
    except OverflowError:                       # a count past the float range (a damaged report): no price
        return 0.0
    return round(usd, 6) if math.isfinite(usd) else 0.0
