"""Router registry.

Each module listed in ROUTERS exposes `router` (fastapi.APIRouter, prefix included) and may
expose `async def startup()` / `async def shutdown()` (background tasks: Telegram gateway,
session watcher, …). Routers protect themselves with `dependencies=[Depends(require_auth)]`
except the public auth endpoints.
"""
from __future__ import annotations

import asyncio
import contextlib


async def stop_task(task: asyncio.Task | None) -> None:
    """A router's shutdown(): cancel its background task and wait for it to end (whatever it raised)."""
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

ROUTERS = [
    "auth",
    "onboarding",
    "guide",
    "claude",
    "workspace",
    "sessions",
    "engines",
    "providers",
    "trash",
    "attachments",
    "importer",
    "files",
    "code",
    "term",
    "filesite",
    "tasks",
    "crons",
    "webhooks",
    "themes",
    "community",
    "telegram",
    "messaging",
    "backup",
    "settings",
    "secrets",
    "secret_files",
    "system",
    "docs",
    "dashboard",
    "extensions",
    "voice",
    "memory",
    "stats",
    "metrics",
    "search",
    "feed",
    "hooks",
    "packs",
    "skills",
    "git",
    "mcp",
    "infra",
    "local_models",
    "hub",
    "team",
    "teampeer",
    "agents",
    "agent_groups",
    "approvals",
    "mail",
    "mailserver",
    "browser",
    "devices",
    "apps",
    "jarvis",
    "push",
]
