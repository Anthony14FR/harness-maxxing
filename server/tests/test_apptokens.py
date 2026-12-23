"""App tokens (apptokens.py): pairing, the route list, no CSRF header for a Bearer, revocation (requests + streams)."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from maxxing import apptokens, security
from maxxing.api import sessions as sessions_api
from maxxing.sessions import store


@pytest.fixture()
def owner(mx):
    from maxxing.app import create_app
    security.set_password("correct horse battery")
    with TestClient(create_app()) as c:
        c.cookies.set(security.COOKIE, security.make_cookie())
        c.headers["X-Maxxing"] = "1"
        yield c


def _app(owner, name="Mod") -> tuple[str, str]:
    code = owner.post("/api/apps/invite", json={"name": name}).json()["code"]
    owner.cookies.clear()
    r = owner.post("/api/apps/pair", json={"code": code.lower()}, headers={"X-Maxxing": ""})
    assert r.status_code == 200, r.text
    owner.cookies.set(security.COOKIE, security.make_cookie())
    return r.json()["app_id"], r.json()["token"]


def _bare(owner) -> TestClient:
    """The same app, without the cookie nor the CSRF header."""
    c = TestClient(owner.app)
    return c


def test_pair_once_then_token_works_without_csrf(owner):
    aid, tok = _app(owner)
    assert tok.startswith("hmx_app_")
    c = _bare(owner)
    h = {"Authorization": f"Bearer {tok}"}
    assert c.get("/api/sessions", headers=h).status_code == 200
    r = c.post("/api/tasks", headers=h, json={"title": "from the game"})
    assert r.status_code in (200, 201), r.text
    lst = owner.get("/api/apps").json()["apps"]
    assert [a["id"] for a in lst] == [aid] and lst[0]["name"] == "Mod" and "token_hash" not in lst[0]


def test_code_used_twice_or_wrong(owner):
    code = owner.post("/api/apps/invite", json={}).json()["code"]
    c = _bare(owner)
    assert c.post("/api/apps/pair", json={"code": code}).status_code == 200
    assert c.post("/api/apps/pair", json={"code": code}).status_code == 410
    assert c.post("/api/apps/pair", json={"code": "ZZZZZZZZ"}).status_code == 400


def test_expired_code(owner, monkeypatch):
    code = owner.post("/api/apps/invite", json={}).json()["code"]
    d = json.loads(apptokens._path().read_text())
    d["invites"][0]["expires"] = 1.0 + __import__("time").time() - apptokens.INVITE_TTL - 10
    apptokens._path().write_text(json.dumps(d))
    assert _bare(owner).post("/api/apps/pair", json={"code": code}).status_code == 410


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/files/list?path=/"), ("GET", "/api/secrets"), ("GET", "/api/settings"),
    ("GET", "/api/apps"), ("POST", "/api/apps/invite"), ("DELETE", "/api/workspace/projects/general"),
    ("GET", "/api/mcp"),
])
def test_routes_outside_the_list_are_refused(owner, method, path):
    _, tok = _app(owner)
    r = _bare(owner).request(method, path, headers={"Authorization": f"Bearer {tok}"}, json={} if method != "GET" else None)
    assert r.status_code in (403, 404), (path, r.status_code, r.text)
    if r.status_code == 404:                      # an unknown route of this build: never a 200
        assert r.json().get("error") != "ok"


def test_unknown_or_revoked_token(owner):
    aid, tok = _app(owner)
    c = _bare(owner)
    assert c.get("/api/sessions", headers={"Authorization": "Bearer hmx_app_nope"}).status_code == 401
    assert owner.delete(f"/api/apps/{aid}").json() == {"ok": True}
    assert c.get("/api/sessions", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    assert c.post("/api/tasks", headers={"Authorization": f"Bearer {tok}"}, json={"title": "x"}).status_code == 401


def test_cookie_still_needs_csrf(owner):
    owner.headers.pop("X-Maxxing")
    assert owner.post("/api/tasks", json={"title": "x"}).status_code == 403


def test_approval_always_refused_for_an_app(owner):
    _, tok = _app(owner)
    r = _bare(owner).post("/api/approvals/abc", headers={"Authorization": f"Bearer {tok}"},
                          json={"decision": "allow", "always": True})
    assert r.status_code == 403 and r.json()["error"] == "app_scope"


def test_an_app_only_switches_an_agent_on_or_off(owner):
    assert owner.post("/api/workspace/projects", json={"name": "acme"}).status_code == 200
    assert owner.post("/api/workspace/projects/acme/topics", json={"name": "blog"}).status_code == 200
    assert owner.put("/api/settings", json={"agents_page": True}).status_code == 200
    assert owner.post("/api/agents", json={"topic_path": "projects/acme/topics/blog", "name": "helper"}).status_code < 300
    _, tok = _app(owner)
    c, h, url = _bare(owner), {"Authorization": f"Bearer {tok}"}, "/api/agents/acme/blog/helper"
    assert c.patch(url, headers=h, json={"enabled": False}).json()["enabled"] is False
    for body in ({}, {"permission_mode": "bypass"}, {"enabled": True, "permission_mode": "bypass"}):
        r = c.patch(url, headers=h, json=body)
        assert r.status_code == 403 and r.json()["error"] == "app_scope", body


class _Req:
    def __init__(self, tok: str):
        self.cookies = {}
        self.headers = {"authorization": f"Bearer {tok}"}

    async def is_disconnected(self) -> bool:
        return False


def test_session_stream_closes_when_the_app_is_revoked(owner):
    aid, tok = _app(owner)
    meta = store.new_meta("", "Stream")
    store.create(meta)
    log = store.log_path(meta["id"])
    log.write_text(json.dumps({"type": "mx_user", "text": "first", "attachments": [], "at": 1.0}) + "\n")
    size = store.log_size(meta["id"])

    async def run():
        gen = sessions_api._sse(meta["id"], size, _Req(tok))
        assert (await gen.__anext__()).startswith("retry:")
        apptokens.revoke(aid)
        with open(log, "a") as f:
            f.write(json.dumps({"type": "mx_user", "text": "SECRET", "attachments": [], "at": 2.0}) + "\n")
        out = []

        async def drain():
            async for f in gen:
                out.append(f)
        try:
            await asyncio.wait_for(drain(), 5)
        except asyncio.TimeoutError:
            out.append("<still open>")
        return out
    frames = asyncio.run(run())
    assert "<still open>" not in frames and not any("SECRET" in f for f in frames)


def test_every_allowed_route_exists(owner):
    routes = {(m.upper(), path) for path, ops in owner.app.openapi()["paths"].items() for m in ops}
    missing = [x for x in apptokens.ALLOWED if x not in routes]
    assert not missing, missing


def test_an_app_reads_an_agent_without_its_webhook_addresses(owner):
    assert owner.post("/api/workspace/projects", json={"name": "acme"}).status_code == 200
    assert owner.post("/api/workspace/projects/acme/topics", json={"name": "blog"}).status_code == 200
    assert owner.put("/api/settings", json={"agents_page": True}).status_code == 200
    assert owner.post("/api/agents", json={"topic_path": "projects/acme/topics/blog", "name": "helper"}).status_code < 300
    assert owner.post("/api/agents/acme/blog/helper/webhook", json={"kind": "generic", "unsigned": True}).status_code < 300
    url = "/api/agents/acme/blog/helper"
    mine = owner.get(url).json()["webhooks"]
    assert mine and "/api/hooks/" in mine[0]["url"]                      # the owner still sees it
    _, tok = _app(owner)
    c, h = _bare(owner), {"Authorization": f"Bearer {tok}"}
    for r in (c.get(url, headers=h), c.patch(url, headers=h, json={"enabled": False})):
        assert r.status_code == 200 and "/api/hooks/" not in r.text
        assert [w["id"] for w in r.json()["webhooks"]] == [mine[0]["id"]]
    assert "/api/hooks/" not in c.get("/api/agents", headers=h).text


@pytest.mark.parametrize("extra", [{"prepare": "touch ran"}, {"copy_env": True}, {"remember": True}])
def test_an_app_never_sets_how_a_copy_is_made(owner, extra):
    # `prepare` is a shell command the server runs: an app key has no terminal and changes no setting
    _, tok = _app(owner)
    r = _bare(owner).post("/api/sessions", headers={"Authorization": f"Bearer {tok}"},
                          json={"path": "projects/general/topics/inbox", "worktree": {"repo": "/nowhere", **extra}})
    assert r.status_code == 403 and "app_scope" in r.text, r.text
