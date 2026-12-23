"""Approvals API: the tool calls an agent waits on (Allow / Deny), and the watcher that notices new requests.

GET  /api/approvals?session=<sid>    pending requests (of one session), oldest first
POST /api/approvals/{id}             {decision: "allow"|"deny"|"answer", answers?, message?, always?, full?} -> the request as decided

The requests are written by another process (approval_mcp.py, under Claude Code): the watcher looks at the folder
every 2 s (like api/crons.py does for runs) and invalidates the bus topics "approvals" and "sessions".
"""
from __future__ import annotations

import asyncio
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .. import approvals
from ..security import require_auth
from . import stop_task

log = logging.getLogger("maxxing.api.approvals")

router = APIRouter(prefix="/api/approvals", tags=["approvals"], dependencies=[Depends(require_auth)])


class DecisionIn(BaseModel):
    decision: Literal["allow", "deny", "answer"]
    answers: list[dict] | None = Field(default=None, max_length=16)
    message: Optional[str] = Field(default=None, max_length=approvals.MESSAGE_MAX)
    always: bool = False          # allow + add the request's rule to its topic (approvals.always_rule)
    full: bool = False            # allow + the topic of a sandboxed session gets full access (mode bypass)


@router.get("")
async def list_pending(session: Optional[str] = Query(default=None, max_length=64)) -> dict:
    return {"approvals": await asyncio.to_thread(approvals.pending, session or None)}


@router.post("/{rid}")
async def decide(rid: str, body: DecisionIn, request: Request) -> dict:
    app = getattr(request.state, "app_id", None)       # an app token answers once, never widens a topic's rights
    if app and (body.always or body.full):
        raise HTTPException(403, detail={"error": "app_scope", "message": "An app can allow once, not always"})
    try:
        return await asyncio.to_thread(approvals.decide, rid, body.decision, body.message or "", "app" if app else "web",
                                       body.always, body.full, body.answers)
    except approvals.ApprovalError as e:
        raise HTTPException(e.status, detail={"error": e.code, "message": e.message}) from None


# ---- watcher --------------------------------------------------------------------------------------
_task: asyncio.Task | None = None
POLL_S = 2.0


async def _watch() -> None:
    try:
        await asyncio.to_thread(approvals.prime)
    except Exception:  # noqa: BLE001 - a bad file at startup must not stop the watcher for good
        log.exception("approvals watcher start failed")
    while True:
        await asyncio.sleep(POLL_S)
        try:
            await asyncio.to_thread(approvals.scan)
        except Exception:  # noqa: BLE001 - keep watching
            log.exception("approvals watcher pass failed")


async def startup() -> None:
    global _task
    _task = asyncio.get_running_loop().create_task(_watch())


async def shutdown() -> None:
    global _task
    await stop_task(_task)
    _task = None
