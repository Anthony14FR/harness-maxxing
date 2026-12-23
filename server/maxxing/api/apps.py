"""Connected apps API (app tokens, see apptokens.py).

Signed in (cookie):
  GET    /api/apps                 {apps: [{id, name, created, last_used, ip}]}
  POST   /api/apps/invite          {name?} -> {code, expires_at, expires_in}   one-time pairing code (15 min)
  PATCH  /api/apps/{id}            {name} -> {ok}
  DELETE /api/apps/{id}            {ok}   revokes the token at once (requests and open streams)
Public, gated by the pairing code (rate-limited):
  POST   /api/apps/pair            {code, name?} -> {app_id, name, token}   the token is shown only here
"""
from __future__ import annotations

import asyncio
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import apptokens
from ..security import client_key, require_auth

router = APIRouter(prefix="/api/apps", tags=["apps"])
AUTH = [Depends(require_auth)]
FAIL_WINDOW = 600.0
FAIL_MAX = 20                         # wrong codes per client in FAIL_WINDOW before 429

_fails: dict[str, list[float]] = {}
_flock = threading.Lock()


def _err(e: apptokens.AppsError) -> HTTPException:
    return HTTPException(e.status, detail={"error": e.code, "message": e.message})


def _throttled(request: Request) -> bool:
    now = time.time()
    with _flock:
        return len([t for t in _fails.get(client_key(request), []) if now - t < FAIL_WINDOW]) >= FAIL_MAX


def _failed(request: Request) -> None:
    now = time.time()
    with _flock:
        if len(_fails) > 5000:
            _fails.clear()
        k = client_key(request)
        _fails[k] = [t for t in _fails.get(k, []) if now - t < FAIL_WINDOW] + [now]


class InviteIn(BaseModel):
    name: str = Field(default="", max_length=apptokens.NAME_MAX)


class RenameIn(BaseModel):
    name: str = Field(min_length=1, max_length=apptokens.NAME_MAX)


class PairIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(default="", max_length=apptokens.NAME_MAX)


@router.get("", dependencies=AUTH)
async def list_apps() -> dict:
    return {"apps": await asyncio.to_thread(apptokens.apps)}


@router.post("/invite", dependencies=AUTH)
async def invite(body: InviteIn) -> dict:
    try:
        return await asyncio.to_thread(apptokens.new_invite, body.name)
    except apptokens.AppsError as e:
        raise _err(e) from None


@router.patch("/{app_id}", dependencies=AUTH)
async def rename(app_id: str, body: RenameIn) -> dict:
    try:
        ok = await asyncio.to_thread(apptokens.rename, app_id, body.name)
    except apptokens.AppsError as e:
        raise _err(e) from None
    if not ok:
        raise HTTPException(404, detail={"error": "not_found", "message": "No such app"})
    return {"ok": True}


@router.delete("/{app_id}", dependencies=AUTH)
async def revoke(app_id: str) -> dict:
    if not await asyncio.to_thread(apptokens.revoke, app_id):
        raise HTTPException(404, detail={"error": "not_found", "message": "No such app"})
    return {"ok": True}


@router.post("/pair")
async def pair(body: PairIn, request: Request) -> dict:
    if _throttled(request):
        raise HTTPException(429, detail={"error": "throttled", "message": "Too many wrong codes: wait 10 minutes"})
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "")
    try:
        return await asyncio.to_thread(apptokens.pair, body.code, body.name, ip)
    except apptokens.AppsError as e:
        if e.code in ("bad_code", "expired"):
            _failed(request)
        raise _err(e) from None
