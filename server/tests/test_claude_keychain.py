"""macOS: Claude Code keeps its `claude login` in the Keychain, the file is only its fallback (issue #247).
A fake /usr/bin/security stands in for the Keychain."""
from __future__ import annotations

import hashlib
import json
import re

import pytest

from maxxing import claude_auth, config, health
from maxxing.engines import claude_code, claude_doctor, claude_mcp

A = {"claudeAiOauth": {"accessToken": "a-access", "refreshToken": "a-refresh", "accountUuid": "uuid-a",
                       "organizationUuid": "org", "subscriptionType": "max"},
     "mcpOAuth": {"s1": {"serverName": "notion", "serverUrl": "https://mcp.example", "accessToken": "m",
                         "expiresAt": 1}}}
B = {"claudeAiOauth": {"accessToken": "b-access", "refreshToken": "b-refresh", "accountUuid": "uuid-b",
                       "organizationUuid": "org", "subscriptionType": "pro"}}


class FakeKeychain:
    def __init__(self):
        self.items: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.refuse_writes = False

    def __call__(self, args, stdin=None):
        self.calls.append(list(args))
        if args[0] == "find-generic-password":
            svc = args[args.index("-s") + 1]
            return (0, self.items[svc] + "\n") if svc in self.items else (44, "")
        if args[0] == "delete-generic-password":
            return (0, "") if self.items.pop(args[args.index("-s") + 1], None) is not None else (44, "")
        if args == ["-i"]:
            assert "a-access" not in stdin and "b-access" not in stdin        # hex only, never the secret in clear
            m = re.fullmatch(r'add-generic-password -U -a "[^"]+" -s "([^"]+)" -X ([0-9a-f]+)\n', stdin)
            assert m, stdin
            if self.refuse_writes:
                return 1, ""
            self.items[m.group(1)] = bytes.fromhex(m.group(2)).decode()
            return 0, ""
        raise AssertionError(args)


@pytest.fixture
def home(mx, monkeypatch):
    """Claude's folder in the test's own HOME, never the server's ~/.claude (mx does not move HOME)."""
    monkeypatch.setenv("HOME", str(mx["tmp"] / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert str(config.claude_dir()).startswith(str(mx["tmp"]))
    return mx


@pytest.fixture
def kc(home, monkeypatch):
    k = FakeKeychain()
    monkeypatch.setattr(claude_auth, "_mac", lambda: True)
    monkeypatch.setattr(claude_auth, "_security", k)
    monkeypatch.setattr(claude_auth, "KEYCHAIN_TTL_S", 0.0)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    claude_auth._keychain.clear()
    yield k
    claude_auth._keychain.clear()


def test_the_entry_is_keyed_to_harness_own_claude_folder(kc, monkeypatch):
    assert claude_auth.keychain_service() == "Claude Code-credentials"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/Users/me/.claude-harness")
    h = hashlib.sha256(b"/Users/me/.claude-harness").hexdigest()[:8]
    assert claude_auth.keychain_service() == f"Claude Code-credentials-{h}"


def test_a_keychain_sign_in_is_seen_without_the_file(kc):
    assert claude_auth.auth_method() == (None, "Not connected")
    kc.items["Claude Code-credentials"] = json.dumps(A)
    method, detail = claude_auth.auth_method()
    assert method == "credentials" and "Keychain" in detail and "Max plan" in detail
    assert claude_auth.plan_name() == "Max"
    assert claude_doctor.sign_in() == ("credentials", "Claude CLI sign-in (macOS Keychain)")
    assert [t["server"] for t in claude_mcp.oauth_tokens()] == ["notion"]
    assert health._oauth_token() == ("a-access", None)
    assert json.loads(claude_code.account_capture()["content"]) == A


def test_the_keychain_wins_over_the_file(kc):
    config.claude_dir().mkdir(parents=True, exist_ok=True)
    claude_auth.credentials_file().write_text(json.dumps(B))
    assert claude_auth.plan_name() == "Pro"                           # the file alone
    kc.items["Claude Code-credentials"] = json.dumps(A)
    assert claude_auth.plan_name() == "Max" and claude_auth.credentials_where() == "keychain"


def test_switching_account_writes_the_keychain(kc):
    kc.items["Claude Code-credentials"] = json.dumps(A)
    claude_code.account_apply({"kind": "file", "content": json.dumps(B)})
    assert json.loads(kc.items["Claude Code-credentials"]) == {**B, "mcpOAuth": A["mcpOAuth"]}   # the MCP sign-ins stay
    assert not claude_auth.credentials_file().exists()                # nothing else written
    assert claude_code.account_same(claude_code.account_capture(), {"kind": "file", "content": json.dumps(B)})
    claude_code.account_clear()                                       # signed out, the MCP sign-ins kept
    assert json.loads(kc.items["Claude Code-credentials"]) == {"mcpOAuth": A["mcpOAuth"]}
    assert claude_auth.auth_method() == (None, "Not connected") and claude_code.account_capture() is None
    assert [t["token"] for t in claude_mcp.oauth_tokens()] == ["m"]


def test_a_keychain_that_refuses_falls_back_to_the_file(kc):
    kc.refuse_writes = True
    claude_code.account_apply({"kind": "file", "content": json.dumps(B)})
    f = claude_auth.credentials_file()
    assert json.loads(f.read_text()) == B and (f.stat().st_mode & 0o777) == 0o600


def test_a_new_login_in_the_keychain_needs_a_new_check(kc):
    kc.items["Claude Code-credentials"] = json.dumps(A)
    claude_auth.record(True, source="test")
    assert claude_auth.status()["checked_at"] is not None
    kc.items["Claude Code-credentials"] = json.dumps(B)               # `claude /login` with another account
    assert claude_auth.status()["checked_at"] is None


def test_hex_output_is_decoded():
    assert claude_auth._keychain_text(json.dumps(A).encode().hex()) == json.dumps(A)
    assert claude_auth._keychain_text("") is None


def test_off_macos_the_keychain_is_never_asked(home, monkeypatch):
    monkeypatch.setattr(claude_auth, "_mac", lambda: False)
    monkeypatch.setattr(claude_auth, "_security", lambda *a, **k: pytest.fail("security called"))
    claude_code.account_apply({"kind": "file", "content": json.dumps(B)})
    assert json.loads(claude_auth.credentials_file().read_text()) == B
    assert claude_auth.auth_method()[0] == "credentials"


def test_a_refused_switch_removes_the_older_keychain_entry(kc):
    kc.items["Claude Code-credentials"] = json.dumps(A)
    kc.refuse_writes = True
    claude_code.account_apply({"kind": "file", "content": json.dumps(B)})
    assert kc.items == {}                                             # A no longer hides the file
    assert json.loads(claude_auth.credentials_text()) == {**B, "mcpOAuth": A["mcpOAuth"]}


def test_a_keychain_that_keeps_the_older_entry_makes_the_switch_fail(kc, monkeypatch):
    from maxxing.engines import accounts
    kc.items["Claude Code-credentials"] = json.dumps(A)
    kc.refuse_writes = True
    real = kc.__call__
    monkeypatch.setattr(claude_auth, "_security", lambda args, stdin=None: (1, "") if args[0] == "delete-generic-password"
                        else real(args, stdin))
    with pytest.raises(accounts.AccountError, match="Keychain"):
        claude_code.account_apply({"kind": "file", "content": json.dumps(B)})
    assert not claude_auth.credentials_file().exists()


def test_a_keychain_that_refuses_the_sign_out_says_so(kc, monkeypatch):
    from maxxing.engines import accounts
    kc.items["Claude Code-credentials"] = json.dumps(A)
    real = kc.__call__
    monkeypatch.setattr(claude_auth, "_security", lambda args, stdin=None: (1, "") if args[0] == "delete-generic-password"
                        else real(args, stdin))
    with pytest.raises(accounts.AccountError, match="Keychain"):
        claude_code.account_clear()


def test_a_sign_in_ending_with_a_newline_stays_in_the_keychain_only(kc):
    claude_auth.write_credentials(json.dumps(B) + "\n")
    assert json.loads(kc.items["Claude Code-credentials"]) == B
    assert not claude_auth.credentials_file().exists()


def test_the_credentials_temp_file_never_follows_a_link(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(claude_auth, "_mac", lambda: False)
    monkeypatch.setattr(claude_auth, "credentials_file", lambda: tmp_path / ".credentials.json")
    victim = tmp_path / "victim.txt"
    victim.write_text("orig")
    (tmp_path / f"..credentials.json.{os.getpid()}.tmp").symlink_to(victim)
    claude_auth.write_credentials(json.dumps(B))
    assert victim.read_text() == "orig"
    assert json.loads((tmp_path / ".credentials.json").read_text()) == B
