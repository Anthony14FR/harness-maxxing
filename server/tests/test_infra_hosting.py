"""The hosting panel of Infra (infra/hosting.py, backups.py, jobs.py, catalog.py): create, change, back up and remove
on this server, with fake docker / caddy / git binaries - never the real system."""
import contextlib
import json
import os
import sqlite3
import stat
import subprocess
import tarfile
import time

import pytest

from _org_helpers import client, org  # noqa: F401
from maxxing import config, crons, vault
from maxxing.infra import actions, backups, catalog, docker, hosting, jobs, registry
from maxxing.infra.actions import ActionError

from test_infra_docker import fake_caddy, fake_docker  # noqa: F401


def _wait(jid: str, s: float = 10) -> dict:
    end = time.time() + s
    while time.time() < end:
        j = jobs.get(jid)
        if j and j["status"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("the job did not end")


@pytest.fixture
def on(org):
    config.update_config(infra_page=True)
    return org


# ---- jobs ----------------------------------------------------------------------------------------------------------
def test_a_job_logs_ends_and_refuses_a_second_one_on_the_same_target(on):
    import threading
    go = threading.Event()

    def work(log):
        log("first line\nsecond line")
        go.wait(5)
        return {"answer": 42}
    j = jobs.start("x", "Test", "site:a", work)
    with pytest.raises(jobs.JobError) as e:
        jobs.start("x", "Again", "site:a", lambda log: None)
    assert e.value.code == "busy"
    go.set()
    done = _wait(j["id"])
    assert done["status"] == "done" and done["result"] == {"answer": 42} and done["log"] == ["first line", "second line"]
    failed = _wait(jobs.start("x", "Boom", "site:a", lambda log: 1 / 0)["id"])
    assert failed["status"] == "failed" and "division" in failed["error"]
    assert [x["title"] for x in jobs.recent()][:2] == ["Boom", "Test"]


def test_a_job_cut_by_a_restart_is_interrupted(on):
    jid = "20261223-000000-abcdef"
    config.write_json(jobs._path(jid), {"id": jid, "status": "running", "target": "app:x", "log": []})
    assert jobs.get(jid)["status"] == "interrupted"
    assert jobs.get("../../etc/passwd") is None


def test_the_next_job_can_start_as_soon_as_one_reads_done(on):
    # a page or a script that follows a job acts on "done" at once: the target must be free by then
    for _ in range(50):
        jid = jobs.start("site", "x", "site:local:x", lambda log: {"ok": True})["id"]
        while (jobs.get(jid) or {}).get("status") in (None, "running"):
            pass
        assert jobs.get(jid)["status"] == "done"
        assert jobs.start("site", "y", "site:local:x", lambda log: None, sync=True)["status"] == "done"


# ---- catalogue -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("app_id", list(catalog.APPS))
def test_every_catalogue_app_follows_the_compose_rules(app_id):
    host = "app.example.com"
    compose, env, secret_names, owners = catalog.render(app_id, 8123, host, "Europe/Paris")
    doc, _ = docker.validate(compose, app_id)
    assert 8123 in docker.published_ports(doc)
    for s in doc["services"].values():
        img = s["image"]
        assert ":" in img.rsplit("/", 1)[-1] and not img.endswith(":latest")
    text = compose + json.dumps(env)
    for name in secret_names:
        assert "${" + name + "}" in text or app_id == "nextcloud" and name == "ADMIN_PASSWORD"
    assert all(rel.startswith("data/") for rel in owners)


def test_an_app_that_needs_its_own_address_is_refused_without_one():
    with pytest.raises(ActionError) as e:
        catalog.render("vaultwarden", 8100, None)
    assert e.value.code == "needs_host"
    compose, env, _, _ = catalog.render("n8n", 8100, None)
    assert env["N8N_SECURE_COOKIE"] == "false" and "N8N_HOST" not in env


def test_install_an_app_from_the_catalogue(on, fake_docker, fake_caddy, monkeypatch):
    monkeypatch.setattr(docker, "info", lambda: {"installed": True, "running": True})
    monkeypatch.setattr(hosting, "free_port", lambda: 8105)
    chowned = []
    monkeypatch.setattr("os.chown", lambda p, u, g: chowned.append((str(p), u)))
    job = hosting.start_create("app", {"name": "flows", "catalog": "n8n", "host": "flows.example.com", "project": "acme"},
                               sync=True)
    assert job["status"] == "done", job
    d = docker.apps_dir() / "flows"
    assert "127.0.0.1:8105:5678" in (d / "compose.yaml").read_text()
    assert "N8N_HOST=flows.example.com" in (d / ".env").read_text()
    assert chowned == [(str((d / "data" / "n8n").resolve()), 1000)]
    reg = registry.resources()["app:local:flows"]
    assert reg["recipe"]["source"] == "n8n" and reg["project"] == "acme"
    assert (fake_caddy / "sites" / "flows.caddy").exists()


def test_app_settings_keep_the_secrets_and_recreate(on, fake_docker, fake_caddy, monkeypatch):
    monkeypatch.setattr(docker, "info", lambda: {"installed": True, "running": True})
    monkeypatch.setattr(hosting, "free_port", lambda: 8106)
    assert hosting.start_create("app", {"name": "stats", "catalog": "umami"}, sync=True)["status"] == "done"
    env = hosting.app_env("app:local:stats")
    assert env["secrets"] == ["APP_SECRET", "DB_PASSWORD"] and env["env"] == []
    secret = vault.get("APP_STATS_DB_PASSWORD")
    hosting.set_app_env("app:local:stats", {"TZ": "Europe/Paris"}, print)
    text = (docker.apps_dir() / "stats" / ".env").read_text()
    assert "TZ=Europe/Paris" in text and f"DB_PASSWORD={secret}" in text
    assert "--force-recreate" in fake_docker.read_text()
    with pytest.raises(ActionError):
        hosting.set_app_env("app:local:stats", {"DB_PASSWORD": "x"}, print)
    with pytest.raises(ActionError):
        hosting.set_app_env("app:local:stats", {"BAD": "a\nb"}, print)


def test_a_stopped_app_raises_no_down_alert(on, fake_docker, fake_caddy, monkeypatch):
    monkeypatch.setattr(docker, "info", lambda: {"installed": True, "running": True})
    docker.app_add("kuma", "services:\n  web:\n    image: louislam/uptime-kuma:2\n    ports: ['3001:3001']\n")
    docker.app_action("kuma", "stop")
    assert registry.resources()["app:local:kuma"]["recipe"]["stopped"] is True
    docker.app_action("kuma", "start")
    assert registry.resources()["app:local:kuma"]["recipe"]["stopped"] is False


# ---- sites ---------------------------------------------------------------------------------------------------------
def test_new_empty_site_then_backup_restore_and_remove(on, fake_caddy):
    job = hosting.start_create("site", {"name": "blog", "source": "empty", "host": "blog.example.com"}, sync=True)
    assert job["status"] == "done", job
    root = hosting.sites_root() / "blog"
    assert (root / "index.html").exists()
    rid = job["result"]["id"]
    assert backups.supported(rid)
    first = backups.backup(rid, print)
    assert first["ok"] and first["file"].endswith(".tar.gz")
    (root / "index.html").write_text("changed")
    with tarfile.open(first["file"]) as t:
        assert "./index.html" in t.getnames()
    name = backups.listing(rid)["files"][0]["name"]
    res = backups.restore(rid, name, print)
    assert "online" in (root / "index.html").read_text() and res["before"]
    assert hosting.removable(rid) == {"kind": "site", "name": "blog", "backup": True, "data": str(root)}
    out = hosting.remove(rid, purge=True, log=print)
    assert out["removed"] and not root.exists() and rid not in registry.resources()
    assert not (fake_caddy / "sites" / "blog.caddy").exists()


def test_a_restored_folder_keeps_owners_and_permissions(on, fake_caddy):
    # an app that runs as its own user (n8n: 1000) could not write its data after a restore: everything was root's
    rid = hosting.start_create("site", {"name": "shop", "source": "empty"}, sync=True)["result"]["id"]
    root = hosting.sites_root() / "shop"
    (root / "data").mkdir()
    db = root / "data" / "db.sqlite"
    db.write_text("x")
    root.chmod(0o750)
    (root / "data").chmod(0o2770)
    db.chmod(0o660)
    if os.geteuid() == 0:
        os.chown(root / "data", 1000, 1001)
        os.chown(db, 1000, 1001)

    def state():
        return [(p.stat().st_uid, p.stat().st_gid, oct(p.stat().st_mode & 0o777)) for p in (root, root / "data", db)]
    before = state()
    name = backups.backup(rid, print)["file"].rsplit("/", 1)[1]
    backups.restore(rid, name, print)
    assert state() == before
    assert not (root / "data").stat().st_mode & 0o7000      # setuid, setgid and sticky bits are not put back


def test_a_site_from_git_builds_and_deploys(on, fake_caddy, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=src, check=True, capture_output=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (src / "build.sh").write_text("mkdir -p dist && cat page.txt > dist/index.html\n")
    (src / "page.txt").write_text("v1")
    run("add", ".")
    run("commit", "-qm", "one")
    spec = {"name": "handbook", "source": "git", "repo": "https://example.com/acme/docs.git", "branch": "main",
            "build": "sh build.sh", "output": "dist"}
    s = hosting.check_site(spec)
    s["repo"] = str(src)                                     # a local repository: no network in tests
    job = jobs.start("create-site", "New site: handbook", "site:handbook", lambda log: hosting.create_site(s, log), sync=True)
    assert job["status"] == "done", job["error"]
    out = hosting.sites_root() / "handbook" / "dist" / "index.html"
    assert out.read_text() == "v1"
    rid = job["result"]["id"]
    (src / "page.txt").write_text("v2")
    run("commit", "-qam", "two")
    res = hosting.deploy_site(rid, print)
    assert out.read_text() == "v2" and "two" in res["commit"]
    assert registry.resources()[rid]["recipe"]["git"]["commit"].endswith("two")
    assert hosting.site_rid("handbook") == rid
    hosting.site_git_settings(rid, "main", "sh build.sh && true", None)
    assert registry.resources()[rid]["recipe"]["git"]["build"] == "sh build.sh && true"


@pytest.fixture
def git_site(on, fake_caddy, tmp_path):
    """A site made from a local repository: (resource id, its clone, push(build.sh) = a new commit)."""
    src = tmp_path / "src"
    src.mkdir()

    def push(build):
        (src / "build.sh").write_text(build)
        for a in (["add", "."], ["commit", "-qm", "change"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=src, check=True,
                           capture_output=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=src, check=True)
    push("mkdir -p dist node_modules/pkg && echo v1 > dist/index.html\n")
    s = hosting.check_site({"name": "handbook", "source": "git", "repo": "https://example.com/acme/docs.git",
                            "branch": "main", "build": "sh build.sh", "output": "dist"})
    s["repo"] = str(src)                                     # a local repository: no network in tests
    res = hosting.create_site(s, print)
    return res["id"], hosting.sites_root() / "handbook", push


@pytest.mark.parametrize("build", ["exit 1\n", "true\n"], ids=["build-fails", "nothing-to-publish"])
def test_a_failed_deploy_keeps_the_site_online(git_site, build):
    rid, clone, push = git_site
    push(build)
    with pytest.raises(ActionError):
        hosting.deploy_site(rid, print)
    assert (clone / "dist" / "index.html").read_text() == "v1\n"
    assert (clone / "node_modules" / "pkg").is_dir()
    assert [p.name for p in clone.parent.iterdir()] == ["handbook"]
    push("mkdir -p dist && echo v3 > dist/index.html\n")      # the next good push goes online
    hosting.deploy_site(rid, print)
    assert (clone / "dist" / "index.html").read_text() == "v3\n"


def test_a_site_is_served_while_it_builds(git_site, tmp_path):
    rid, clone, push = git_site
    (clone / "dist" / "old.html").write_text("stale")
    push(f"cat {clone}/dist/index.html > {tmp_path}/seen; ls node_modules >> {tmp_path}/seen\n"
         "mkdir -p dist && echo v2 > dist/index.html\n")
    hosting.deploy_site(rid, print)
    assert (tmp_path / "seen").read_text() == "v1\npkg\n"    # the old page during the build, packages kept for it
    assert [p.name for p in (clone / "dist").iterdir()] == ["index.html"]
    assert (clone / "dist" / "index.html").read_text() == "v2\n" and (clone / "node_modules" / "pkg").is_dir()
    assert [p.name for p in clone.parent.iterdir()] == ["handbook"]


def test_the_served_packages_stay_in_place_during_a_build(git_site, tmp_path):
    rid, clone, push = git_site
    (clone / "node_modules" / "pkg" / "a.js").write_text("a")
    (clone / "node_modules" / "own").symlink_to(clone / "dist")   # a link of an earlier build, to its own folder
    push(f"cat {clone}/node_modules/pkg/a.js > {tmp_path}/seen; mkdir -p dist && echo v2 > dist/index.html\n"
         f"cat node_modules/own/index.html >> {tmp_path}/seen; rm node_modules/pkg/a.js\nexit 1\n")
    with pytest.raises(ActionError):
        hosting.deploy_site(rid, print)
    assert (tmp_path / "seen").read_text() == "av2\n"
    assert (clone / "node_modules" / "pkg" / "a.js").read_text() == "a"


def test_absolute_links_of_a_build_work_once_online(git_site):
    rid, clone, push = git_site
    push('mkdir -p dist assets && echo v2 > dist/index.html && echo logo > assets/logo.txt\n'
         'ln -s "$PWD/assets" dist/assets; ln -s "$PWD/assets/logo.txt" dist/logo.txt; ln -s /etc dist/other\n')
    hosting.deploy_site(rid, print)
    assert (clone / "dist" / "assets" / "logo.txt").read_text() == "logo\n"
    assert (clone / "dist" / "logo.txt").read_text() == "logo\n"
    assert os.readlink(clone / "dist" / "other") == "/etc"


def test_settings_saved_during_a_deploy_are_kept(git_site, monkeypatch):
    rid, clone, push = git_site
    real = hosting._build
    monkeypatch.setattr(hosting, "_build",
                        lambda *a: (real(*a), hosting.site_git_settings(rid, "next", None, None)))
    hosting.deploy_site(rid, print)
    git = hosting.site_of(rid)["recipe"]["git"]
    assert git["branch"] == "next" and git["commit"]


def test_a_waiting_deploy_uses_the_settings_of_its_turn(git_site, monkeypatch):
    rid, clone, push = git_site
    push("mkdir -p dist && echo v2 > dist/index.html\n")
    real = hosting._deploy_lock

    @contextlib.contextmanager
    def lock(name):
        with real(name):                                     # saved while this deploy was waiting
            hosting.site_git_settings(rid, None, "sh build.sh && echo late >> dist/index.html", None)
            yield
    monkeypatch.setattr(hosting, "_deploy_lock", lock)
    hosting.deploy_site(rid, print)
    assert (clone / "dist" / "index.html").read_text() == "v2\nlate\n"


def test_a_deploy_cut_between_two_folders_is_repaired_by_the_next(git_site):
    rid, clone, push = git_site
    os.rename(clone, clone.with_name(".handbook.previous"))
    push("mkdir -p dist && echo v2 > dist/index.html\n")
    hosting.deploy_site(rid, print)
    assert (clone / "dist" / "index.html").read_text() == "v2\n"
    assert [p.name for p in clone.parent.iterdir()] == ["handbook"]


@pytest.mark.parametrize("spec,code", [
    ({"name": "Bad_name", "source": "empty"}, "invalid_name"),
    ({"name": "handbook", "source": "git", "repo": "file:///etc"}, "invalid_repo"),
    ({"name": "handbook", "source": "git", "repo": "https://example.com/x.git", "branch": "--upload-pack=x"}, "invalid_repo"),
    ({"name": "handbook", "source": "git", "repo": "https://example.com/x.git", "output": "../etc"}, "invalid_dir"),
    ({"name": "handbook", "source": "port", "port": 70000}, "invalid_target"),
    ({"name": "handbook", "source": "folder", "dir": "relative"}, "invalid_dir"),
    ({"name": "handbook", "source": "ftp"}, "invalid_target"),
])
def test_a_new_site_is_checked_before_any_job(on, fake_caddy, spec, code):
    with pytest.raises((ActionError, Exception)) as e:
        hosting.check_site(spec)
    assert getattr(e.value, "code", None) == code


def test_autodeploy_makes_a_signed_github_webhook(on, fake_caddy):
    from maxxing import webhooks
    rid = hosting.start_create("site", {"name": "www", "source": "empty"}, sync=True)["result"]["id"]
    with pytest.raises(ActionError):
        hosting.site_autodeploy(rid, True)                    # not a Git site
    hosting._set_recipe(rid, git={"repo": "https://example.com/x.git", "branch": "main", "build": "", "output": "",
                                  "clone": str(hosting.sites_root() / "www")})
    res = hosting.site_autodeploy(rid, True)
    h = webhooks.get(res["hook"])
    assert res["secret"] and h["trigger"]["source"] == "github" and h["action"]["command"] == "maxxing infra site deploy www"
    assert hosting.site_autodeploy(rid, True)["hook"] == res["hook"]
    hosting.site_autodeploy(rid, False)
    with pytest.raises(webhooks.WebhookError):
        webhooks.get(res["hook"])


# ---- databases -----------------------------------------------------------------------------------------------------
def test_remove_a_database_dumps_it_first(on, monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "_psql", lambda sql, db="postgres", timeout=30: (calls.append(sql), (0, "", ""))[1])
    monkeypatch.setattr(actions, "dump_pg", lambda db, stamp=None: {"id": f"db:local:postgres:native:{db}", "name": db,
                                                                     "ok": True, "file": "/x.dump", "size": 1, "error": None})
    vault.put("DB_SHOP_URL", "postgresql://shop:x@127.0.0.1/shop", expose=False)
    registry.declare("db:local:postgres:native:shop", kind="database", name="shop", server="local", vault_keys=["DB_SHOP_URL"])
    hosting.remove("db:local:postgres:native:shop", False, print)
    assert calls[0].startswith('drop database if exists "shop"') and 'drop role if exists "shop";' in calls
    assert vault.get("DB_SHOP_URL") is None and "db:local:postgres:native:shop" not in registry.resources()


def test_a_failed_backup_stops_the_removal(on, monkeypatch):
    monkeypatch.setattr(actions, "dump_pg", lambda db, stamp=None: {"id": "x", "name": db, "ok": False, "file": None,
                                                                     "size": None, "error": "disk full"})
    monkeypatch.setattr(actions, "_psql", lambda *a, **k: pytest.fail("dropped without a backup"))
    with pytest.raises(ActionError) as e:
        hosting.remove("db:local:postgres:native:shop", False, print)
    assert e.value.code == "backup_failed"


def test_the_old_nightly_job_moves_to_the_new_command(org):
    crons.create_job({"name": actions.OLD_BACKUP_JOB, "schedule": "30 3 * * *", "kind": "shell",
                      "command": "maxxing infra db backup"})
    actions.ensure_backup_job()
    jobs_ = [j for j in crons.list_jobs() if "backup" in j["name"].lower()]
    assert [(j["name"], j["command"]) for j in jobs_] == [(actions.BACKUP_JOB, actions.BACKUP_CMD)]


# ---- off the server ------------------------------------------------------------------------------------------------
def test_a_sqlite_restore_never_writes_through_a_link(on, tmp_path, monkeypatch):
    # the app owns the folder of its database: what it puts under the temporary name is not a file to write into
    bk = tmp_path / "bk"
    bk.mkdir(mode=0o700)
    monkeypatch.setattr(actions, "backup_dir", lambda: bk)
    d = tmp_path / "app"
    d.mkdir()
    db, other = d / "app.db", tmp_path / "other"
    with contextlib.closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE t (x)")
        c.execute("INSERT INTO t VALUES (1)")
        c.commit()
    db.chmod(0o640)
    if os.geteuid() == 0:
        os.chown(db, 1234, 1234)
    owner = (db.stat().st_uid, db.stat().st_gid)
    other.write_text("untouched")
    rid = f"db:local:sqlite:{db}"
    b = backups.backup(rid, print, upload=False)
    (d / ".app.db.restore").symlink_to(other)
    backups.restore(rid, os.path.basename(b["file"]), print)
    assert other.read_text() == "untouched"
    assert not db.is_symlink() and not (d / ".app.db.restore").is_symlink()
    st = db.stat()
    assert stat.S_IMODE(st.st_mode) == 0o640 and (st.st_uid, st.st_gid) == owner
    with contextlib.closing(sqlite3.connect(db)) as c:
        assert c.execute("SELECT x FROM t").fetchall() == [(1,)]


def test_a_postgres_restore_gets_the_backup_as_its_input(on, monkeypatch):
    # pg_restore runs as `postgres`, who cannot enter the backup folder (root's, 0700): a path there is refused
    seen = {}

    def run(args, **kw):
        if "pg_dump" in args:
            kw["stdout"].write(b"PGDMP shop")
            return subprocess.CompletedProcess(args, 0, stderr=b"")
        seen.update(args=args, data=kw["stdin"].read())
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    rid = "db:local:postgres:native:shop"
    name = backups.backup(rid, print)["file"].rsplit("/", 1)[1]
    assert backups.restore(rid, name, print)["restored"] == name
    assert seen["data"] == b"PGDMP shop" and "--dbname=shop" in seen["args"]
    assert not [a for a in seen["args"] if str(actions.backup_dir()) in a]


def test_backups_go_to_a_remote_bucket_signed_v4(on, monkeypatch, tmp_path):
    for k, v in (("ACCESS_KEY_ID", "AKID"), ("SECRET_ACCESS_KEY", "SECRET"), ("ENDPOINT", "https://s3.example.com"),
                 ("BUCKET", "keep"), ("REGION", "auto")):
        vault.put(f"S3_KEEP_{k}", v, expose=False)
    assert backups.remotes() == ["S3_KEEP"]
    sent = {}

    class R:
        status_code, text = 200, ""

    def put(url, content, headers, timeout):
        sent.update(url=url, headers=headers, body=content.read())
        return R()
    monkeypatch.setattr(backups.httpx, "put", put)
    backups.set_remote("S3_KEEP")
    f = tmp_path / "pg-shop-20261223-0330.dump"
    f.write_bytes(b"PGDMP")
    key = backups.push(f)
    assert key.endswith("/pg-shop-20261223-0330.dump") and key.startswith("harness-backups/")
    assert sent["url"] == f"https://s3.example.com/keep/{key}" and sent["body"] == b"PGDMP"
    auth = sent["headers"]["authorization"]
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKID/") and "/auto/s3/aws4_request" in auth and "SECRET" not in auth
    with pytest.raises(ActionError):
        backups.set_remote("S3_NOPE")
    vault.put("S3_HERE_ACCESS_KEY_ID", "a", expose=False)
    vault.put("S3_HERE_SECRET_ACCESS_KEY", "b", expose=False)
    vault.put("S3_HERE_BUCKET", "x", expose=False)
    for endpoint in ("http://localhost:3900", "http://[::1]:3900", "http://127.0.0.2:3900"):
        vault.put("S3_HERE_ENDPOINT", endpoint, expose=False)
        with pytest.raises(ActionError) as e:
            backups.set_remote("S3_HERE")
        assert e.value.code == "remote_local"


# ---- API -----------------------------------------------------------------------------------------------------------
def test_api_create_follow_and_remove(client, fake_caddy):
    config.update_config(infra_page=True)
    info = client.get("/api/infra/hosting").json()
    assert {a["id"] for a in info["catalog"]} >= {"n8n", "uptime-kuma"} and info["harness_host"] == "ui.example.com"
    r = client.post("/api/infra/hosting/create", json={"kind": "site", "name": "Bad_name"})
    assert r.status_code == 400 and r.json()["error"] == "invalid_name"
    r = client.post("/api/infra/hosting/create", json={"kind": "site", "name": "notes", "source": "empty"})
    assert r.status_code == 200, r.text
    job = _wait(r.json()["job"])
    assert job["status"] == "done" and client.get(f"/api/infra/jobs/{job['id']}").json()["log"]
    rid = job["result"]["id"]
    assert client.get("/api/infra/backups", params={"id": rid}).json()["files"] == []
    r = client.post("/api/infra/resource/remove", json={"id": rid, "confirm": "wrong"})
    assert r.status_code == 400 and r.json()["error"] == "confirm"
    r = client.post("/api/infra/resource/remove", json={"id": rid, "confirm": "notes", "purge": True})
    assert _wait(r.json()["job"])["status"] == "done"
    assert not (hosting.sites_root() / "notes").exists()
    assert client.get("/api/infra/units/claude-maxxing.service/logs").status_code == 404


def test_the_api_is_closed_while_infra_is_off(client):
    r = client.post("/api/infra/hosting/create", json={"kind": "site", "name": "notes", "source": "empty"})
    assert r.status_code == 409 and r.json()["error"] == "disabled"


def test_restoring_the_oldest_backup_does_not_remove_it(on, fake_caddy):
    # the backup of the current state is one more file: the rotation removed the oldest, the very one to restore
    rid = hosting.start_create("site", {"name": "diary", "source": "empty"}, sync=True)["result"]["id"]
    page = hosting.sites_root() / "diary" / "index.html"
    for i in range(actions.KEEP_BACKUPS):
        page.write_text(f"day {i}")
        f = backups.backup(rid, print, stamp=f"2026120{i + 1}-0330")["file"]
        os.utime(f, (1000 + i, 1000 + i))
    oldest = backups.listing(rid)["files"][-1]["name"]
    backups.restore(rid, oldest, print)
    assert page.read_text() == "day 0"
    assert oldest in [f["name"] for f in backups.listing(rid)["files"]]
    assert not [p.name for p in actions.backup_dir().iterdir() if p.name.startswith(".")]
    backups.backup(rid, print)                              # the next one brings the list back to its size
    assert len(backups.listing(rid)["files"]) == actions.KEEP_BACKUPS


def test_a_failed_backup_before_a_restore_leaves_the_copies_alone(on, fake_caddy, monkeypatch):
    rid = hosting.start_create("site", {"name": "diary", "source": "empty"}, sync=True)["result"]["id"]
    name = backups.backup(rid, print)["file"].rsplit("/", 1)[1]
    monkeypatch.setattr(backups, "_tar", lambda *a: {"ok": False, "file": None, "size": None, "error": "disk full"})
    with pytest.raises(ActionError) as e:
        backups.restore(rid, name, print)
    assert e.value.code == "backup_failed"
    assert [p.name for p in actions.backup_dir().iterdir()] == [name]


def test_stat_mode_of_backups_is_private(on, fake_caddy):
    rid = hosting.start_create("site", {"name": "priv", "source": "empty"}, sync=True)["result"]["id"]
    res = backups.backup(rid, print)
    assert stat.S_IMODE(actions.backup_dir().stat().st_mode) == 0o700
    assert stat.S_IMODE((actions.backup_dir() / res["file"].rsplit("/", 1)[1]).stat().st_mode) == 0o600


def test_the_key_of_an_account_connects_it_at_once(on, client, monkeypatch):  # noqa: F811
    # it only showed at the next period (15 min): "I added the key and nothing happens"
    from maxxing import infra
    ran = []
    monkeypatch.setattr(infra, "refresh_in_background", lambda: ran.append(1))
    config.save_config({**config.load_config(), "infra_page": True})
    assert client.put("/api/secrets/HOSTINGER_API_TOKEN", json={"value": "v-123456789"}).status_code == 200
    assert ran == [1] and infra.is_stale({"generated_at": 1})
    client.put("/api/secrets/HOSTINGER_API_TOKEN", json={"note": "x"})     # not its value
    client.put("/api/secrets/OPENAI_API_KEY", json={"value": "v-123456789"})
    assert ran == [1]
    client.delete("/api/secrets/HOSTINGER_API_TOKEN")
    assert ran == [1, 1]
    config.save_config({**config.load_config(), "infra_page": False})
    client.put("/api/secrets/VERCEL_TOKEN", json={"value": "v-123456789"})
    assert ran == [1, 1]
