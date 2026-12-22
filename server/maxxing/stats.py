"""Token and cost statistics over the sessions (Settings -> Usage). See docs/dev/API.md#stats.

Every turn adds its usage to the session meta (`tokens`, `days`: sessions/store.add_usage). Sessions
created before those counters existed are backfilled once from their log (the raw Claude `result`
lines), then kept current by the runner. A running session is never backfilled (its last result
would be counted twice): it is counted from its log without saving, until it is idle.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time

from .sessions import journal, store

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None, "inflight": None}
_cache_full: dict = {"at": 0.0, "data": None, "inflight": None}    # every session (the export), same rules
CACHE_S = 20.0
FORCE_MIN_S = 3.0          # a forced refresh younger than this returns the cache
COMPUTE_WAIT_S = 120.0     # a call sharing a running computation waits at most this long
AGENT_DAYS = 30            # days of an agent's own history in the payload


def _scan_log(sid: str, days: dict | None = None) -> dict:
    """The token counters of a session from its log; `days` (optional) gets the tokens of each day too."""
    tk = store.empty_tokens()
    for ev in journal.read(sid, ("result",)):           # old raw lines and v2 events alike
        u = ev.get("usage")
        if isinstance(u, dict):
            for k, _ in store.TOKEN_KEYS:
                tk[k] += _int(u.get(k))
            if days is not None and _finite(ev.get("at")):
                try:
                    day = store.day_of(ev["at"])
                except (OverflowError, ValueError, OSError):    # a date out of range (damaged log): no day for it
                    continue
                days[day] = days.get(day, 0) + sum(_int(u.get(k)) for k, _ in store.TOKEN_KEYS)
    return tk


def _int(v) -> int:
    """A counter from a meta or a log; anything that is not a number (hand edit, other tool) counts as 0."""
    try:
        return int(v or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _float(v) -> float:
    try:
        f = float(v or 0)
    except (TypeError, ValueError, OverflowError):      # OverflowError: an integer too big for a float
        return 0.0
    return f if math.isfinite(f) else 0.0


def _text(v) -> str:
    """A string of a meta that JSON can carry: a lone surrogate (hand edit) would break the encoding of the answer."""
    return v.encode("utf-8", "replace").decode() if isinstance(v, str) else ""


def _tokens(sid: str, m: dict) -> dict:
    if isinstance(m.get("tokens"), dict) and (_int(m.get("tokens_v")) >= store.TOKENS_V or m.get("state") == "running"):
        return {k: _int(m["tokens"].get(k)) for k, _ in store.TOKEN_KEYS}
    if isinstance(m.get("tokens"), dict):              # counted before every result of a turn was: its log once
        return _recount(sid, m)
    turns = _int(m.get("turns"))
    tk = _scan_log(sid)
    if m.get("state") != "running":
        try:
            with store.edit(sid) as cur:
                # A turn that ran during the scan may be missing from `tk`: keep it unsaved, rescan next time.
                if (not isinstance(cur.get("tokens"), dict) and cur.get("state") != "running"
                        and _int(cur.get("turns")) == turns):
                    cur["tokens"], cur["tokens_v"] = tk, store.TOKENS_V
        except (KeyError, OSError):
            pass
    return tk


def _recount(sid: str, m: dict) -> dict:
    """The counters of a session from before TOKENS_V, taken again from its log (each key: the larger of the two,
    a log cut by the maintenance never lowers them). Saved with `tokens_v` unless a turn ran meanwhile."""
    old = {k: _int(m["tokens"].get(k)) for k, _ in store.TOKEN_KEYS}
    per_day: dict[str, int] = {}
    log = _scan_log(sid, per_day)
    tk = {k: max(old[k], log[k]) for k in old}
    turns = _int(m.get("turns"))
    try:
        with store.edit(sid) as cur:
            if cur.get("state") != "running" and _int(cur.get("turns")) == turns:
                cur["tokens"], cur["tokens_v"] = tk, store.TOKENS_V
                # each day kept only the last result of a steered turn too: the larger of the two, as above
                days = cur.get("days") if isinstance(cur.get("days"), dict) else {}
                for day, n in per_day.items():
                    d = days.get(day) if isinstance(days.get(day), dict) else None
                    if d is not None and n > _int(d.get("tokens")):
                        days[day] = {**d, "tokens": n}
                if days:
                    cur["days"] = m["days"] = days     # this payload reads them from `m`
    except Exception:  # noqa: BLE001 - a meta that cannot be written again (hand edit): counted again next time
        pass
    return tk


def _finite(v) -> bool:
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:                               # an integer too big for a float
        return False


def _when(v):
    """A date of a meta (Unix seconds or ISO text); anything else (NaN, a list...) would break the JSON answer."""
    return _text(v) if isinstance(v, str) else v if _finite(v) else None


def _project_of(path: str) -> str:
    parts = (path or "").split("/")
    return parts[1] if len(parts) >= 2 and parts[0] == "projects" else ""


def _where_label(path: str) -> dict:
    """{label, agent} of a "topics" row: "acme / blog", or "acme / blog / Writer" + agent "Writer" for an agent folder."""
    from . import agents
    p = agents.parse(path)
    if p:
        try:
            name = (agents.load(path)["name"] if agents.exists(path) else "") or p[2]
        except Exception:  # noqa: BLE001 - a broken agent.json never breaks the stats
            name = p[2]
        return {"label": f"{p[0]} / {p[1]} / {name}", "agent": name}
    rel = (path or "").removeprefix("projects/").replace("/topics/", " / ")
    return {"label": rel, "agent": None}


def _add(acc: dict, tk: dict, cost: float, turns: int) -> None:
    for k in tk:
        acc[k] = acc.get(k, 0) + tk[k]
    acc["total"] = acc.get("total", 0) + sum(tk.values())
    acc["cost_usd"] = round(acc.get("cost_usd", 0.0) + cost, 6)
    acc["turns"] = acc.get("turns", 0) + turns
    acc["sessions"] = acc.get("sessions", 0) + 1


def _engine_parts(m: dict, total: int, cost: float) -> dict[str, tuple[int, float]]:
    """What each engine used (meta `engine_usage`, written per turn); what was used before it existed is the
    session's own engine (Claude Code for every session older than Engines)."""
    from . import engines
    eu = m.get("engine_usage") if isinstance(m.get("engine_usage"), dict) else {}
    parts = {str(k): (_int(v.get("tokens")), _float(v.get("cost"))) for k, v in eu.items() if isinstance(v, dict)}
    rest = (total - sum(t for t, _ in parts.values()), cost - sum(c for _, c in parts.values()))
    own = _text(m.get("engine")) or engines.DEFAULT
    if rest[0] > 0 or rest[1] > 1e-9:
        t, c = parts.get(own, (0, 0.0))
        parts[own] = (t + max(rest[0], 0), c + max(rest[1], 0.0))
    return parts


def _by_engine(acc: dict, m: dict, total: int, cost: float, st: float = 1.0, sc: float = 1.0) -> None:
    from . import engines
    for eid, (t, c) in _engine_parts(m, total, cost).items():
        t, c = round(t * st), c * sc                   # a period: this session's share of it
        row = acc.setdefault(eid, {"engine": eid, "label": engines.caps(eid)["label"] if engines.known(eid) else eid,
                                   "total": 0, "cost_usd": 0.0, "sessions": 0})
        row["total"] += t
        row["cost_usd"] = round(row["cost_usd"] + c, 6)
        row["sessions"] += 1


def _guess_via(m: dict) -> str:
    """Who paid the turns counted before `billing` existed (or not known): the key provider of the session's model
    (`openrouter/...`), else its engine's subscription, else "" (not known)."""
    from . import engines, providers
    via = engines.provider_of(_text(m.get("model")))
    if via and (providers.get(via) or {}).get("kind") == "key":
        return via
    eng = engines.thread_engine(m)
    sub = getattr(engines.module(eng), "SUBSCRIPTION", None) if engines.known(eng) else None
    return str(sub.get("id") or "") if isinstance(sub, dict) else ""


def _by_billing(acc: dict, m: dict, total: int, cost: float, guess: dict, st: float = 1.0, sc: float = 1.0) -> None:
    """What each payer used (meta `billing`, written per turn: providers.billing): a subscription (its value at the
    API price, paid by the plan) or a key provider (the real cost of its key). The rest: _guess_via."""
    bl = m.get("billing") if isinstance(m.get("billing"), dict) else {}
    parts = {str(k): (_int(v.get("tokens")), _float(v.get("cost"))) for k, v in bl.items() if isinstance(v, dict) and k}
    rest = (total - sum(t for t, _ in parts.values()), cost - sum(c for _, c in parts.values()))
    if rest[0] > 0 or rest[1] > 1e-9:
        key = (_text(m.get("model")), _text(m.get("csid_engine")))
        if key not in guess:
            guess[key] = _guess_via(m)
        t, c = parts.get(guess[key], (0, 0.0))
        parts[guess[key]] = (t + max(rest[0], 0), c + max(rest[1], 0.0))
    for via, (t, c) in parts.items():
        t, c = round(t * st), c * sc
        row = acc.setdefault(via, {"id": via, "total": 0, "cost_usd": 0.0, "sessions": 0})
        row["total"] += t
        row["cost_usd"] = round(row["cost_usd"] + c, 6)
        row["sessions"] += 1


def _billing_rows(acc: dict, past: bool = False) -> list[dict]:
    """The payers with their label, kind (subscription | key | ""), plan (a key provider paid by a monthly plan:
    OpenCode Go, Z.AI Coding Plan... not a real API cost) and, for a key, the name of the vault entry selected now
    (none for a period over before today: the key used then is not kept)."""
    from . import config, providers
    cfg = config.load_config()
    out = []
    for via, row in acc.items():
        p = providers.get(via) if via else None
        kind = p["kind"] if p else ""
        out.append({**row, "label": (p or {}).get("label") or via or "?", "kind": kind, "plan": bool((p or {}).get("plan")),
                    "key": providers.chosen_key(cfg, via) if kind == "key" and not past else ""})
    return sorted(out, key=lambda x: (x["cost_usd"], x["total"]), reverse=True)


def _median(values: list[float]) -> float | None:
    v = sorted(values)
    if not v:
        return None
    mid = len(v) // 2
    return round(v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2, 3)


def _in_period(m: dict, since: str, until: str) -> tuple[int, float]:
    """(tokens, cost) of a session over the days since..until (YYYY-MM-DD, both included; its meta `days`)."""
    tok, cost = 0, 0.0
    for day, d in (m.get("days") if isinstance(m.get("days"), dict) else {}).items():
        if isinstance(d, dict) and isinstance(day, str) and _DAY.fullmatch(day) and since <= day <= until:
            tok += _int(d.get("tokens"))
            cost += _float(d.get("cost"))
    return tok, cost


def _share(tk: dict, tok: int) -> dict:
    """The counters of a session scaled to `tok` tokens (a period): each kind in the session's own proportions,
    the rounding left on the largest one so that they add up to `tok` exactly."""
    total = sum(tk.values())
    if not total:
        return {**tk, "input": tok} if tok else dict(tk)
    out = {k: round(v * tok / total) for k, v in tk.items()}
    big = max(out, key=lambda k: tk[k])
    out[big] += tok - sum(out.values())
    return out


DIMENSIONS = ("engine", "provider", "model", "key", "funding", "pricing")


_RECORDS_MAX = 150_000                      # parsed day rows kept in memory, all sessions together
_records_kept: dict[str, tuple[dict, list, int]] = {}     # session id -> (its usage_dimensions, parsed, rows)
_records_rows = [0]


def _records(m: dict, records: dict) -> list:
    """`usage_dimensions` of a meta parsed once: [(dim, [(day, counts, cost, turns)])]. What a filter or a period
    reads is the same for every one of them, and a session that did not change (the very dict `store.read_cached`
    gives again) is not parsed again after each turn of another one. Shared and read-only; the memory is bounded
    (`_RECORDS_MAX` rows, the oldest sessions go first)."""
    sid = m.get("id") if isinstance(m.get("id"), str) else ""
    hit = _records_kept.get(sid) if sid else None
    if hit and hit[0] is records:
        return hit[1]
    out = []
    n = 0
    for raw, series in records.items():
        try:
            values = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(values, dict) or not isinstance(series, dict):
            continue
        dim = {k: _text(values.get(k)) or "unknown" for k in DIMENSIONS}
        rows = []
        for day, row in series.items():
            if not isinstance(row, dict) or (day and not _DAY.fullmatch(day)):
                continue
            rows.append((day, {k: _int(row.get(k)) for k in store.empty_tokens()}, _float(row.get("cost")), _int(row.get("turns"))))
        out.append((dim, rows))
        n += len(rows)
    if sid and n <= _RECORDS_MAX:
        with _lock:
            old = _records_kept.pop(sid, None)
            _records_rows[0] += n - (old[2] if old else 0)
            _records_kept[sid] = (records, out, n)
            while _records_rows[0] > _RECORDS_MAX:
                _records_rows[0] -= _records_kept.pop(next(iter(_records_kept)))[2]
    return out


def _forget_records(keep: set[str]) -> None:
    """Drops the parsed rows of sessions that are gone."""
    with _lock:
        for sid in [k for k in _records_kept if k not in keep]:
            _records_rows[0] -= _records_kept.pop(sid)[2]


_SLICES_MAX = 8_000                         # session x (filters, period) results kept (about 9 kB each), oldest first out
_slices_kept: dict[tuple, tuple] = {}


def _slice(m, tk, filters, facets, since, until, models):
    """`_slice_of` for one session, kept while its meta is the very dict `store.read_cached` gives (the file did
    not change) and its counters are the same: a turn that ends rescans the session that ran, not every one. The
    result is shared and read-only; what it added to `facets` and `models` is replayed in the same order, so the
    numbers are those of a cold computation."""
    sid = m.get("id") if isinstance(m.get("id"), str) else ""
    key = (sid, tuple(sorted(filters.items())), since, until)
    tkey = tuple(tk.values())
    hit = _slices_kept.get(key) if sid else None
    if hit is None or hit[0] is not m or hit[1] != tkey:
        seen: set = set()
        ops: list = []
        out = _slice_of(m, tk, filters, since, until, seen, ops)
        hit = (m, tkey, out, seen, ops)
        if sid:
            with _lock:
                _slices_kept.pop(key, None)
                while len(_slices_kept) >= _SLICES_MAX:
                    _slices_kept.pop(next(iter(_slices_kept)))
                _slices_kept[key] = hit
    for dim in hit[3]:
        for k, v in dim:
            facets[k].add(v)
    for model, counts, usd, count in hit[4]:
        _add(models.setdefault(model, {"model": model}), counts, usd, count)
    return hit[2]


def _forget_slices(keep: set[str]) -> None:
    with _lock:
        for key in [k for k in _slices_kept if k[0] not in keep]:
            _slices_kept.pop(key, None)


def _slice_of(m, tk, filters, since, until, seen, ops):
    """Project joint counters before grouping. Legacy counters are never attributed to a current key.
    `seen`: every joint dimension met (the facets); `ops`: what went to each model, in order."""
    records = m.get("usage_dimensions")
    records = records if isinstance(records, dict) else {}
    selected = store.empty_tokens()
    days, engines, billing = {}, {}, {}
    cost = turns = 0
    known = store.empty_tokens()
    known_cost = known_turns = 0
    recorded_engines = {}
    legacy = {d: {"tokens": _int(v.get("tokens")), "cost": _float(v.get("cost"))}
              for d, v in (m.get("days") or {}).items() if isinstance(v, dict)} if isinstance(m.get("days"), dict) else {}
    refs: dict[str, set] = {}

    def matches(dim):
        seen.add(tuple(dim.items()))
        return all(dim[k] == v for k, v in filters.items())

    def add(day, counts, usd, count, dim):
        nonlocal cost, turns
        n = sum(counts.values())
        if day:
            d = days.setdefault(day, {"tokens": 0, "cost": 0.0})
            d["tokens"] += n
            d["cost"] = round(d["cost"] + usd, 6)
        if day is not None and since and not since <= day <= until:
            return
        for k, v in counts.items():
            selected[k] += v
        cost += usd
        turns += count
        ops.append((dim["model"], counts, usd, count))
        refs.setdefault(dim["provider"], set()).add(dim["key"])
        for group, field in ((engines, "engine"), (billing, "provider")):
            part = group.setdefault(dim[field], {"tokens": 0, "cost": 0.0})
            part["tokens"] += n
            part["cost"] += usd

    for dim, rows in _records(m, records):
        include = matches(dim)
        for day, counts, usd, count in rows:
            for k, v in counts.items():
                known[k] += v
            # Subtract every recorded day, including those outside the requested period.
            part = recorded_engines.setdefault(dim["engine"], [0, 0.0])
            part[0] += sum(counts.values())
            part[1] += usd
            known_cost += usd
            known_turns += count
            if day in legacy:
                legacy[day]["tokens"] -= sum(counts.values())
                legacy[day]["cost"] -= usd
            if include:
                add(day, counts, usd, count, dim)
    rest = {k: max(0, v - known[k]) for k, v in tk.items()}
    rest_cost = max(0, round(_float(m.get("cost_usd")) - known_cost, 6))
    rest_turns = max(0, _int(m.get("turns")) - known_turns)
    unknown = {k: "unknown" for k in DIMENSIONS}
    if sum(rest.values()) or rest_cost:
        # Use the same pre-Engines fallback as lifetime stats. A single residual
        # engine is unambiguous even if the session switched engines later.
        lifetime = _engine_parts(m, sum(tk.values()), _float(m.get("cost_usd")))
        candidates = []
        for eid, (total, cost_usd) in lifetime.items():
            n, usd = recorded_engines.get(eid, (0, 0.0))
            if total > n or cost_usd - usd > 1e-6:
                candidates.append(eid)
        if len(candidates) == 1:
            unknown["engine"] = candidates[0]
    if (sum(rest.values()) or rest_cost or rest_turns) and matches(unknown):
        for day, row in legacy.items():
            if row["tokens"] > 0 or row["cost"] > 1e-9:
                d = days.setdefault(day, {"tokens": 0, "cost": 0.0})
                d["tokens"] += max(0, row["tokens"])
                d["cost"] += max(0, row["cost"])
        if since:
            n, rest_cost = _in_period({"days": legacy}, since, until)
            rest_turns = round(rest_turns * n / max(1, sum(rest.values())))
            rest = _share(rest, max(0, n))
        # Already restricted to the period. Do not count the same dates twice.
        if sum(rest.values()) or rest_cost > 1e-9 or rest_turns:
            add(None, rest, max(0, rest_cost), rest_turns, unknown)
    return {**m, "tokens": selected, "cost_usd": round(cost, 6), "turns": turns, "days": days,
            "engine_usage": engines, "billing": billing, "latency": [] if filters else m.get("latency"), "_refs": refs}


def compute(full: bool = False, since: str | None = None, until: str | None = None, filters: dict | None = None) -> dict:
    """The usage payload. `full` (the export) keeps every session instead of the top 100. `since` / `until`
    (YYYY-MM-DD, Harness time zone, both included): project joint counters for new turns. On old sessions
    only tokens and cost have daily totals. Unknown joint dimensions never match a specific filter.
    The chart includes days outside the period for navigation."""
    period = bool(since and until)
    totals: dict = {}
    projects: dict[str, dict] = {}
    topics: dict[str, dict] = {}
    days: dict[str, dict] = {}
    path_days: dict[str, dict[str, dict]] = {}      # per folder, for the agents: {path: {day: {tokens, cost_usd}}}
    sessions = []
    by_engine: dict[str, dict] = {}
    by_billing: dict[str, dict] = {}
    guess: dict = {}
    starts: list[float] = []
    firsts: list[float] = []
    facets = {k: set() for k in DIMENSIONS}
    models = {}
    local = (filters or {}).get("funding") == "local"
    from . import local_models_usage
    for date, model, who, incoming, outgoing, requests in local_models_usage.token_rows():
        if not _DAY.fullmatch(date):
            continue
        facets["funding"].add("local")
        if not local:
            break
        dim = dict(funding="local", provider="local", engine="unknown", model=model, key=who, pricing="none")
        for field, value in dim.items():
            facets[field].add(value)
        if any(dim[k] != v for k, v in filters.items()):
            continue
        entry = days.setdefault(date, {"date": date, "tokens": 0, "cost_usd": 0.0})
        entry["tokens"] += incoming + outgoing
        if not period or since <= date <= until:
            counts = {**store.empty_tokens(), "input": incoming, "output": outgoing}
            for dst in (totals, models.setdefault(model, {"model": model})):
                _add(dst, counts, 0, requests)
                dst["sessions"] = 0
    refs: dict[str, set] = {}
    listed = [] if local else store.list_ids()
    for sid in listed:
        m = store.read_cached(sid)          # shared, never mutated here: unchanged metas are not parsed again
        if m is None:
            continue
        original = m
        tk = _tokens(sid, m)
        exact = bool(filters or m.get("usage_dimensions"))
        if exact:
            m = _slice(m, tk, filters or {}, facets, since, until, models)
            tk = m["tokens"]
            for pid, keys in m["_refs"].items():
                refs.setdefault(pid, set()).update(keys)
        elif sum(tk.values()) or m.get("cost_usd"):
            for field, options in facets.items():
                if field == "engine":
                    historical = _engine_parts(m, sum(tk.values()), _float(m.get("cost_usd")))
                    options.add(next(iter(historical)) if len(historical) == 1 else "unknown")
                else:
                    options.add("unknown")
        cost = _float(m.get("cost_usd"))
        turns = _int(m.get("turns"))
        all_tok, all_cost, st, sc = sum(tk.values()), cost, 1.0, 1.0
        if period and not exact:
            p_tok, p_cost = _in_period(m, since, until)   # type: ignore[arg-type]
            st = min(1.0, p_tok / all_tok) if all_tok else 0.0
            sc = min(1.0, p_cost / all_cost) if all_cost > 0 else 0.0
        latency = m.get("latency")
        for pair in latency if isinstance(latency, list) else []:
            if isinstance(pair, list) and pair and _finite(pair[0]):
                starts.append(float(pair[0]))
                if len(pair) > 1 and _finite(pair[1]):
                    firsts.append(float(pair[1]))
        path = _text(m.get("path"))
        for day, d in (m.get("days") if isinstance(m.get("days"), dict) else {}).items():
            if isinstance(d, dict) and isinstance(day, str) and _DAY.fullmatch(day):   # a hand-made key sorted
                cur = days.setdefault(day, {"date": day, "tokens": 0, "cost_usd": 0.0})    # after them pushed real days out
                for cur in (cur, path_days.setdefault(path, {}).setdefault(day, {"date": day, "tokens": 0, "cost_usd": 0.0})):
                    cur["tokens"] += _int(d.get("tokens"))
                    cur["cost_usd"] = round(cur["cost_usd"] + _float(d.get("cost")), 6)
        if exact and (filters or period) and not (all_tok or all_cost or turns):
            continue
        if period and not exact:
            if not p_tok and p_cost <= 0:              # nothing used in the period: not a row of it
                continue
            tk = _share(tk, min(p_tok, all_tok) if all_tok else p_tok)
            cost = min(p_cost, all_cost) if all_cost > 0 else p_cost
            turns = max(1, round(turns * st)) if turns and p_tok else 0
        if not exact:
            _add(models.setdefault("unknown", {"model": "unknown"}), tk, cost, turns)
        _add(totals, tk, cost, turns)
        _add(projects.setdefault(_project_of(path), {"name": _project_of(path)}), tk, cost, turns)
        _add(topics.setdefault(path, {"path": path}), tk, cost, turns)
        # Lifetime engine and payer counters predate the joint dimensions. Preserve them on upgrade.
        _by_engine(by_engine, original if not filters and not period else m, all_tok, all_cost, st, sc)
        _by_billing(by_billing, original if not filters and not period else m, all_tok, all_cost, guess, st, sc)
        title = _text(m.get("title"))
        sessions.append({"id": sid, "title": title or "Untitled", "path": path,
                         "archived": bool(m.get("archived")), "updated": _when(m.get("updated")) or _when(m.get("created")),
                         **tk, "total": sum(tk.values()), "cost_usd": round(cost, 6), "turns": turns})
    if not local:
        _forget_records(set(listed))
        _forget_slices(set(listed))
    for row in topics.values():
        row.update(_where_label(row["path"]))
    # one row per agent folder: what `topics` counts for it, with its own days (the agent page draws them)
    agents = [{**row, "name": row["agent"], "days": [d for _, d in sorted(path_days.get(row["path"], {}).items())][-AGENT_DAYS:]}
              for row in topics.values() if row.get("agent")]
    by_total = lambda x: (x.get("total", 0), x.get("cost_usd", 0))  # noqa: E731
    sessions.sort(key=by_total, reverse=True)
    # the chart: the last DAYS_KEPT days, and every day of the period (an old one a quiet session still has)
    recent = set(sorted(days)[-store.DAYS_KEPT:])
    payers = _billing_rows(by_billing, bool(period and until < store.day_of(time.time())))
    for payer in payers:
        keys = refs.get(payer["id"])
        if keys:
            payer["key"] = next(iter(keys)).split("@")[0] if len(keys) == 1 and "unknown" not in keys else ""
    return {
        "totals": totals or {**store.empty_tokens(), "total": 0, "cost_usd": 0.0, "turns": 0, "sessions": 0},
        "models": sorted(models.values(), key=by_total, reverse=True),
        "projects": sorted(projects.values(), key=by_total, reverse=True),
        "topics": sorted(topics.values(), key=by_total, reverse=True),
        "agents": sorted(agents, key=by_total, reverse=True),
        "sessions": sessions if full else sessions[:100],
        "engines": sorted(by_engine.values(), key=lambda x: (x["total"], x["cost_usd"]), reverse=True),
        # who paid: the subscriptions (value at the API price) and the API keys (their real cost)
        "billing": payers,
        "facets": {k: sorted(v) for k, v in facets.items()},
        "days": [days[k] for k in sorted(days) if k in recent or (period and since <= k <= until)],  # type: ignore[operator]
        # recent turns of every session: seconds until Claude Code's first event / its first answer
        "latency": {"start_s": _median(starts), "first_answer_s": _median(firsts), "turns": len(starts)},
        "today": store.day_of(time.time()),            # the Harness time zone: the presets of the period count from it
        "period": {"from": since, "to": until} if period else None,
        "at": time.time(),
    }


_cache_periods: dict[tuple, dict] = {}     # (full, since, until) -> a cache like the two above
PERIODS_KEPT = 8


def _cache_of(full: bool, since: str | None, until: str | None, filters=None) -> dict:
    if not filters and not (since and until):
        return _cache_full if full else _cache
    key = (full, since, until, tuple(sorted((filters or {}).items())))
    with _lock:
        c = _cache_periods.get(key)
        if c is None:
            if len(_cache_periods) >= PERIODS_KEPT:     # the oldest one asked goes
                _cache_periods.pop(next(iter(_cache_periods)))
            c = _cache_periods[key] = {"at": 0.0, "data": None, "inflight": None}
        return c


def period(since: str | None, until: str | None) -> tuple[str | None, str | None]:
    """The `from` / `to` of a request: both real dates (YYYY-MM-DD) with from <= to, or neither. ValueError else."""
    from datetime import date
    if not since and not until:
        return None, None
    try:
        a, b = date.fromisoformat(str(since)), date.fromisoformat(str(until))
    except (TypeError, ValueError):
        raise ValueError("from and to are two dates YYYY-MM-DD") from None
    if not (_DAY.fullmatch(str(since)) and _DAY.fullmatch(str(until))) or a > b:
        raise ValueError("from and to are two dates YYYY-MM-DD, from <= to")
    return a.isoformat(), b.isoformat()


_gen = [0]                                  # bumped by invalidate: a computation started before it is not kept


def invalidate() -> None:
    with _lock:
        _gen[0] += 1
        for c in (_cache, _cache_full, *_cache_periods.values()):
            c["at"], c["data"] = 0.0, None


def tokens(force: bool = False, full: bool = False, since: str | None = None, until: str | None = None, filters=None) -> dict:
    """The usage payload, cached CACHE_S seconds. `force` (the Refresh button) recomputes unless the cache is
    under FORCE_MIN_S old. The computation runs outside `_lock`: readers of a cached payload never wait for it,
    and calls that arrive while it runs share its result instead of starting another one. `full`: every session
    (the export), cached apart with the same rules; so is each period (`since` / `until`, see compute)."""
    cache = _cache_of(full, since, until, filters)
    today = store.day_of(time.time())                  # a payload of another day (midnight, a new zone) is not reused
    with _lock:
        age = time.time() - cache["at"]
        if cache["data"] is not None and cache["data"].get("today") != today:
            cache["at"], cache["data"] = 0.0, None
        if cache["data"] is not None and age < (FORCE_MIN_S if force else CACHE_S):
            return cache["data"]
        inflight = cache.get("inflight")
        mine = inflight is None
        if mine:
            inflight = cache["inflight"] = threading.Event()
        elif cache["data"] is not None and not force:
            return cache["data"]                       # stale, a recompute is already on its way
    if not mine:
        inflight.wait(COMPUTE_WAIT_S)
        with _lock:
            if cache["data"] is not None:
                return cache["data"]
    try:
        with _lock:
            gen = _gen[0]
        data = (compute(full=full, since=since, until=until, filters=filters) if filters else
                compute(full=full, since=since, until=until) if since and until
                else compute(full=True) if full else compute())
        with _lock:
            if gen == _gen[0]:                         # (else a turn ended meanwhile: computed again next time)
                cache["data"], cache["at"] = data, time.time()
    finally:
        if mine:
            with _lock:
                cache["inflight"] = None
            inflight.set()
    return data


# ---------------------------------------------------------------- other subscriptions' plan usage (Settings -> Usage)
def _window(w) -> dict | None:
    """One window of a reading, checked: {minutes int > 0 | None, pct 0-100, resets_at Unix seconds | None}."""
    if not isinstance(w, dict) or not _finite(w.get("pct")):
        return None
    m, r = w.get("minutes"), w.get("resets_at")
    return {"minutes": m if isinstance(m, int) and not isinstance(m, bool) and 0 < m < 10**7 else None,
            "pct": min(max(float(w["pct"]), 0.0), 100.0), "resets_at": float(r) if _finite(r) and 0 < r < 1e11 else None}


def subscription_reading(eid: str, now: float | None = None) -> tuple[dict, dict] | None:
    """(its SUBSCRIPTION, its last reading {plan, windows, seen_at} checked) of an engine with a plan other than
    Claude's that is usable, signed in to that plan (its credential's mode) AND accepted (`signed_in`: not refused
    since); None otherwise. Never raises."""
    from . import engines
    try:
        if eid == engines.DEFAULT or not engines.usable(eid):
            return None
        mod = engines.module(eid)
        sub = getattr(mod, "SUBSCRIPTION", None)
        plan, ok, read = (getattr(mod, k, None) for k in ("subscription_signed_in", "signed_in", "limits"))
        if not (isinstance(sub, dict) and sub.get("id") and sub.get("quota") and callable(plan) and callable(ok)
                and callable(read)) or not plan() or not ok():
            return None
        lim = read(now) if now is not None else read()
        lim = lim if isinstance(lim, dict) else {}
        wins = [x for x in (_window(w) for w in (lim.get("windows") if isinstance(lim.get("windows"), list) else []))
                if x]
        return sub, {"plan": _text(lim.get("plan"))[:40], "windows": sorted(wins, key=lambda w: w["minutes"] or 0),
                     "seen_at": lim.get("seen_at") if _finite(lim.get("seen_at")) else None}
    except Exception:  # noqa: BLE001 - an engine's files unreadable: no row, never a broken page or alert
        return None


def subscription_plans() -> list[dict]:
    """The plan usage of every engine signed in to a subscription other than Claude's (Claude has its own card): the
    windows its turns printed last (Codex on a ChatGPT plan: `rate_limits` of its `token_count` records, kept by the
    engine in limits.json), each {minutes, pct 0-100, resets_at}. An engine that is not usable, or is not signed in
    to its plan (an API key, no sign-in, a refused sign-in), has no row; a row without a reading yet has `windows: []`."""
    from . import engines
    out = []
    for eid in engines.registry():
        got = subscription_reading(eid)
        if got:
            sub, lim = got
            out.append({"id": str(sub["id"]), "label": str(sub.get("label") or sub["id"]), "engine": eid,
                        "engine_label": engines.caps(eid)["label"], **lim})
    return out


# ---------------------------------------------------------------- export (Settings -> Usage, `maxxing usage export`)
EXPORT_GROUPS = ("days", "projects", "topics", "agents", "sessions", "engines", "payers", "models")
_DATA_KEY = {"payers": "billing"}          # the export group -> its list in the payload
_COUNTS = ("total", "input", "output", "cache_read", "cache_write", "cost_usd", "turns")
_COLUMNS = {
    "days": ("date", "tokens", "cost_usd"),
    "models": ("model", *_COUNTS),
    "projects": ("project", *_COUNTS, "sessions"),
    "topics": ("path", "label", "agent", *_COUNTS, "sessions"),
    "agents": ("path", "agent", "label", *_COUNTS, "sessions"),
    "sessions": ("id", "title", "path", "archived", "updated", *_COUNTS),
    "engines": ("engine", "label", "total", "cost_usd", "sessions"),
    # who paid: kind subscription (value at the API price, paid by the plan) or key (the real cost of the key)
    "payers": ("id", "label", "kind", "plan", "total", "cost_usd", "sessions"),
}


def export_rows(group: str, since: str | None = None, until: str | None = None, filters=None) -> tuple[tuple[str, ...], list[dict]]:
    """(columns, rows) of one grouping of the usage, every session included (of the period `since` / `until` when
    given; the days: only those of the period). Raises ValueError on an unknown group."""
    if group not in EXPORT_GROUPS:
        raise ValueError(group)
    data = tokens(full=True, since=since, until=until, filters=filters)        # concurrent exports share one computation, cached CACHE_S seconds
    cols = _COLUMNS[group]
    rows = []
    for r in data.get(_DATA_KEY.get(group, group)) or []:
        if group == "days" and since and until and not (since <= r["date"] <= until):
            continue
        r = {**r, "project": r.get("name") or "", "agent": r.get("agent") or r.get("name") or ""} \
            if group not in ("sessions", "engines", "payers") else r
        rows.append({c: r.get(c, "") if r.get(c) is not None else "" for c in cols})
    return cols, rows


def _cell(v) -> str:
    """A CSV cell that a spreadsheet never runs as a formula: a title or a folder name starting with = + - @ (or a
    tab / carriage return) gets a leading apostrophe. Numbers are written as they are."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(round(v, 6)) if isinstance(v, float) else str(v)
    s = str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def export_csv(group: str, since: str | None = None, until: str | None = None, filters=None) -> str:
    import csv
    import io
    cols, rows = export_rows(group, since, until, filters)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow([_cell(r[c]) for c in cols])
    return out.getvalue()
