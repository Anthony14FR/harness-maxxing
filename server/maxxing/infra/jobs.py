"""Background jobs of the hosting panel (infra/hosting.py): the actions that take minutes (installing PostgreSQL,
pulling Docker images, building a site) run in a thread of the server, never in the HTTP request.

A job is a JSON file <state>/infra/jobs/<id>.json: {id, kind, title, target, status (running | done | failed |
interrupted), log [lines], result, error, started, ended}. One job at a time per target (a resource id or a name):
a second one is refused with `busy`. A job still "running" when the server starts was cut by a restart: it is marked
interrupted. The 50 most recent jobs are kept.
"""
from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path
from collections.abc import Callable
from typing import Any

from .. import config

KEEP = 50
LOG_MAX = 400                       # lines kept per job (the last ones)
_lock = threading.Lock()
_running: dict[str, str] = {}       # target -> job id


class JobError(Exception):
    def __init__(self, message: str, code: str = "failed"):
        super().__init__(message)
        self.code = code


def _dir() -> Path:
    return config.state_dir("infra", "jobs")


def _path(jid: str) -> Path:
    return _dir() / f"{jid}.json"


def _save(job: dict) -> None:
    config.write_json(_path(job["id"]), job)


def get(jid: str) -> dict | None:
    if not jid or not jid.replace("-", "").isalnum() or len(jid) > 40:
        return None
    with _lock:                                    # the end of a job (saved + no longer running) is one step
        job = config.read_json(_path(jid), None)
        if isinstance(job, dict) and job.get("status") == "running" and jid not in _running.values():
            job["status"] = "interrupted"          # its thread is gone: the server restarted under it
            job["error"] = job.get("error") or "the server restarted during this job"
            job["ended"] = job.get("ended") or int(time.time())
            _save(job)
    return job if isinstance(job, dict) else None


def recent(limit: int = 20, target: str | None = None) -> list[dict]:
    files = sorted(_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for f in files:
        job = get(f.stem)
        if job and (target is None or job.get("target") == target):
            out.append({k: job.get(k) for k in ("id", "kind", "title", "target", "status", "error", "started", "ended", "result")})
            if len(out) >= limit:
                break
    return out


def running(target: str) -> str | None:
    with _lock:
        return _running.get(target)


def _prune() -> None:
    files = sorted(_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files[KEEP:]:
        f.unlink(missing_ok=True)


class Log:
    """What a job function receives: log("line") adds a line to the job (shown live in the page)."""

    def __init__(self, job: dict, echo: bool = False):
        self.job = job
        self.echo = echo

    def __call__(self, line: str) -> None:
        if self.echo:
            print(line, flush=True)
        for ln in str(line).splitlines() or [""]:
            self.job["log"].append(ln[:500])
        del self.job["log"][:-LOG_MAX]
        _save(self.job)


def start(kind: str, title: str, target: str, fn: Callable[[Log], Any], sync: bool = False) -> dict:
    """Run fn(log) in a thread (sync=True: here, for the CLI). Returns the job as saved at the start (or at the end,
    sync). fn returns the result (a dict, shown in the page); an exception = failed, its message = the error."""
    with _lock:
        if target in _running:
            raise JobError(f"another job is already running on {target}", "busy")
        jid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        _running[target] = jid
    job = {"id": jid, "kind": kind, "title": title, "target": target, "status": "running", "log": [],
           "result": None, "error": None, "started": int(time.time()), "ended": None}
    try:
        _save(job)
        _prune()
    except BaseException:
        with _lock:
            _running.pop(target, None)
        raise

    def run() -> None:
        log = Log(job, echo=sync)
        try:
            res = fn(log)
            job["result"] = res if isinstance(res, (dict, list)) or res is None else {"value": res}
            job["status"] = "done"
        except Exception as e:  # noqa: BLE001 - every failure ends the job with its message
            job["status"] = "failed"
            job["error"] = str(e)[:2000] or type(e).__name__
        finally:
            job["ended"] = int(time.time())
            # saved as ended and freed together: whoever reads "done" can start the next job on this target at once
            with _lock:
                try:
                    _save(job)
                finally:
                    _running.pop(target, None)
            try:
                from .. import bus
                bus.invalidate("infra")
            except Exception:  # noqa: BLE001 - the page refetches on its own
                pass

    if sync:
        run()
    else:
        threading.Thread(target=run, name=f"infra-job-{jid}", daemon=True).start()
    return job
