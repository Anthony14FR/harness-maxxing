"""Backups of what runs on this server, per resource (Infra -> a resource -> Backups, `maxxing infra backup`):

- a PostgreSQL database: pg_dump -Fc (actions.dump_pg); restore = pg_restore --clean into the same database;
- a SQLite file: an online copy (actions.dump_sqlite); restore = the copy put back (stop its app first);
- a site made here: a .tar.gz of its folder (/srv/sites/<name>); restore = the folder replaced;
- a Docker app made here: a .tar.gz of its folder (compose, .env, data), the app stopped during the copy so that
  its own database files are consistent; restore = the folder replaced, the app started again.

Files: the backup folder of actions.py (root only, 0700), 7 per resource. Before a restore, a fresh backup is made.
Off the server: when `infra_backup_remote` names a set of S3 keys of the vault (S3_<X>_ACCESS_KEY_ID, _SECRET_ACCESS_KEY,
_ENDPOINT, _BUCKET, _REGION: what `maxxing infra bucket create` writes; any S3 service: R2, Garage elsewhere, AWS...),
each new backup is also sent there, under harness-backups/<host name>/. The nightly job (`maxxing infra backup run`)
backs up every database, every site folder made here and the apps marked "every night".
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import hmac
import os
import re
import shutil
import socket
import stat
import subprocess
import tarfile
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from .. import config
from . import actions, docker, registry
from .actions import ActionError

REMOTE_PREFIX = "harness-backups"
KEY_SET_RE = re.compile(r"^S3_[A-Z0-9_]{1,60}\Z")


# ---- which files belong to a resource ------------------------------------------------------------------------------
def _target(rid: str) -> dict:
    """{kind, prefix, ...} of a resource that can be backed up here."""
    if rid.startswith("db:local:postgres:native:"):
        db = rid.split(":", 4)[4]
        return {"kind": "pg", "name": db, "prefix": actions.pg_prefix(db)}
    if rid.startswith("db:local:sqlite:"):
        p = rid.split(":", 3)[3]
        return {"kind": "sqlite", "name": Path(p).name, "path": p, "prefix": actions.sqlite_prefix(p)}
    if rid.startswith("app:local:"):
        name = rid.split(":", 2)[2]
        if not docker.NAME_RE.match(name):
            raise ActionError("not an app of this server", "not_managed")
        return {"kind": "app", "name": name, "dir": docker.apps_dir() / name, "prefix": f"app-{name}"}
    r = registry.resources().get(rid) or {}
    if r.get("kind") == "site":
        from .hosting import _own_folder, site_of
        rec = site_of(rid)["recipe"]
        folder = _own_folder(rec)
        if folder is None:
            raise ActionError("only the folder of a site made by Infra is backed up here (yours lives elsewhere)",
                              "not_managed")
        return {"kind": "site", "name": rec["name"], "dir": folder, "prefix": f"site-{rec['name']}"}
    raise ActionError("this resource has no backup here", "not_managed")


def supported(rid: str) -> bool:
    try:
        _target(rid)
        return True
    except ActionError:
        return False


def _files(prefix: str) -> list[Path]:
    own = re.compile(re.escape(prefix) + r"-\d{8}-\d{4}(?:\d{2})?b?\.(dump|db|tar\.gz)")
    d = actions.backup_dir()
    files = [p for p in d.iterdir() if own.fullmatch(p.name)] if d.is_dir() else []
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def listing(rid: str) -> dict:
    t = _target(rid)
    last = (config.read_json(config.state_dir("infra") / "backups.json", {}) or {}).get(rid)
    meta = docker._meta(t["name"]) if t["kind"] == "app" and (docker.apps_dir() / t["name"]).is_dir() else {}
    return {"id": rid, "kind": t["kind"], "last": last, "nightly": t["kind"] != "app" or bool(meta.get("nightly_backup")),
            "remote": remote_name(),
            "files": [{"name": p.name, "size": p.stat().st_size, "at": int(p.stat().st_mtime)} for p in _files(t["prefix"])]}


# ---- backup --------------------------------------------------------------------------------------------------------
def _tar(src: Path, target: Path, log) -> dict:
    part = target.with_name(f".{target.name}.{os.getpid()}.part")
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh, tarfile.open(fileobj=fh, mode="w:gz", compresslevel=6) as tar:
            tar.add(src, arcname=".", filter=lambda ti: None if ti.name.split("/")[-1] == "node_modules" else ti)
        os.replace(part, target)
        log(f"{target.name}: {target.stat().st_size // 1024} KB")
        return {"ok": True, "file": str(target), "size": target.stat().st_size, "error": None}
    except (OSError, tarfile.TarError) as e:
        part.unlink(missing_ok=True)
        return {"ok": False, "file": None, "size": None, "error": str(e)[:300]}


def _app_running(name: str) -> bool:
    try:
        return any(c.get("state") == "running" for c in docker.app_status(name).get("containers") or [])
    except ActionError:
        return False


def backup(rid: str, log=print, stamp: str | None = None, upload: bool = True) -> dict:
    t = _target(rid)
    actions._backup_root()
    if stamp is None:
        stamp = actions._stamp(seconds=True)
        while any(p.name.startswith(f"{t['prefix']}-{stamp}.") for p in _files(t["prefix"])):
            time.sleep(1)                                # never over the backup of the same second (restore = backup first)
            stamp = actions._stamp(seconds=True)
    if t["kind"] == "pg":
        res = actions.dump_pg(t["name"], stamp)
    elif t["kind"] == "sqlite":
        res = actions.dump_sqlite(rid, t["path"], stamp)
    else:
        target = actions.backup_dir() / f"{t['prefix']}-{stamp}.tar.gz"
        running = t["kind"] == "app" and _app_running(t["name"])
        if running:
            log(f"Stopping {t['name']} during the copy")
            docker._compose(t["name"], "stop", timeout=300)
        try:
            res = _tar(t["dir"], target, log)
        finally:
            if running:
                code, out, err = docker._compose(t["name"], "up", "-d", timeout=600)
                log(f"{t['name']} started again" if code == 0 else "the app did not start again: " + actions._err(out, err))
        if res["ok"]:
            actions._rotate(t["prefix"])
    res = {"id": rid, "name": t["name"], "at": int(time.time()), **{k: res.get(k) for k in ("ok", "file", "size", "error")}}
    if res["ok"] and upload and remote_name():
        try:
            key = push(Path(res["file"]))
            res["remote"] = key
            log(f"Copied off the server: {key}")
        except ActionError as e:
            res["remote_error"] = str(e)
            log(f"Not copied off the server: {e}")
    actions.record_backups([res])
    if not res["ok"]:
        log(f"Backup failed: {res['error']}")
    return res


def set_nightly(rid: str, on: bool) -> dict:
    t = _target(rid)
    if t["kind"] != "app":
        raise ActionError("databases and sites are backed up every night already", "invalid")
    meta = docker._meta(t["name"])
    meta["nightly_backup"] = bool(on)
    docker._save_meta(t["name"], meta)
    if on:
        actions.ensure_backup_job()
    return {"id": rid, "nightly": bool(on)}


def run_all(log=print) -> list[dict]:
    """The nightly job: every database (actions.backup_all), every site folder made here, the apps marked nightly,
    then each new file off the server when a remote is set."""
    stamp = actions._stamp()
    results = actions.backup_all()
    for r in results:
        log(f"{'ok' if r['ok'] else 'FAILED'}  {r['name']}" + ("" if r["ok"] else f"  {r['error']}"))
    for rid, r in registry.resources().items():
        rec = r.get("recipe") or {}
        if r.get("kind") == "site" and rec.get("name") and supported(rid):
            results.append(backup(rid, log, stamp, upload=False))
        elif r.get("kind") == "app" and rid.startswith("app:local:"):
            name = rid.split(":", 2)[2]
            if docker.NAME_RE.match(name) and docker._meta(name).get("nightly_backup"):
                results.append(backup(rid, log, stamp, upload=False))
    if remote_name():
        for r in results:
            if r.get("ok") and r.get("file"):
                try:
                    r["remote"] = push(Path(r["file"]))
                except ActionError as e:
                    r["remote_error"] = str(e)
                    log(f"not copied off the server: {r['name']}: {e}")
    failed = [r for r in results if not r.get("ok") or r.get("remote_error")]
    if failed:
        from .. import feed
        with contextlib.suppress(Exception):
            feed.post(f"Backups: {len(failed)} problem(s)", ", ".join(r["name"] for r in failed)[:300], "error", "infra",
                      "/infra", dedupe=f"backup:{stamp}")
    return results


# ---- restore -------------------------------------------------------------------------------------------------------
def _backup_before(rid: str, f: Path, log) -> dict:
    """The backup of the current state, without losing `f`: the new file makes the rotation remove the oldest one,
    which may be the very copy to restore. A second name, that the rotation does not know, keeps it."""
    hold = f.with_name(f".{f.name}.restore")
    hold.unlink(missing_ok=True)
    os.link(f, hold)
    try:
        return backup(rid, log, upload=False)
    finally:
        os.replace(hold, f)                              # both names still there: a no-op that leaves `hold`
        hold.unlink(missing_ok=True)


def _file_of(t: dict, name: str) -> Path:
    for p in _files(t["prefix"]):
        if p.name == name:
            return p
    raise ActionError(f"no backup named {name} for this resource", "not_found")


def _member(m: tarfile.TarInfo, dest: str) -> tarfile.TarInfo:
    """The "data" filter (no absolute paths, no "..", no device files), with the owner and the permissions the file
    had: an app that runs as its own user (n8n: 1000) must still be able to write its data. No setuid bit."""
    return tarfile.data_filter(m, dest).replace(uid=m.uid, gid=m.gid, mode=m.mode & 0o777, deep=False)


def _safe_extract(archive: Path, dest: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(dest, filter=_member, numeric_owner=True)


def restore(rid: str, name: str, log=print) -> dict:
    t = _target(rid)
    f = _file_of(t, name)
    log("Backing up the current state first")
    before = _backup_before(rid, f, log)
    if not before["ok"]:
        raise ActionError("the backup of the current state failed: nothing was restored (" + (before["error"] or "") + ")",
                          "backup_failed")
    if t["kind"] == "pg":
        log(f"Restoring {f.name} into {t['name']}")
        with open(f, "rb") as fh:                        # opened by root: `postgres` cannot enter the backup folder
            r = subprocess.run(["runuser", "-u", "postgres", "--", "pg_restore", "--clean", "--if-exists", "--no-owner",
                                f"--role={t['name']}", f"--dbname={t['name']}"],
                               stdin=fh, capture_output=True, text=True, errors="replace", timeout=3600)
        if r.returncode != 0:
            raise ActionError("pg_restore failed: " + r.stderr.strip()[-600:] + f" (the state before is in {before['file']})",
                              "restore_failed")
    elif t["kind"] == "sqlite":
        dest = Path(t["path"])
        part = dest.with_name(f".{dest.name}.restore")
        st = dest.stat() if dest.exists() else None      # the copy is root's, 0600: its app could not open it
        part.unlink(missing_ok=True)
        # "x": a new file or nothing. The app can write this folder: never follow a link it put under that name
        with open(f, "rb") as src, open(part, "xb", opener=lambda x, flags: os.open(x, flags, 0o600)) as out:
            shutil.copyfileobj(src, out)
            if st:
                os.fchown(out.fileno(), st.st_uid, st.st_gid)
                os.fchmod(out.fileno(), stat.S_IMODE(st.st_mode) & 0o777)
        os.replace(part, dest)
        for side in ("-wal", "-shm"):
            Path(str(dest) + side).unlink(missing_ok=True)
        log(f"{dest} replaced (restart the app that uses it)")
    else:
        d: Path = t["dir"]
        running = t["kind"] == "app" and _app_running(t["name"])
        if t["kind"] == "app":
            docker._compose(t["name"], "down", timeout=300)
        new = d.with_name(f".{d.name}.restore")
        old = d.with_name(f".{d.name}.old")
        shutil.rmtree(new, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
        new.mkdir(mode=0o700)
        try:
            _safe_extract(f, new)
        except (OSError, tarfile.TarError) as e:
            shutil.rmtree(new, ignore_errors=True)
            if running:
                docker._compose(t["name"], "up", "-d", timeout=600)
            raise ActionError(f"the archive could not be read: {e}", "restore_failed") from None
        d.rename(old)
        new.rename(d)
        shutil.rmtree(old, ignore_errors=True)
        log(f"{d} restored from {f.name}")
        if t["kind"] == "app" and running:
            code, out, err = docker._compose(t["name"], "up", "-d", timeout=600)
            if code != 0:
                raise ActionError("restored, but the app did not start: " + actions._err(out, err), "start_failed")
            log(f"{t['name']} started again")
    return {"id": rid, "restored": f.name, "before": before["file"]}


# ---- off the server (S3, signature v4) -----------------------------------------------------------------------------
def remote_name() -> str | None:
    v = (config.load_config().get("infra_backup_remote") or "").strip()
    return v if KEY_SET_RE.match(v) else None


def _remote_keys(name: str) -> dict[str, str]:
    from .. import vault
    vals = {k: vault.get(f"{name}_{k}") for k in ("ACCESS_KEY_ID", "SECRET_ACCESS_KEY", "ENDPOINT", "BUCKET", "REGION")}
    missing = [k for k in ("ACCESS_KEY_ID", "SECRET_ACCESS_KEY", "ENDPOINT", "BUCKET") if not vals[k]]
    if missing:
        raise ActionError(f"the vault has no {', '.join(name + '_' + k for k in missing)}", "remote_keys")
    return {k: (v or "") for k, v in vals.items()}


def remotes() -> list[str]:
    """The sets of S3 keys in the vault (S3_<X>_ACCESS_KEY_ID + _SECRET_ACCESS_KEY + _ENDPOINT + _BUCKET)."""
    from .. import vault
    names = {s["name"] for s in vault.list_secrets()}
    out = []
    for n in sorted(names):
        if n.startswith("S3_") and n.endswith("_ACCESS_KEY_ID"):
            base = n.removesuffix("_ACCESS_KEY_ID")
            if all(f"{base}_{k}" in names for k in ("SECRET_ACCESS_KEY", "ENDPOINT", "BUCKET")) and KEY_SET_RE.match(base):
                out.append(base)
    return out


def _on_this_server(endpoint: str) -> bool:
    """True when an S3 endpoint is this machine (loopback, localhost, one of its own addresses): a copy there is lost
    with the server."""
    import ipaddress
    from . import probe
    host = (urlsplit(endpoint).hostname or "").lower()
    if host in ("", "localhost") or host.endswith(".localhost") or host == socket.gethostname().lower():
        return True
    try:
        a = ipaddress.ip_address(host)
    except ValueError:
        return False
    return a.is_loopback or a.is_unspecified or host in {i.get("ip") for i in probe.server().get("ips") or []}


def set_remote(name: str | None) -> dict:
    name = (name or "").strip() or None
    if name is not None:
        if not KEY_SET_RE.match(name) or name not in remotes():
            raise ActionError("pick a set of S3 keys of the vault (S3_<NAME>_ACCESS_KEY_ID, …)", "remote_keys")
        if _on_this_server(_remote_keys(name)["ENDPOINT"]):
            raise ActionError("that bucket is on this server: a copy there does not survive the loss of the server",
                              "remote_local")
    config.update_config(infra_backup_remote=name or "")
    return {"remote": name}


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def push(f: Path, name: str | None = None) -> str:
    """PUT the file into the remote bucket (path-style, UNSIGNED-PAYLOAD over HTTPS). Returns the object key."""
    name = name or remote_name()
    if not name:
        raise ActionError("no remote set", "remote_keys")
    k = _remote_keys(name)
    ep = urlsplit(k["ENDPOINT"].rstrip("/"))
    if ep.scheme not in ("https", "http") or not ep.netloc:
        raise ActionError(f"{name}_ENDPOINT is not an http(s) address", "remote_keys")
    region = k["REGION"] or "auto"
    obj = f"{REMOTE_PREFIX}/{socket.gethostname()}/{f.name}"
    path = f"{ep.path}/{quote(k['BUCKET'], safe='')}/{quote(obj, safe='/')}"
    now = dt.datetime.now(dt.UTC)
    amz, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    headers = {"host": ep.netloc, "x-amz-content-sha256": "UNSIGNED-PAYLOAD", "x-amz-date": amz}
    signed = ";".join(sorted(headers))
    canonical = "\n".join(["PUT", path, "", "".join(f"{h}:{headers[h]}\n" for h in sorted(headers)), signed, "UNSIGNED-PAYLOAD"])
    scope = f"{day}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _sign(_sign(_sign(_sign(("AWS4" + k["SECRET_ACCESS_KEY"]).encode(), day), region), "s3"), "aws4_request")
    sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    auth = f"AWS4-HMAC-SHA256 Credential={k['ACCESS_KEY_ID']}/{scope}, SignedHeaders={signed}, Signature={sig}"
    size = f.stat().st_size
    try:
        with open(f, "rb") as fh:
            r = httpx.put(f"{ep.scheme}://{ep.netloc}{path}", content=fh,
                          headers={**headers, "authorization": auth, "content-length": str(size)}, timeout=600)
    except httpx.HTTPError as e:
        raise ActionError(f"upload failed: {type(e).__name__}", "upload_failed") from None
    if r.status_code >= 300:
        code = re.search(r"<Code>([^<]+)</Code>", r.text or "")
        raise ActionError(f"upload refused ({r.status_code}{', ' + code.group(1) if code else ''})", "upload_failed")
    return obj


def test_remote(name: str) -> dict:
    """Send a small file to check the keys (kept: harness-backups/<host>/.check)."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / ".check"
        p.write_text(f"Harness backup check {int(time.time())}\n")
        return {"ok": True, "key": push(p, name)}
