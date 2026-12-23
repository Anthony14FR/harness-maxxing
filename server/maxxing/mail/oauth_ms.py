"""Sign-in with Microsoft for Outlook.com / Hotmail / Microsoft 365 mailboxes (OAuth2, XOAUTH2 over IMAP and SMTP).

Microsoft refuses a plain password over IMAP for most of its mailboxes. The owner registers a public client app
in Microsoft Entra (delegated permissions IMAP.AccessAsUser.All, SMTP.Send, offline_access; "Allow public client
flows" on) and puts its Application (client) ID in the Keys vault as `MAIL_MICROSOFT_CLIENT_ID` (not a secret).
The sign-in is the device code flow: a short code typed at microsoft.com/devicelogin, no redirect URL needed.

The refresh token is a Keys vault entry `MAIL_<ID>_MICROSOFT` (JSON, not exposed to sessions), stored in the
account's `password_key` slot; `acc["auth"] == "microsoft"`. Access tokens (about an hour) live in memory only.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import config
from .imap import Bearer, MailError

CLIENT_KEY = "MAIL_MICROSOFT_CLIENT_ID"
TENANT_KEY = "MAIL_MICROSOFT_TENANT"          # optional: consumers / organizations / common / a tenant id
AUTHORITY = "https://login.microsoftonline.com"
SCOPES = "https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send offline_access"
# personal mailboxes, whatever the country: hotmail.de, live.co.uk, outlook.com.br...
CONSUMER_RE = re.compile(r"(?:outlook|hotmail|live|msn|windowslive)\.[a-z]{2,3}(?:\.[a-z]{2})?")
IMAP = ("outlook.office365.com", 993, "ssl")
SMTP = ("smtp-mail.outlook.com", 587, "starttls")
SMTP_WORK = ("smtp.office365.com", 587, "starttls")      # Microsoft 365
HTTP_TIMEOUT_S = 20
MARGIN_S = 300                                 # an access token this close to its end is renewed first

_tokens: dict[str, tuple[str, float, str]] = {}     # account id -> (access token, expiry, refresh token it came from)
_tlock = threading.Lock()
_refresh_lock = config.ProcessLock("mail-microsoft")  # the server and `maxxing mail` may refresh at the same time
_flows: dict[str, dict] = {}                   # sign-ins in progress (the UI polls them by id)
_flock = threading.Lock()


def secret_key(acc_id: str) -> str:
    return "MAIL_" + re.sub(r"[^A-Z0-9]", "_", acc_id.upper())[:50] + "_MICROSOFT"


def is_microsoft(acc: dict) -> bool:
    return acc.get("auth") == "microsoft"


def client_id() -> str:
    from .. import vault
    cid = (vault.get(CLIENT_KEY) or "").strip()
    if not cid:
        raise MailError("microsoft_setup", f"sign-in with Microsoft needs the Application (client) ID of an app "
                                           f"registered in Microsoft Entra, in Settings -> Keys as {CLIENT_KEY} "
                                           "(see the E-mail page documentation)")
    return cid


def tenant_for(address: str) -> str:
    from .. import vault
    t = (vault.get(TENANT_KEY) or "").strip()
    if t:
        return t
    return "consumers" if is_consumer(address) else "organizations"


def is_consumer(address: str) -> bool:
    return bool(CONSUMER_RE.fullmatch(address.rsplit("@", 1)[-1].strip().lower()))


def servers(address: str) -> dict:
    """The server fields of an account: Microsoft's own, never typed."""
    smtp = SMTP if is_consumer(address) else SMTP_WORK
    return {"imap_host": IMAP[0], "imap_port": IMAP[1], "imap_tls": IMAP[2],
            "smtp_host": smtp[0], "smtp_port": smtp[1], "smtp_tls": smtp[2]}


def _post(url: str, data: dict) -> tuple[int, dict]:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded",
                                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"error": f"http_{e.code}"}
    except (OSError, ValueError) as e:
        raise MailError("unreachable", f"Microsoft sign-in server unreachable: {e}") from None


def _authority(tenant: str) -> str:
    return f"{AUTHORITY}/{urllib.parse.quote(tenant)}/oauth2/v2.0"


# ---------------------------------------------------------------- device code flow

def start(address: str, acc_id: str | None = None, label: str = "") -> dict:
    """Ask Microsoft for a code. Returns what the owner needs (code, link, expiry) and the flow id to poll."""
    address = address.strip().lower()
    cid, tenant = client_id(), tenant_for(address)
    code, res = _post(f"{_authority(tenant)}/devicecode", {"client_id": cid, "scope": SCOPES})
    if code != 200 or not res.get("device_code"):
        raise MailError("auth", f"Microsoft refused to start the sign-in: {res.get('error_description') or res.get('error') or code}")
    flow_id = secrets.token_urlsafe(16)
    now = time.time()
    with _flock:
        for k in [k for k, f in _flows.items() if f["expires"] < now]:
            del _flows[k]
        _flows[flow_id] = {"device_code": res["device_code"], "address": address, "acc_id": acc_id, "label": label,
                           "client_id": cid, "tenant": tenant, "interval": int(res.get("interval") or 5),
                           "expires": now + int(res.get("expires_in") or 900), "next": now}
    return {"flow": flow_id, "user_code": res.get("user_code"), "verification_uri": res.get("verification_uri"),
            "expires_in": int(res.get("expires_in") or 900), "interval": int(res.get("interval") or 5),
            "message": res.get("message") or ""}


def poll(flow_id: str) -> dict | None:
    """One check of a flow: None while the owner has not finished, else the token record. Raises when it failed."""
    with _flock:
        f = _flows.get(flow_id)
    if not f:
        raise MailError("invalid", "this sign-in expired or is unknown: start again")
    now = time.time()
    if now > f["expires"]:
        drop(flow_id)
        raise MailError("auth", "the code expired before the sign-in was finished: start again")
    if now < f["next"]:
        return None
    code, res = _post(f"{_authority(f['tenant'])}/token", {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": f["client_id"],
        "device_code": f["device_code"]})
    err = res.get("error")
    if err in ("authorization_pending", "slow_down"):
        f["interval"] += 5 if err == "slow_down" else 0
        f["next"] = time.time() + f["interval"]
        return None
    if code != 200 or not res.get("refresh_token") or not res.get("access_token"):
        drop(flow_id)
        msg = {"authorization_declined": "the sign-in was declined", "expired_token": "the code expired"}.get(err or "")
        raise MailError("auth", f"Microsoft sign-in failed: {msg or res.get('error_description') or err or code}")
    return {"refresh_token": res["refresh_token"], "access_token": res["access_token"],
            "expires": time.time() + int(res.get("expires_in") or 3600), "client_id": f["client_id"],
            "tenant": f["tenant"]}


def flow(flow_id: str) -> dict | None:
    with _flock:
        return _flows.get(flow_id)


def drop(flow_id: str) -> None:
    with _flock:
        _flows.pop(flow_id, None)


def wait(flow_id: str, tick=None) -> dict:
    """Poll until done (the CLI). `tick()` is called between checks."""
    while True:
        rec = poll(flow_id)
        if rec:
            drop(flow_id)
            return rec
        if tick:
            tick()
        time.sleep(1)


# ---------------------------------------------------------------- tokens

def record(rec: dict) -> str:
    """The vault value of a sign-in: never the access token."""
    return json.dumps({"refresh_token": rec["refresh_token"], "client_id": rec["client_id"], "tenant": rec["tenant"],
                       "signed_in": int(time.time())})


def remember(acc_id: str, rec: dict) -> None:
    if rec.get("access_token"):
        with _tlock:
            _tokens[acc_id] = (rec["access_token"], float(rec.get("expires") or 0), rec["refresh_token"])


def forget(acc_id: str) -> None:
    with _tlock:
        _tokens.pop(acc_id, None)


def _stored(acc: dict) -> dict:
    from .. import vault
    raw = vault.get(acc.get("password_key") or "")
    try:
        data = json.loads(raw or "")
    except ValueError:
        data = None
    if not isinstance(data, dict) or not data.get("refresh_token"):
        raise MailError("no_password", f"{acc.get('address')} is not signed in with Microsoft: "
                                       f"sign in again (E-mail page, or `maxxing mail login {acc.get('id')}`)")
    return data


def access_token(acc: dict) -> str:
    with _tlock:
        cur = _tokens.get(acc["id"])
    if cur and cur[1] - MARGIN_S > time.time():
        return cur[0]
    from .. import vault
    with _refresh_lock:
        data = _stored(acc)
        with _tlock:
            cur = _tokens.get(acc["id"])
        if cur and cur[1] - MARGIN_S > time.time() and cur[2] == data["refresh_token"]:
            return cur[0]                         # another thread renewed it meanwhile
        code, res = _post(f"{_authority(data.get('tenant') or tenant_for(acc['address']))}/token", {
            "grant_type": "refresh_token", "client_id": data.get("client_id") or client_id(),
            "refresh_token": data["refresh_token"], "scope": SCOPES})
        if code != 200 or not res.get("access_token"):
            raise MailError("auth", f"Microsoft no longer accepts the sign-in of {acc['address']} "
                                    f"({res.get('error') or code}): sign in again (E-mail page, or "
                                    f"`maxxing mail login {acc['id']}`)")
        rt = res.get("refresh_token") or data["refresh_token"]
        exp = time.time() + int(res.get("expires_in") or 3600)
        from .. import mail
        with mail._lock:                          # the mailbox may have been removed during the call: write nothing then
            if not any(a["id"] == acc["id"] and a.get("password_key") == acc.get("password_key") for a in mail._load()):
                raise MailError("no_account", f"no mailbox {acc['id']}")
            if rt != data["refresh_token"]:       # Microsoft rotates it: keep the newest
                vault.put(acc["password_key"], json.dumps({**data, "refresh_token": rt}), expose=False)
            with _tlock:
                _tokens[acc["id"]] = (res["access_token"], exp, rt)
        return res["access_token"]


def bearer(acc: dict) -> Bearer:
    return Bearer(access_token(acc))
