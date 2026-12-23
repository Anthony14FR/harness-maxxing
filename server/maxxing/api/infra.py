"""Infra page (Settings -> Features -> infra_page): sites, databases, buckets, domains and servers (read-only, except
connecting another server: /servers/connect may add the Harness SSH key to a Hostinger VPS through its API).
The snapshot is refreshed in the background (every `infra_refresh_min` minutes while the page is on, first run
1 minute after start: never during the start-up health check). See docs/dev/API.md#infra."""
from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator

from .. import config, infra
from ..infra import caddy, connect, registry
from ..security import require_auth

router = APIRouter(prefix="/api/infra", tags=["infra"], dependencies=[Depends(require_auth)])

FIRST_RUN_S = 60
TICK_S = 60
_task: asyncio.Task | None = None


async def _loop() -> None:
    await asyncio.sleep(FIRST_RUN_S)
    with contextlib.suppress(Exception):                # the nightly job of older versions backs up everything now
        from ..infra import actions
        await asyncio.to_thread(actions.migrate_backup_job)
    while True:
        try:
            if infra.enabled():
                snap = infra.load_snapshot() or {}
                period = max(5, int(config.load_config().get("infra_refresh_min") or 15)) * 60
                if time.time() - (snap.get("generated_at") or 0) >= period or infra.is_stale(snap):
                    await asyncio.to_thread(infra._safe_refresh)
        except Exception:  # noqa: BLE001 - the loop never dies
            pass
        await asyncio.sleep(TICK_S)


async def startup() -> None:
    global _task
    _task = asyncio.create_task(_loop())


async def shutdown() -> None:
    if _task:
        _task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await _task


def _need_on() -> None:
    if not infra.enabled():
        raise HTTPException(409, detail={"error": "disabled", "message": "turn the Infra page on in Settings -> Features"})


@router.get("")
async def get_infra():
    return await asyncio.to_thread(infra.view)


@router.get("/mail")
async def get_mail(refresh: bool = False):
    """Infra -> E-mail, view only (infra/mailinfo.py): provider errors are in the payload, never a 5xx."""
    _need_on()
    from ..infra import mailinfo
    return await asyncio.to_thread(mailinfo.view, refresh)


@router.post("/refresh")
async def refresh():
    _need_on()
    return {"started": infra.refresh_in_background(), "refreshing": True}


class _Text(BaseModel):
    """A lone surrogate ("\\ud800" is valid JSON) cannot be written as UTF-8 to infra.json: a 422, not a 500."""

    @field_validator("*")
    @classmethod
    def _utf8(cls, v: Any) -> Any:
        if isinstance(v, str) and not v.isascii():
            try:
                v.encode("utf-8")
            except UnicodeEncodeError:
                raise ValueError("text cut inside a character (lone surrogate)") from None
        return v


class AnnotateIn(_Text):
    id: str
    project: Optional[str] = None
    note: Optional[str] = None
    hidden: Optional[bool] = None


def _patch_snapshot(body: AnnotateIn, cur: dict) -> None:
    """Show the change at once, without waiting for the next refresh (never over a newer snapshot)."""
    with infra.snapshot_lock:
        snap = infra.load_snapshot()
        if not snap or not isinstance(snap.get("resources"), list):
            return
        for r in snap["resources"]:
            if isinstance(r, dict) and r.get("id") == body.id:     # the note is already saved: an odd entry never fails the call
                if body.project is not None:
                    r["project"] = cur.get("project")
                if body.note is not None:
                    r["note"] = cur.get("note") or ""
                if body.hidden is not None:
                    r["hidden"] = bool(cur.get("hidden"))
        config.write_json(infra.snapshot_path(), snap)


@router.post("/annotate")
async def annotate(body: AnnotateIn):
    _need_on()
    if not body.id or len(body.id) > 600:
        raise HTTPException(400, detail={"error": "bad_id", "message": "resource id required"})
    cur = await asyncio.to_thread(registry.annotate, body.id, body.project, body.note, body.hidden)
    await asyncio.to_thread(_patch_snapshot, body, cur)
    return {"id": body.id, **cur}


@router.get("/reserved")
async def reserved():
    return {"names": caddy.reserved()}


def _after_server_change() -> None:
    if not infra.refresh_in_background():
        infra.mark_stale()                             # a refresh is running: the loop does another one after it


class ConnectIn(_Text):
    id: Optional[str] = None          # server:hostinger:<id>
    host: Optional[str] = None        # or any server by address
    user: str = "root"
    port: int = 22
    label: str = ""


@router.post("/servers/connect")
async def connect_server(body: ConnectIn):
    _need_on()
    try:
        if body.id:
            if not body.id.startswith("server:hostinger:"):
                raise HTTPException(400, detail={"error": "bad_id", "message": "only a Hostinger VPS connects by id"})
            s = await asyncio.to_thread(connect.connect_hostinger, body.id, body.label)
        elif body.host:
            s = await asyncio.to_thread(connect.connect_host, body.host.strip(), body.user.strip() or "root", body.port, body.label)
        else:
            raise HTTPException(400, detail={"error": "bad_request", "message": "id or host required"})
    except connect.ConnectError as e:
        if e.code == "need_key":                       # not a failure: the page shows the line to paste
            return {"connected": False, "message": str(e), **e.extra}
        raise HTTPException(409 if e.code in ("exists", "in_progress", "busy") else 422,
                            detail={"error": e.code, "message": str(e), **e.extra})
    except registry.RegistryError as e:
        raise HTTPException(400, detail={"error": e.code, "message": str(e)})
    _after_server_change()
    return {"connected": True, **{k: s.get(k) for k in ("name", "label", "host", "user", "port", "via")}}


class ServerIn(_Text):
    name: str
    label: Optional[str] = None


def _rename_in_snapshot(name: str, shown: str) -> None:
    """Show it at once (never over a newer snapshot written by a refresh)."""
    with infra.snapshot_lock:
        snap = infra.load_snapshot()
        if not snap:
            return
        for r in snap.get("resources") or []:
            if r.get("id") == f"server:{name}":
                r["name"] = shown
        config.write_json(infra.snapshot_path(), snap)


@router.post("/servers/rename")
async def rename_server(body: ServerIn):
    _need_on()
    try:
        s = await asyncio.to_thread(registry.rename_server, body.name, body.label or "")
    except registry.RegistryError as e:
        raise HTTPException(404, detail={"error": e.code, "message": str(e)})
    await asyncio.to_thread(_rename_in_snapshot, body.name, s.get("label") or body.name)
    from .. import bus
    bus.invalidate("infra")
    return {"name": s["name"], "label": s.get("label") or ""}


@router.post("/servers/remove")
async def remove_server(body: ServerIn):
    _need_on()
    if not await asyncio.to_thread(registry.remove_server, body.name):
        raise HTTPException(404, detail={"error": "not_found", "message": f"no server named {body.name}"})
    _after_server_change()
    return {"removed": body.name}


class DomainIn(_Text):
    name: str


@router.post("/domains")
async def add_domain(body: DomainIn):
    _need_on()
    try:
        name = await asyncio.to_thread(registry.add_domain, body.name)
    except registry.RegistryError as e:
        raise HTTPException(400, detail={"error": e.code, "message": str(e)})
    _after_server_change()
    return {"name": name}


@router.post("/domains/remove")
async def remove_domain(body: DomainIn):
    _need_on()
    if not await asyncio.to_thread(registry.remove_domain, body.name):
        raise HTTPException(404, detail={"error": "not_found", "message": f"{body.name} was not added by hand"})
    _after_server_change()
    return {"removed": body.name}


# ---- a topic that runs on another server (maxxing/remote_run.py) ---------------------------------------------------
class RemoteIn(BaseModel):
    path: str
    server: str = ""                     # "" = the topic runs here again
    dir: str = ""
    credentials: bool = False            # send this server's Claude sign-in (off: the server's own `claude` sign-in)


def _remote_err(e: Exception) -> HTTPException:
    code = getattr(e, "code", "invalid_remote")
    return HTTPException(404 if code == "not_found" else 400, detail={"error": code, "message": str(e)})


@router.get("/remote")
async def get_remote(path: str):
    from .. import remote_run
    servers = [{"name": s["name"], "label": s.get("label") or s["name"], "host": s["host"]}
               for s in await asyncio.to_thread(registry.servers)]
    return {"remote": await asyncio.to_thread(remote_run.setting, path.strip("/")), "servers": servers}


@router.put("/remote")
async def put_remote(body: RemoteIn):
    from .. import remote_run, workspace
    try:
        block = await asyncio.to_thread(remote_run.save, body.path.strip("/"), body.server.strip(), body.dir,
                                        body.credentials)
    except (remote_run.RemoteError, ValueError, workspace.WorkspaceError) as e:
        raise _remote_err(e) from None
    return {"remote": block}


@router.post("/remote/check")
async def check_remote(body: RemoteIn):
    """Can the topic's turns run on that server? (ssh, the folder, `claude`, its sign-in) - the saved setting, or the
    one given (server + dir) before it is saved."""
    from .. import remote_run
    try:
        if body.server:
            srv = await asyncio.to_thread(registry.get_server, body.server.strip())
            if srv is None or not remote_run.DIR_RE.match(body.dir.strip()):
                raise remote_run.RemoteError("a server of Infra and an absolute folder", "invalid_remote")
            tgt = {"server": srv, "dir": body.dir.strip().rstrip("/") or "/", "credentials": body.credentials}
        else:
            tgt = await asyncio.to_thread(remote_run.target, body.path.strip("/"))
            if tgt is None:
                raise remote_run.RemoteError("this topic runs on the Harness server", "not_remote")
    except remote_run.RemoteError as e:
        raise _remote_err(e) from None
    return await asyncio.to_thread(remote_run.check, tgt)


# ---- Docker apps (maxxing infra app): the live state and the buttons of an app made by the recipe ---------------
def _app_err(e: Exception) -> HTTPException:
    code = getattr(e, "code", "failed")
    return HTTPException(404 if code == "not_found" else 422, detail={"error": code, "message": str(e)})


@router.get("/apps/{name}")
async def app_status(name: str):
    _need_on()
    from ..infra import actions, docker
    try:
        return await asyncio.to_thread(docker.app_status, name)
    except actions.ActionError as e:
        raise _app_err(e) from None


@router.get("/apps/{name}/logs")
async def app_logs(name: str, tail: int = 200):
    _need_on()
    from ..infra import actions, docker
    try:
        return {"logs": await asyncio.to_thread(docker.app_logs, name, tail)}
    except actions.ActionError as e:
        raise _app_err(e) from None


@router.post("/apps/{name}/{verb}")
async def app_action(name: str, verb: str):
    _need_on()
    from ..infra import actions, docker
    try:
        if verb == "update":
            from ..infra import hosting
            return await asyncio.to_thread(_job, lambda: hosting.start("update-app", f"Update {name}", f"app:local:{name}",
                                              lambda log: hosting.update_app(f"app:local:{name}", log)))
        if verb == "page":
            res = await asyncio.to_thread(docker.page_create, name)
        elif verb == "unpage":
            res = await asyncio.to_thread(docker.page_remove, name)
        else:
            res = await asyncio.to_thread(docker.app_action, name, verb)
    except (actions.ActionError, caddy.CaddyError) as e:
        raise _app_err(e) from None
    infra.mark_stale()
    return res


# ---- the hosting panel (infra/hosting.py, backups.py, jobs.py): create, change, back up, remove on this server ---------
def _hosting_err(e: Exception) -> HTTPException:
    code = getattr(e, "code", "failed")
    status = 404 if code == "not_found" else 409 if code in ("busy", "exists", "port_taken", "disabled") else 400
    return HTTPException(status, detail={"error": code, "message": str(e)})


def _job(fn) -> dict:
    from ..infra import jobs
    from ..infra.actions import ActionError
    try:
        job = fn()
    except (ActionError, jobs.JobError, caddy.CaddyError) as e:
        raise _hosting_err(e) from None
    return {"job": job["id"], "status": job["status"], "title": job["title"]}


def _call(fn, *args):
    from ..infra import jobs
    from ..infra.actions import ActionError
    try:
        return fn(*args)
    except (ActionError, jobs.JobError, caddy.CaddyError) as e:
        raise _hosting_err(e) from None


@router.get("/hosting")
async def hosting_info():
    """What the New pages need: the app catalogue, how path sites are reached, what is installed, the backup remote."""
    _need_on()
    from ..infra import actions, backups, catalog, docker, hosting, jobs
    from ..infra.build import harness_host

    def collect() -> dict:
        d = docker.info()
        return {"catalog": catalog.listing(), "harness_host": harness_host(config.load_config().get("public_url")),
                "path_sites": caddy.harness_site().exists(), "sites_root": str(hosting.sites_root()),
                "installed": {"docker": bool(d.get("installed") and d.get("running")), "postgres": actions.pg_installed(),
                              "garage": actions.garage_installed()},
                "remote": backups.remote_name(), "remotes": backups.remotes(), "jobs": jobs.recent(10)}
    return await asyncio.to_thread(collect)


class CreateIn(_Text):
    kind: str
    name: Optional[str] = None
    project: Optional[str] = None
    host: Optional[str] = None
    dns: Optional[bool] = None            # site / app with a host: create its DNS record on Cloudflare
    source: Optional[str] = None          # site: empty | folder | port | git
    dir: Optional[str] = None
    port: Optional[int] = None
    repo: Optional[str] = None
    branch: Optional[str] = None
    build: Optional[str] = None
    output: Optional[str] = None
    catalog: Optional[str] = None         # app: an id of the catalogue, or
    compose: Optional[str] = None         # a compose file
    engine: Optional[str] = None          # database: postgres | sqlite
    path: Optional[str] = None
    public: Optional[bool] = None         # bucket


@router.post("/hosting/create")
async def hosting_create(body: CreateIn):
    from ..infra import hosting
    spec = body.model_dump(exclude={"kind"}, exclude_none=True)
    return await asyncio.to_thread(_job, lambda: hosting.start_create(body.kind, spec))


@router.get("/jobs")
async def jobs_recent(target: Optional[str] = None):
    from ..infra import jobs
    return {"jobs": await asyncio.to_thread(jobs.recent, 20, target)}


@router.get("/jobs/{jid}")
async def job_get(jid: str):
    from ..infra import jobs
    job = await asyncio.to_thread(jobs.get, jid)
    if not job:
        raise HTTPException(404, detail={"error": "not_found", "message": "no such job"})
    return job


class IdIn(_Text):
    id: str
    purge: bool = False
    confirm: str = ""
    file: str = ""
    on: Optional[bool] = None


@router.get("/resource/removable")
async def resource_removable(id: str):
    _need_on()
    from ..infra import hosting
    return await asyncio.to_thread(_call, hosting.removable, id)


@router.post("/resource/remove")
async def resource_remove(body: IdIn):
    from ..infra import hosting
    info = await asyncio.to_thread(_call, hosting.removable, body.id)
    if body.confirm.strip() != info["name"]:
        raise HTTPException(400, detail={"error": "confirm", "message": f"type {info['name']} to confirm"})
    return await asyncio.to_thread(_job, lambda: hosting.start("remove", f"Remove {info['name']}", body.id,
                                                               lambda log: hosting.remove(body.id, body.purge, log)))


@router.get("/backups")
async def backups_list(id: str):
    _need_on()
    from ..infra import backups
    return await asyncio.to_thread(_call, backups.listing, id)


@router.post("/backups/run")
async def backups_run(body: IdIn):
    from ..infra import backups, hosting
    await asyncio.to_thread(_call, backups.listing, body.id)         # a resource without backups: 400 now, not a failed job

    def run(log):
        res = backups.backup(body.id, log)
        if not res["ok"]:
            raise RuntimeError(res["error"] or "backup failed")
        return res
    return await asyncio.to_thread(_job, lambda: hosting.start("backup", "Backup", body.id, run))


@router.post("/backups/restore")
async def backups_restore(body: IdIn):
    from ..infra import backups, hosting
    lst = await asyncio.to_thread(_call, backups.listing, body.id)
    if body.file not in [f["name"] for f in lst["files"]]:
        raise HTTPException(404, detail={"error": "not_found", "message": "no such backup"})
    if body.confirm.strip() != body.file:
        raise HTTPException(400, detail={"error": "confirm", "message": "confirm with the name of the backup"})
    return await asyncio.to_thread(_job, lambda: hosting.start("restore", f"Restore {body.file}", body.id,
                                                               lambda log: backups.restore(body.id, body.file, log)))


@router.post("/backups/nightly")
async def backups_nightly(body: IdIn):
    _need_on()
    from ..infra import backups
    return await asyncio.to_thread(_call, backups.set_nightly, body.id, bool(body.on))


class RemoteIn2(BaseModel):
    name: str = ""


@router.put("/backups/remote")
async def backups_remote(body: RemoteIn2):
    _need_on()
    from ..infra import backups
    return await asyncio.to_thread(_call, backups.set_remote, body.name)


@router.post("/backups/remote/test")
async def backups_remote_test(body: RemoteIn2):
    _need_on()
    from ..infra import backups
    return await asyncio.to_thread(_call, backups.test_remote, body.name)


@router.post("/sites/deploy")
async def site_deploy(body: IdIn):
    from ..infra import hosting
    r = await asyncio.to_thread(_call, hosting.site_of, body.id)
    return await asyncio.to_thread(_job, lambda: hosting.start("deploy", f"Deploy {r['recipe']['name']}", body.id,
                                                               lambda log: hosting.deploy_site(body.id, log)))


class GitIn(_Text):
    id: str
    branch: Optional[str] = None
    build: Optional[str] = None


@router.put("/sites/git")
async def site_git(body: GitIn):
    _need_on()
    from ..infra import hosting
    return await asyncio.to_thread(_call, hosting.site_git_settings, body.id, body.branch, body.build, None)


@router.post("/sites/autodeploy")
async def site_autodeploy(body: IdIn):
    _need_on()
    from ..infra import hosting
    res = await asyncio.to_thread(_call, hosting.site_autodeploy, body.id, bool(body.on))
    from .. import bus
    bus.invalidate("infra")
    return res


@router.get("/apps/{name}/env")
async def app_env(name: str):
    _need_on()
    from ..infra import hosting
    return await asyncio.to_thread(_call, hosting.app_env, f"app:local:{name}")


class EnvIn(BaseModel):
    env: dict[str, str]


@router.put("/apps/{name}/env")
async def app_env_put(name: str, body: EnvIn):
    from ..infra import hosting
    await asyncio.to_thread(_call, hosting.app_env, f"app:local:{name}")
    return await asyncio.to_thread(_job, lambda: hosting.start("app-env", f"Settings of {name}", f"app:local:{name}",
                                                               lambda log: hosting.set_app_env(f"app:local:{name}", body.env, log)))


@router.get("/units/{unit}/logs")
async def unit_logs(unit: str, tail: int = 200):
    _need_on()
    from ..infra import hosting
    return {"logs": await asyncio.to_thread(_call, hosting.unit_logs, unit, tail)}


@router.post("/units/{unit}/restart")
async def unit_restart(unit: str):
    _need_on()
    from ..infra import hosting
    return await asyncio.to_thread(_call, hosting.unit_restart, unit)
