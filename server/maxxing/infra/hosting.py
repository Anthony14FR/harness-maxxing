"""The hosting panel of Infra: create, change and remove what runs on THIS server from the page (or `maxxing infra`),
with the same recipes as the chat (caddy.py, docker.py, actions.py). Long work runs as a background job (jobs.py).

- Sites: an empty folder made here (/srv/sites/<name>), an existing folder, a local port, or a Git repository
  (cloned here, optional build command, published folder; "Deploy" pulls and builds again, a GitHub webhook can run it).
- Apps: from the catalogue (catalog.py) or a compose file; Docker installed first when missing. Variables (.env, never
  the generated secrets), update (pull + recreate).
- Databases: PostgreSQL (installed first when missing) or a SQLite file. Buckets: Garage (installed first).
- Remove: a backup first (backups.py), then the recipe's own undo; data is kept unless `purge`.
- The systemd service behind a local site (found by the probe): its logs and a restart.

Every function raises ActionError (code + message) and never prints a secret.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from .. import config
from . import actions, caddy, catalog, docker, jobs, registry
from .actions import ActionError

SITE_SOURCES = ("empty", "folder", "port", "git")
GIT_URL_RE = re.compile(r"^(https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9._~/-]+|git@[A-Za-z0-9.-]+:[A-Za-z0-9._~/-]+)\Z")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}\Z")
REL_RE = re.compile(r"^[A-Za-z0-9._/-]{0,200}\Z")
UNIT_RE = re.compile(r"^[A-Za-z0-9@._-]{1,120}\.service\Z")
APP_PORTS = (8100, 8999)
BUILD_TIMEOUT = 1800


def sites_root() -> Path:
    return Path(os.environ.get("MAXXING_SITES_DIR", "/srv/sites"))


def _need_on() -> None:
    from . import enabled
    if not enabled():
        raise ActionError("turn the Infra page on in Settings -> Features", "disabled")


def _timezone() -> str | None:
    try:
        from .. import workspace_time
        return str(workspace_time.zone())
    except Exception:  # noqa: BLE001 - the app falls back to UTC
        return None


def _refresh() -> None:
    from . import mark_stale, refresh_in_background
    if not refresh_in_background():
        mark_stale()


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def free_port() -> int:
    """A host port for a new app: free now and not owned by another app (a stopped app keeps its port)."""
    taken = docker._declared_ports("")
    for p in range(*APP_PORTS):
        if p not in taken and _port_free(p):
            return p
    raise ActionError(f"no free port between {APP_PORTS[0]} and {APP_PORTS[1]}", "no_port")


def _host(host: str | None) -> str | None:
    h = (host or "").strip().lower().rstrip(".").removeprefix("https://").removeprefix("http://").rstrip("/")
    return h or None


def public_ipv4() -> str | None:
    import ipaddress
    from . import probe
    for i in probe.server().get("ips") or []:
        try:
            a = ipaddress.ip_address(i["ip"])
        except ValueError:
            continue
        if a.version == 4 and a.is_global:
            return i["ip"]
    return None


def point_dns(host: str | None, log) -> dict | None:
    """The DNS record of a new address on Cloudflare (when its zone is there and the token may edit DNS)."""
    if not host:
        return None
    from . import providers
    ip = public_ipv4()
    res = providers.cf_point(host, ip) if ip else {"done": False, "message": "no public IPv4 found"}
    log(("DNS: " if res.get("done") else "DNS not created: ") + str(res.get("message")))
    return res


def _project(project: str | None) -> str | None:
    p = (project or "").strip().strip("/")
    return p or None


# ---- sites ---------------------------------------------------------------------------------------------------------
def _git(args: list[str], cwd: Path | None, log, timeout: int = 600) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout, env=env)
    if r.stdout.strip():
        log(r.stdout.strip()[-2000:])
    if r.returncode != 0:
        raise ActionError("git " + args[0] + " failed: " + (r.stderr.strip()[-600:] or f"exit {r.returncode}"), "git_failed")


def _build(cmd: str, cwd: Path, log) -> None:
    log(f"$ {cmd}")
    try:
        r = subprocess.run(["bash", "-lc", cmd], cwd=cwd, capture_output=True, text=True, errors="replace",
                           timeout=BUILD_TIMEOUT, env={**os.environ, "CI": "1"})
    except subprocess.TimeoutExpired:
        raise ActionError(f"the build took more than {BUILD_TIMEOUT // 60} minutes", "build_failed") from None
    out = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip()
    if out:
        log(out[-6000:])
    if r.returncode != 0:
        raise ActionError(f"the build command failed (exit {r.returncode})", "build_failed")


def _published(clone: Path, output: str) -> Path:
    out = (clone / output).resolve() if output else clone.resolve()
    if not out.is_relative_to(clone.resolve()) or not out.is_dir():
        raise ActionError(f"the published folder {output or '.'} is not a folder of the repository", "invalid_dir")
    return out


def check_site(spec: dict) -> dict:
    """Clean and check a new site before any job starts (a 400 at once, not a failed job)."""
    name = str(spec.get("name") or "").strip().lower()
    source = spec.get("source") or "empty"
    if source not in SITE_SOURCES:
        raise ActionError(f"source: one of {', '.join(SITE_SOURCES)}", "invalid_target")
    out: dict[str, Any] = {"name": name, "source": source, "host": _host(spec.get("host")),
                           "project": _project(spec.get("project")), "dns": bool(spec.get("dns"))}
    caddy.check_name(name, out["project"])
    if not out["host"] and name in caddy.reserved():
        raise ActionError(f"/{name} is used by Harness itself: pick another name or give the site its own address",
                          "reserved_name")
    if source == "folder":
        out["dir"] = str(spec.get("dir") or "").strip()
        if not out["dir"].startswith("/"):
            raise ActionError("give the absolute path of the folder to publish", "invalid_dir")
    elif source == "port":
        try:
            out["port"] = int(spec.get("port"))
        except (TypeError, ValueError):
            raise ActionError("give the local port of the app (1-65535)", "invalid_target") from None
        if not 1 <= out["port"] <= 65535:
            raise ActionError("give the local port of the app (1-65535)", "invalid_target")
    elif source == "git":
        repo, branch = str(spec.get("repo") or "").strip(), str(spec.get("branch") or "main").strip()
        output, build = str(spec.get("output") or "").strip().strip("/"), str(spec.get("build") or "").strip()
        if not GIT_URL_RE.match(repo):
            raise ActionError("the repository: an https:// or git@ address", "invalid_repo")
        if not BRANCH_RE.match(branch) or branch.startswith("-") or ".." in branch:
            raise ActionError("the branch name is not valid", "invalid_repo")
        if not REL_RE.match(output) or ".." in output.split("/"):
            raise ActionError("the published folder: a path inside the repository (dist, build, public...)", "invalid_dir")
        if "\n" in build or len(build) > 500:
            raise ActionError("the build command: one line", "invalid_build")
        out.update(repo=repo, branch=branch, output=output, build=build)
    if source in ("empty", "git") and (sites_root() / name).exists():
        raise ActionError(f"{sites_root() / name} already exists: pick another name", "exists")
    return out


_PLACEHOLDER = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{name}</title></head><body style="font-family:system-ui;display:grid;place-items:center;min-height:90vh">
<div style="text-align:center"><h1>{name}</h1><p>This site is online. Replace this page with your files in
<code>{dir}</code>.</p></div></body></html>
"""


def create_site(s: dict, log) -> dict:
    """s = check_site(...). Returns caddy.add_site's answer (+ the folder)."""
    name, source = s["name"], s["source"]
    made: Path | None = None
    try:
        if source == "empty":
            made = sites_root() / name
            made.mkdir(parents=True)
            (made / "index.html").write_text(_PLACEHOLDER.format(name=name, dir=made))
            log(f"Folder {made} created with a first page")
            res = caddy.add_site(name, root=str(made), host=s["host"], project=s["project"])
        elif source == "folder":
            res = caddy.add_site(name, root=s["dir"], host=s["host"], project=s["project"])
        elif source == "port":
            res = caddy.add_site(name, port=s["port"], host=s["host"], project=s["project"])
        else:
            made = sites_root() / name
            made.parent.mkdir(parents=True, exist_ok=True)
            log(f"Cloning {s['repo']} ({s['branch']})")
            _git(["clone", "--depth", "1", "--branch", s["branch"], "--", s["repo"], str(made)], None, log)
            if s["build"]:
                _build(s["build"], made, log)
            pub = _published(made, s["output"])
            res = caddy.add_site(name, root=str(pub), host=s["host"], project=s["project"])
            _set_recipe(res["id"], git={"repo": s["repo"], "branch": s["branch"], "build": s["build"],
                                        "output": s["output"], "clone": str(made)})
    except Exception:
        if made is not None:
            shutil.rmtree(made, ignore_errors=True)
        raise
    if s["dns"]:
        res["dns"] = point_dns(s["host"], log)
    if made is not None:
        actions.ensure_backup_job()                     # its folder is in the nightly backup
    log(f"Online at {res['url']}")
    _refresh()
    return {**res, "dir": str(made) if made else s.get("dir")}


def _set_recipe(rid: str, **fields: Any) -> dict:
    cur = registry.resources().get(rid)
    if not cur:
        raise ActionError(f"{rid} is not a resource made here", "not_found")
    recipe = {**(cur.get("recipe") or {}), **fields}
    registry.declare(rid, recipe=recipe)
    return recipe


def site_of(rid: str) -> dict:
    """The registry entry of a site made by the recipe (its Caddy file exists)."""
    r = registry.resources().get(rid)
    rec = (r or {}).get("recipe") or {}
    if not r or r.get("kind") != "site" or not rec.get("name") or not rec.get("file"):
        raise ActionError("only a site made from Infra or `maxxing infra site add` can be changed here", "not_managed")
    return {**r, "recipe": rec}


def site_rid(name: str) -> str:
    """The resource id of a site made by the recipe, from its name (`maxxing infra site deploy NAME`)."""
    for rid, r in registry.resources().items():
        if r.get("kind") == "site" and (r.get("recipe") or {}).get("name") == name:
            return rid
    raise ActionError(f"no site named {name} made by Infra (see maxxing infra site list)", "not_found")


@contextlib.contextmanager
def _deploy_lock(name: str):
    """One deploy of a site at a time, also from two processes (two pushes in a row: the second one waits)."""
    with open(config.STATE / f".deploy-{name}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)                   # freed when the file closes
        yield


def _repoint_links(folder: Path, src: Path, dst: Path) -> None:
    """The absolute links in `folder` that lead into `src` lead to the same place in `dst`: a build that runs
    `ln -s "$PWD/assets" dist/assets` still works once its folder has another name."""
    for base, dirs, files in os.walk(folder):
        for link in (Path(base, n) for n in dirs + files):
            if link.is_symlink() and (to := Path(os.readlink(link))).is_absolute() and to.is_relative_to(src):
                link.unlink()
                link.symlink_to(dst / to.relative_to(src))


def _deploy_clone(clone: Path, git: dict, log) -> str:
    """Pull and build in a copy next to the served clone, which takes its place only once everything worked: visitors
    keep the current version during the build and after a failed one. Returns the deployed commit."""
    new, old = (clone.with_name(f".{clone.name}.{x}") for x in ("deploy", "previous"))
    if not clone.exists() and old.is_dir():             # cut between the two renames below
        os.rename(old, clone)
    for d in (new, old):                                # left by a deploy that was cut
        shutil.rmtree(d, ignore_errors=True)
    if not (clone / ".git").is_dir():
        raise ActionError("this site does not come from a Git repository", "not_git")
    try:
        new.mkdir()
        shutil.copystat(clone, new)
        shutil.copytree(clone / ".git", new / ".git", symlinks=True)
        log(f"Pulling {git['repo']} ({git['branch']})")
        _git(["fetch", "--depth", "1", "origin", git["branch"]], new, log)
        _git(["reset", "--hard", "FETCH_HEAD"], new, log)
        if git.get("build"):
            modules = clone / "node_modules"            # copied: the packages are not all downloaded again
            if modules.is_dir() and not modules.is_symlink() and not (new / "node_modules").exists():
                shutil.copytree(modules, new / "node_modules", symlinks=True)
                _repoint_links(new / "node_modules", clone, new)
            _build(git["build"], new, log)
        _published(new, git.get("output") or "")
        head = subprocess.run(["git", "log", "-1", "--format=%h %s"], cwd=new, capture_output=True,
                              text=True).stdout.strip()
        _repoint_links(new, new, clone)
        os.rename(clone, old)
        try:
            os.rename(new, clone)
        except OSError:
            os.rename(old, clone)
            raise
    finally:
        shutil.rmtree(new, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
    return head


def deploy_site(rid: str, log) -> dict:
    with _deploy_lock(site_of(rid)["recipe"]["name"]):
        git = site_of(rid)["recipe"].get("git") or {}   # read once it is our turn: the settings may have changed
        if not git.get("clone"):
            raise ActionError("this site does not come from a Git repository", "not_git")
        head = _deploy_clone(Path(git["clone"]).resolve(), git, log)
        log(f"Deployed: {head}")
        git = site_of(rid)["recipe"].get("git") or git  # a setting saved during the build is kept
        _set_recipe(rid, git={**git, "deployed": int(time.time()), "commit": head[:120]})
    return {"id": rid, "commit": head}


def site_git_settings(rid: str, branch: str | None, build: str | None, output: str | None) -> dict:
    r = site_of(rid)
    git = dict(r["recipe"].get("git") or {})
    if not git:
        raise ActionError("this site does not come from a Git repository", "not_git")
    b = (branch or git["branch"]).strip()
    if not BRANCH_RE.match(b) or b.startswith("-") or ".." in b:
        raise ActionError("the branch name is not valid", "invalid_repo")
    o = (git.get("output") or "") if output is None else output.strip().strip("/")
    if not REL_RE.match(o) or ".." in o.split("/"):
        raise ActionError("the published folder: a path inside the repository", "invalid_dir")
    c = (git.get("build") or "") if build is None else build.strip()
    if "\n" in c or len(c) > 500:
        raise ActionError("the build command: one line", "invalid_build")
    if o != (git.get("output") or ""):
        raise ActionError("the published folder is fixed when the site is created: remove the site and create it again",
                          "invalid_dir")
    return _set_recipe(rid, git={**git, "branch": b, "build": c})


def site_autodeploy(rid: str, on: bool) -> dict:
    """A GitHub webhook (Settings -> Automate) that runs `maxxing infra site deploy NAME` on a push to the branch."""
    from .. import webhooks
    r = site_of(rid)
    git = dict(r["recipe"].get("git") or {})
    if not git:
        raise ActionError("this site does not come from a Git repository", "not_git")
    name = r["recipe"]["name"]
    if not on:
        if git.get("hook"):
            try:
                webhooks.remove(git["hook"])
            except webhooks.WebhookError:
                pass
        _set_recipe(rid, git={**git, "hook": None})
        return {"hook": None}
    if git.get("hook"):
        try:
            h = webhooks.public(webhooks.get(git["hook"]), stats=False)
            return {"hook": h["id"], "url": h.get("url"), "secret": None}
        except webhooks.WebhookError:
            pass
    import secrets as _secrets
    secret = _secrets.token_urlsafe(24)                # GitHub signs every call: given back once, to paste in GitHub
    h = webhooks.create({"name": f"Deploy site {name}", "description": f"Infra: deploy the site {name} on a push",
                         "trigger": {"kind": "in", "source": "github", "filter": {"events": ["push"], "branch": git["branch"]}},
                         "action": {"kind": "shell", "command": f"maxxing infra site deploy {name}", "timeout_s": BUILD_TIMEOUT},
                         "report": "fail"}, secret=secret)
    _set_recipe(rid, git={**git, "hook": h["id"]})
    return {"hook": h["id"], "url": h.get("url"), "secret": secret}


# ---- apps ----------------------------------------------------------------------------------------------------------
def check_app(spec: dict) -> dict:
    name = str(spec.get("name") or "").strip().lower()
    if not docker.NAME_RE.match(name):
        raise ActionError("app names use a-z, 0-9 and -, start with a letter (2-31 characters)", "invalid_name")
    if (docker.apps_dir() / name).exists():
        raise ActionError(f"an app named {name} already exists", "exists")
    host, project = _host(spec.get("host")), _project(spec.get("project"))
    if host:
        caddy.check_name(name, project)
    out: dict[str, Any] = {"name": name, "host": host, "project": project, "dns": bool(spec.get("dns"))}
    if spec.get("catalog"):
        e = catalog.entry(str(spec["catalog"]))
        if e.get("needs_host") and not host:
            raise ActionError(f"{e['name']} needs its own address (a domain or sub-domain pointing to this server)",
                              "needs_host")
        out["catalog"] = str(spec["catalog"])
    else:
        compose = str(spec.get("compose") or "")
        if not compose.strip():
            raise ActionError("pick an app of the catalogue or paste a compose file", "invalid_compose")
        docker.validate(compose, name)                 # every problem at once, before the job
        out["compose"] = compose
    return out


def create_app(s: dict, log) -> dict:
    st = docker.info()
    if not st.get("installed") or not st.get("running"):
        log("Installing Docker (a few minutes)")
        docker.install()
    if s.get("catalog"):
        port = free_port()
        compose, env, secret_names, owners = catalog.render(s["catalog"], port, s["host"], _timezone())
        log(f"{catalog.entry(s['catalog'])['name']} on port {port}: pulling the images and starting")
        res = docker.app_add(s["name"], compose, host=s["host"], port=port, project=s["project"], env=env,
                             secrets_=secret_names, owners=owners, source=s["catalog"], wait=300)
    else:
        log("Pulling the images and starting")
        res = docker.app_add(s["name"], s["compose"], host=s["host"], project=s["project"], wait=300)
    for n in res.get("notes") or []:
        log(n)
    if s["dns"] and res.get("url"):
        res["dns"] = point_dns(s["host"], log)
    log(f"Started{' at ' + res['url'] if res.get('url') else ''}" + ("" if res.get("answering") else
        " (not answering yet: the first start can take a minute)"))
    _refresh()
    return {**res, "id": f"app:local:{s['name']}"}


def _app_name(rid: str) -> str:
    if not rid.startswith("app:local:"):
        raise ActionError("only an app of this server", "not_managed")
    name = rid.split(":", 2)[2]
    docker._need(name)
    return name


def _secret_keys(name: str) -> set[str]:
    meta = docker._meta(name)
    prefix = f"APP_{name.upper().replace('-', '_')}_"
    return {k.removeprefix(prefix) for k in meta.get("vault_keys") or []}


def _read_env(name: str) -> dict[str, str]:
    f = docker.apps_dir() / name / ".env"
    out: dict[str, str] = {}
    for ln in f.read_text(errors="replace").splitlines() if f.exists() else []:
        if "=" in ln and not ln.lstrip().startswith("#"):
            k, v = ln.split("=", 1)
            out[k.strip()] = v
    return out


def app_env(rid: str) -> dict:
    """The app's settings (.env), without the generated secrets (they stay in the vault)."""
    name = _app_name(rid)
    hidden = _secret_keys(name)
    env = _read_env(name)
    return {"name": name, "env": [{"key": k, "value": v} for k, v in env.items() if k not in hidden],
            "secrets": sorted(k for k in env if k in hidden)}


def set_app_env(rid: str, values: dict[str, str], log) -> dict:
    """Replace the plain settings (secrets kept as they are) and recreate the containers."""
    name = _app_name(rid)
    hidden = _secret_keys(name)
    cur = _read_env(name)
    new: dict[str, str] = {k: v for k, v in cur.items() if k in hidden}
    for k, v in values.items():
        if k in hidden:
            raise ActionError(f"{k} is a generated secret: change it in the vault", "invalid_env")
        if not docker.ENV_KEY_RE.match(k) or "\n" in str(v) or "\r" in str(v):
            raise ActionError(f"variable {k}: names use A-Z, 0-9 and _, values one line", "invalid_env")
        new[k] = str(v)
    f = docker.apps_dir() / name / ".env"
    tmp = f.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    os.chmod(tmp, 0o600)
    tmp.write_text("".join(f"{k}={v}\n" for k, v in new.items()))
    os.replace(tmp, f)
    log("Settings saved: recreating the containers")
    code, out, err = docker._compose(name, "up", "-d", "--force-recreate", timeout=600)
    if code != 0:
        raise ActionError("the app did not restart: " + actions._err(out, err), "start_failed")
    return docker.app_status(name)


def update_app(rid: str, log) -> dict:
    name = _app_name(rid)
    log("Pulling the newest images of the same version line")
    code, out, err = docker._compose(name, "pull", "--quiet", timeout=1800)
    if code != 0:
        raise ActionError("pull failed: " + actions._err(out, err), "pull_failed")
    code, out, err = docker._compose(name, "up", "-d", timeout=900)
    if code != 0:
        raise ActionError("the app did not restart: " + actions._err(out, err), "start_failed")
    log("Updated and restarted")
    return docker.app_status(name)


# ---- databases and buckets -----------------------------------------------------------------------------------------
def check_database(spec: dict) -> dict:
    engine = spec.get("engine") or "postgres"
    project = _project(spec.get("project"))
    if engine == "sqlite":
        path = str(spec.get("path") or "").strip()
        if not path.startswith("/"):
            raise ActionError("give the absolute path of the SQLite file", "invalid_file")
        return {"engine": "sqlite", "path": path, "project": project}
    if engine != "postgres":
        raise ActionError("engine: postgres or sqlite", "invalid_engine")
    name = str(spec.get("name") or "").strip().lower()
    if not actions.DB_NAME_RE.match(name):
        raise ActionError("database names use a-z, 0-9 and _, start with a letter (2-41 characters)", "invalid_name")
    return {"engine": "postgres", "name": name, "project": project}


def create_database(s: dict, log) -> dict:
    if s["engine"] == "sqlite":
        res = actions.declare_sqlite(s["path"], s["project"])
        log(f"{res['path']} added; it is backed up every night")
        _refresh()
        return res
    if not actions.pg_installed():
        log("Installing PostgreSQL (listens on this server only)")
        actions.pg_install()
    res = actions.pg_create(s["name"], s["project"])
    log(f"Database {s['name']} created; its address is in the vault as {res['vault_key']}")
    _refresh()
    return res


def check_bucket(spec: dict) -> dict:
    name = str(spec.get("name") or "").strip().lower()
    project = _project(spec.get("project"))
    if not actions.BUCKET_RE.match(name):
        raise ActionError("bucket names use a-z, 0-9 and -, 3 to 63 characters", "invalid_name")
    public = bool(spec.get("public"))
    if public:
        caddy.check_name(name, project)
    return {"name": name, "public": public, "project": project}


def create_bucket(s: dict, log) -> dict:
    if not actions.garage_installed():
        log("Installing Garage (S3 storage on this server)")
        actions.garage_install()
    res = actions.bucket_create(s["name"], s["public"], s["project"])
    log(f"Bucket {s['name']} created; its keys are in the vault ({', '.join(res['vault_keys'][:2])}…)")
    _refresh()
    return res


# ---- remove --------------------------------------------------------------------------------------------------------
def removable(rid: str) -> dict:
    """What removing this resource does (shown before the confirmation): {kind, name, backup, purge_label}."""
    r = registry.resources().get(rid) or {}
    if rid.startswith("app:local:"):
        name = _app_name(rid)
        return {"kind": "app", "name": name, "backup": True, "data": str(docker.apps_dir() / name)}
    if rid.startswith("db:local:postgres:native:"):
        return {"kind": "database", "name": rid.split(":", 4)[4], "backup": True, "data": None}
    if rid.startswith("db:local:sqlite:"):
        return {"kind": "database", "name": Path(rid.split(":", 3)[3]).name, "backup": False, "data": None, "forget": True}
    if rid.startswith("bucket:local:garage:"):
        return {"kind": "bucket", "name": rid.split(":", 3)[3], "backup": False, "data": None}
    if r.get("kind") == "site":
        s = site_of(rid)
        folder = _own_folder(s["recipe"])
        return {"kind": "site", "name": s["recipe"]["name"], "backup": bool(folder), "data": str(folder) if folder else None}
    raise ActionError("this resource cannot be removed from Infra (it was not made here)", "not_managed")


def _own_folder(recipe: dict) -> Path | None:
    """The folder of a site that Infra made (/srv/sites/<name>): the only one a purge may delete."""
    base = sites_root() / recipe.get("name", "")
    d = Path((recipe.get("git") or {}).get("clone") or recipe.get("dir") or "")
    if recipe.get("name") and d and (d == base or d.is_relative_to(base)) and base.is_dir():
        return base
    return None


def remove(rid: str, purge: bool, log) -> dict:
    from . import backups
    info = removable(rid)
    if info.get("backup"):
        log("Backing up first")
        b = backups.backup(rid, log)
        if not b.get("ok"):
            raise ActionError("the backup before removing failed: nothing was removed (" + (b.get("error") or "") + ")",
                              "backup_failed")
    kind, name = info["kind"], info["name"]
    if kind == "app":
        res = docker.app_remove(name, purge=purge)
    elif kind == "site":
        r = site_of(rid)
        git = r["recipe"].get("git") or {}
        if git.get("hook"):
            site_autodeploy(rid, False)
        res = caddy.remove_site(name)
        folder = _own_folder(r["recipe"])
        if purge and folder:
            shutil.rmtree(folder)
            log(f"Folder {folder} deleted")
            res["data_kept"] = None
        else:
            res["data_kept"] = str(folder) if folder else r["recipe"].get("dir")
    elif kind == "database" and info.get("forget"):
        registry.forget(rid)
        res = {"name": name, "removed": True, "note": "the file itself was not touched"}
    elif kind == "database":
        res = pg_drop(name)
    else:
        res = bucket_drop(name)
    log(f"{name} removed")
    _refresh()
    return {**res, "id": rid}


def pg_drop(name: str) -> dict:
    from .. import vault
    if not actions.DB_NAME_RE.match(name) or name == "postgres":
        raise ActionError("only a database made by Infra", "not_managed")
    rid = f"db:local:postgres:native:{name}"
    reg = registry.resources().get(rid) or {}
    code, out, err = actions._psql(f'drop database if exists "{name}" with (force);')
    if code != 0:
        raise ActionError("cannot drop the database: " + actions._err(out, err), "psql_failed")
    actions._psql(f'drop role if exists "{name}";')
    for k in reg.get("vault_keys") or []:
        vault.delete(k)
    registry.forget(rid)
    return {"name": name, "removed": True}


def bucket_drop(name: str) -> dict:
    from .. import vault
    rid = f"bucket:local:garage:{name}"
    reg = registry.resources().get(rid) or {}
    if not reg:
        raise ActionError("only a bucket made by Infra", "not_managed")
    code, out, err = actions._garage("bucket", "delete", "--yes", name, timeout=300)
    if code != 0:
        msg = actions._err(out, err)
        if "not empty" in msg.lower() or "objects" in msg.lower():
            raise ActionError("the bucket still holds files: empty it first (an S3 client, or ask Claude)", "not_empty")
        raise ActionError("garage bucket delete failed: " + msg, "garage_failed")
    actions._garage("key", "delete", "--yes", f"{name}-key")
    if (reg.get("recipe") or {}).get("public"):
        try:
            caddy.remove_site(name)
        except caddy.CaddyError:
            pass
    for k in reg.get("vault_keys") or []:
        vault.delete(k)
    registry.forget(rid)
    return {"name": name, "removed": True}


# ---- the service behind a site -------------------------------------------------------------------------------------
def _known_units() -> set[str]:
    """The systemd units the last snapshot linked to a local site or service (never any unit by name)."""
    from . import load_snapshot
    units: set[str] = set()
    for r in (load_snapshot() or {}).get("resources") or []:
        if r.get("location") != "local":
            continue
        for s in (r.get("details") or {}).get("services") or []:
            u = s.get("unit") if isinstance(s, dict) else None
            if isinstance(u, str) and UNIT_RE.match(u):
                units.add(u)
    return units


def _unit(unit: str) -> str:
    if not UNIT_RE.match(unit or "") or unit not in _known_units():
        raise ActionError("only a service that Infra found behind a site of this server", "not_found")
    if unit in ("claude-maxxing.service", "caddy.service", "ssh.service", "sshd.service"):
        raise ActionError("Harness, Caddy and SSH are not restarted from here", "refused")
    return unit


def unit_logs(unit: str, tail: int = 200) -> str:
    u = _unit(unit)
    r = subprocess.run(["journalctl", "-u", u, "-n", str(max(10, min(int(tail), 2000))), "--no-pager", "-o", "short-iso"],
                       capture_output=True, text=True, errors="replace", timeout=30)
    return (r.stdout or r.stderr)[-(1 << 20):]


def unit_restart(unit: str) -> dict:
    u = _unit(unit)
    r = subprocess.run(["systemctl", "restart", u], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise ActionError(f"restart failed: {r.stderr.strip()[-300:]}", "restart_failed")
    st = subprocess.run(["systemctl", "is-active", u], capture_output=True, text=True, timeout=10).stdout.strip()
    _refresh()
    return {"unit": u, "active": st}


# ---- jobs ----------------------------------------------------------------------------------------------------------
CREATE = {"site": (check_site, create_site, "New site"), "app": (check_app, create_app, "New app"),
          "database": (check_database, create_database, "New database"), "bucket": (check_bucket, create_bucket, "New bucket")}


def start_create(kind: str, spec: dict, sync: bool = False) -> dict:
    _need_on()
    if kind not in CREATE:
        raise ActionError(f"kind: one of {', '.join(CREATE)}", "invalid_kind")
    check, make, title = CREATE[kind]
    s = check(spec)
    label = s.get("name") or Path(s.get("path") or "").name
    return jobs.start(f"create-{kind}", f"{title}: {label}", f"{kind}:{label}", lambda log: make(s, log), sync=sync)


def start(kind: str, title: str, rid: str, fn, sync: bool = False) -> dict:
    _need_on()
    return jobs.start(kind, title, rid, fn, sync=sync)
