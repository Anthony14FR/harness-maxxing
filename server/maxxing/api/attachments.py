"""Attachments of the conversations (maxxing/attachments.py): sizes, the files of the browsers' drafts, files removed
from a message box before they were sent. The settings themselves are in /api/settings (attachments_*)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import attachments
from ..security import require_auth

router = APIRouter(prefix="/api/attachments", tags=["attachments"], dependencies=[Depends(require_auth)])


class PathsIn(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=2000)


@router.get("")
async def get_attachments():
    """The settings, the size of the attachments of each project / topic / agent / group, the last pass."""
    return await asyncio.to_thread(attachments.public)


@router.post("/held")
async def post_held(body: PathsIn):
    """The files the drafts of this browser hold (its localStorage): never swept as "never sent"."""
    return {"held": await asyncio.to_thread(attachments.held, body.paths)}


@router.post("/discard")
async def post_discard(body: PathsIn):
    """Files removed from a message box before they were sent: deleted when they are uploads no message names."""
    return {"deleted": await asyncio.to_thread(attachments.discard, body.paths[:100])}
