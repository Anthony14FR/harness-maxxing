"""Token and cost statistics (Settings -> Usage). See docs/dev/API.md#stats."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from .. import budget, engines, stats, usage_alerts
from ..security import require_auth

router = APIRouter(prefix="/api/stats", tags=["stats"], dependencies=[Depends(require_auth)])


def _period(since: str | None, until: str | None) -> tuple[str | None, str | None]:
    try:
        return stats.period(since, until)
    except ValueError as e:
        raise HTTPException(400, detail={"error": "bad_period", "message": str(e)}) from None


@router.get("/tokens")
async def tokens(force: bool = False, since: str | None = Query(None, alias="from"), until: str | None = Query(None, alias="to")):
    a, b = _period(since, until)
    return await asyncio.to_thread(stats.tokens, force, False, a, b)


@router.get("/export")
async def export(group: str = "days", format: str = "csv",  # noqa: A002 - the query parameter name
                 since: str | None = Query(None, alias="from"), until: str | None = Query(None, alias="to")):
    """The usage as a file: one grouping (days, projects, topics, agents, sessions, engines, payers), CSV or JSON, every session
    (of the period from..to when given)."""
    a, b = _period(since, until)
    if group not in stats.EXPORT_GROUPS:
        raise HTTPException(400, detail={"error": "bad_group", "message": "group is one of " + ", ".join(stats.EXPORT_GROUPS)})
    if format not in ("csv", "json"):
        raise HTTPException(400, detail={"error": "bad_format", "message": "format is csv or json"})
    name = f"harness-usage-{group}.{format}"
    head = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
    if format == "csv":
        return Response(await asyncio.to_thread(stats.export_csv, group, a, b), media_type="text/csv; charset=utf-8", headers=head)
    cols, rows = await asyncio.to_thread(stats.export_rows, group, a, b)
    return Response(json.dumps({"group": group, "columns": cols, "rows": rows}, ensure_ascii=False),
                    media_type="application/json", headers=head)


@router.get("/plans")
async def plans():
    """The plan usage of the other engines' subscriptions (ChatGPT for Codex): signed in to it only."""
    return {"plans": await asyncio.to_thread(stats.subscription_plans)}


@router.get("/budget")
async def daily_budget():
    return await asyncio.to_thread(budget.status)


def _plans_check(session: dict) -> None:
    """The other plans' alert (ChatGPT): for a reading written during the turn that ended (`since` its message), so a
    turn paid by a key or one that failed never says one, whichever engine the session is on now."""
    if not usage_alerts.settings()["plan_pct"]:
        return
    at = (session.get("last_turn") or {}).get("at") if isinstance(session.get("last_turn"), dict) else None
    since = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None
    for eid in engines.registry():
        if eid != engines.DEFAULT:
            usage_alerts.subscription_plan_check_quietly(eid, since)


async def _turn_end(session: dict, result: dict | None) -> None:
    stats.invalidate()                     # its usage is in the metas now: never the payload from before it
    if budget.limit() or budget._open is not False:
        await asyncio.to_thread(budget.check_quietly)
    if usage_alerts.enabled():
        await asyncio.to_thread(usage_alerts.check_quietly, session, result)
    await asyncio.to_thread(_plans_check, session)


async def startup() -> None:
    from ..sessions import service
    service.on_turn_end(_turn_end)
