"""Sign-in with Microsoft (mail/oauth_ms.py): the device code flow against a fake Microsoft identity server, XOAUTH2
over IMAP and SMTP (fake servers that take the access token as the password), the refresh token kept in the vault
(never the access token) and rotated, a revoked sign-in reported as an auth error, the API routes."""
from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fake_imap import FakeIMAP
from fake_smtp import FakeSMTP
from maxxing import mail, vault
from maxxing.mail import imap, oauth_ms
from maxxing.mail.imap import MailError
from test_mail_agents import _mail_on

ADDR = "someone@outlook.com"


class FakeMicrosoft:
    """/devicecode and /token of login.microsoftonline.com: `approved` ends the pending state; each refresh gives
    a new access token (and a new refresh token when `rotate`)."""

    def __init__(self):
        self.approved = False
        self.rotate = False
        self.revoked = False
        self.n = 0
        self.calls: list[tuple[str, dict]] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401 - quiet
                pass

            def do_POST(self):  # noqa: N802
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
                outer.calls.append((self.path, form))
                code, body = outer.answer(self.path, form)
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def token(self, rt: str) -> dict:
        self.n += 1
        return {"access_token": f"at-{self.n}", "refresh_token": rt, "expires_in": 3600, "token_type": "Bearer"}

    def answer(self, path: str, f: dict) -> tuple[int, dict]:
        if path.endswith("/devicecode"):
            return 200, {"device_code": "dc-1", "user_code": "ABCD-EFGH", "interval": 1, "expires_in": 900,
                         "verification_uri": "https://microsoft.com/devicelogin"}
        if f.get("grant_type", "").endswith("device_code"):
            if not self.approved:
                return 400, {"error": "authorization_pending"}
            return 200, self.token("rt-1")
        if f.get("grant_type") == "refresh_token":
            if self.revoked:
                return 400, {"error": "invalid_grant", "error_description": "AADSTS70000: revoked"}
            return 200, self.token(f"rt-{self.n + 2}" if self.rotate else f["refresh_token"])
        return 400, {"error": "unsupported"}


@pytest.fixture
def ms(client, monkeypatch):
    _mail_on()
    fake = FakeMicrosoft()
    monkeypatch.setattr(oauth_ms, "AUTHORITY", fake.url)
    vault.put(oauth_ms.CLIENT_KEY, "00000000-0000-0000-0000-000000000001", expose=False)
    yield fake
    fake.srv.shutdown()


@pytest.fixture
def servers(monkeypatch):
    """IMAP and SMTP that take the current access token as the password (fake.n says which one is current)."""
    i = FakeIMAP(ADDR, "at-1", caps="IMAP4rev1 AUTH=XOAUTH2 UIDPLUS MOVE").start()
    s = FakeSMTP(ADDR, "at-1").start()
    monkeypatch.setattr(oauth_ms, "IMAP", ("127.0.0.1", i.port, "none"))
    monkeypatch.setattr(oauth_ms, "SMTP", ("127.0.0.1", s.port, "none"))
    yield i, s
    i.stop()
    s.stop()


def _signed_in(ms: FakeMicrosoft) -> dict:
    st = oauth_ms.start(ADDR)
    assert st["user_code"] == "ABCD-EFGH" and st["verification_uri"].startswith("https://")
    assert oauth_ms.poll(st["flow"]) is None                    # the owner has not typed the code yet
    ms.approved = True
    oauth_ms._flows[st["flow"]]["next"] = 0
    rec = oauth_ms.poll(st["flow"])
    assert rec and rec["access_token"] == "at-1" and rec["tenant"] == "consumers"
    return rec


def test_device_flow_adds_a_mailbox_signed_in_with_xoauth2(ms, servers):
    i, s = servers
    acc, res = mail.add_microsoft_account(ADDR, _signed_in(ms))
    assert res["imap"] == "ok" and res["smtp"] == "ok"
    assert acc["auth"] == "microsoft" and acc["password_key"].endswith("_MICROSOFT")
    stored = json.loads(vault.get(acc["password_key"]))
    assert stored["refresh_token"] == "rt-1" and "access_token" not in stored     # never the access token
    assert any(c.startswith("AUTHENTICATE XOAUTH2") or "XOAUTH2" in c for c in i.commands)
    assert "INBOX" in [f["name"] for f in imap.folders(acc, False)]             # the pooled session signs in too
    assert mail.public(acc)["auth"] == "microsoft" and mail.public(acc)["has_password"]
    imap.forget(acc["id"])


def test_expired_token_is_refreshed_and_the_rotated_refresh_token_kept(ms, servers):
    i, s = servers
    acc, _ = mail.add_microsoft_account(ADDR, _signed_in(ms))
    imap.forget(acc["id"])
    oauth_ms.forget(acc["id"])                                  # the access token is gone (expired, restart)
    ms.rotate = True
    i.password = s.password = "at-2"                            # the servers now want the next token
    assert imap.folders(acc, False)
    assert json.loads(vault.get(acc["password_key"]))["refresh_token"] == "rt-3"
    assert ms.calls[-1][1]["grant_type"] == "refresh_token"
    assert "IMAP.AccessAsUser.All" in ms.calls[-1][1]["scope"]
    imap.forget(acc["id"])


def test_revoked_sign_in_is_an_auth_error_that_says_how_to_fix_it(ms, servers):
    acc, _ = mail.add_microsoft_account(ADDR, _signed_in(ms))
    oauth_ms.forget(acc["id"])
    ms.revoked = True
    with pytest.raises(MailError) as e:
        oauth_ms.access_token(acc)
    assert e.value.code == "auth" and f"maxxing mail login {acc['id']}" in e.value.message


def test_no_client_id_says_where_it_goes(client, ms):
    vault.delete(oauth_ms.CLIENT_KEY)
    r = client.post("/api/mail/microsoft/start", json={"address": ADDR})
    assert r.status_code == 400 and r.json()["error"] == "microsoft_setup"      # the page shows the steps for this code
    with pytest.raises(MailError) as e:
        oauth_ms.start(ADDR)
    assert e.value.code == "microsoft_setup" and oauth_ms.CLIENT_KEY in e.value.message


def test_tenant_follows_the_address():
    for a in ("x@hotmail.fr", "x@Hotmail.de", "x@live.co.uk", "x@outlook.com.br", "x@msn.com"):
        assert oauth_ms.tenant_for(a) == "consumers", a
        assert oauth_ms.servers(a)["smtp_host"] == "smtp-mail.outlook.com"
    for a in ("x@live.acme.example", "x@myoutlook.com", "x@outlook.acme.com"):
        assert oauth_ms.tenant_for(a) == "organizations", a
    assert oauth_ms.servers("x@acme.example")["smtp_host"] == "smtp.office365.com"
    assert oauth_ms.tenant_for("x@acme.example") == "organizations"


def test_microsoft_mailbox_takes_no_password_nor_other_servers(ms, servers):
    acc, _ = mail.add_microsoft_account(ADDR, _signed_in(ms))
    with pytest.raises(MailError):
        mail.update_account(acc["id"], {}, password="x")
    with pytest.raises(MailError):
        mail.update_account(acc["id"], {"imap_host": "evil.example"})
    new, _ = mail.update_account(acc["id"], {"label": "Perso"})
    assert new["label"] == "Perso" and new["auth"] == "microsoft"
    mail.delete_account(acc["id"])
    assert vault.get(acc["password_key"]) is None
    imap.forget(acc["id"])


def test_api_start_then_poll_adds_then_signs_in_again(client, ms, servers):
    r = client.post("/api/mail/microsoft/start", json={"address": ADDR, "label": "Outlook"})
    assert r.status_code == 200, r.text
    flow = r.json()["flow"]
    assert client.post("/api/mail/microsoft/poll", json={"flow": flow}).json() == {"state": "pending"}
    ms.approved = True
    oauth_ms._flows[flow]["next"] = 0
    done = client.post("/api/mail/microsoft/poll", json={"flow": flow, "name": "Alex"}).json()
    assert done["state"] == "done" and done["account"]["auth"] == "microsoft" and done["account"]["label"] == "Outlook"
    assert done["account"]["name"] == "Alex"
    acc_id = done["account"]["id"]
    assert client.post("/api/mail/microsoft/start", json={"address": ADDR}).status_code == 409 or \
        client.post("/api/mail/microsoft/start", json={"address": ADDR}).json()["detail"]["error"] == "exists"
    i, s = servers
    i.password = s.password = f"at-{ms.n + 1}"                  # the new sign-in brings a new token
    r = client.post("/api/mail/microsoft/start", json={"account": acc_id})       # sign in again
    flow = r.json()["flow"]
    oauth_ms._flows[flow]["next"] = 0
    again = client.post("/api/mail/microsoft/poll", json={"flow": flow}).json()
    assert again["state"] == "done" and again["account"]["id"] == acc_id
    assert client.post(f"/api/mail/accounts/{acc_id}/test").json()["imap"] == "ok"
    assert client.post("/api/mail/microsoft/poll", json={"flow": flow}).status_code >= 400      # used up
    imap.forget(acc_id)


def test_signing_in_again_keeps_an_edit_made_during_the_server_test(ms, servers, monkeypatch):
    rec = _signed_in(ms)
    acc, _ = mail.add_microsoft_account(ADDR, rec, label="Before")
    real_test = mail.test

    def slow_test(a, pw):                       # the mailbox is renamed while the servers are being tested
        rows = mail._load()
        mail._save([{**r, "label": "Renamed"} if r["id"] == acc["id"] else r for r in rows])
        return real_test(a, pw)

    monkeypatch.setattr(mail, "test", slow_test)
    new, res = mail.relogin_microsoft(acc["id"], rec)
    assert res["imap"] == "ok" and new["auth"] == "microsoft"
    assert mail.get_account(acc["id"])["label"] == "Renamed"
    imap.forget(acc["id"])


def test_the_microsoft_sign_in_is_kept_from_sessions_like_a_password(ms, servers):
    acc, _ = mail.add_microsoft_account(ADDR, _signed_in(ms))
    assert vault.internal(acc["password_key"])                      # no MCP config, no device form hands it out
    assert not vault.internal(oauth_ms.CLIENT_KEY) and not vault.internal(oauth_ms.TENANT_KEY)
    imap.forget(acc["id"])


def test_a_mailbox_removed_during_a_refresh_leaves_nothing_behind(ms, servers):
    acc, _ = mail.add_microsoft_account(ADDR, _signed_in(ms))
    oauth_ms.forget(acc["id"])
    ms.rotate = True
    started, go = threading.Event(), threading.Event()
    real = oauth_ms._post

    def slow(url, data):
        started.set()
        go.wait(5)
        return real(url, data)

    oauth_ms._post = slow
    errs = []

    def refresh():
        try:
            oauth_ms.access_token(acc)
        except MailError as e:
            errs.append(e.code)

    try:
        t = threading.Thread(target=refresh)
        t.start()
        assert started.wait(5)
        mail.delete_account(acc["id"])                  # removed while Microsoft is answering
        go.set()
        t.join(10)
    finally:
        oauth_ms._post = real
    assert errs == ["no_account"]
    assert vault.get(acc["password_key"]) is None       # the key is not back in the Keys
    assert acc["id"] not in oauth_ms._tokens
