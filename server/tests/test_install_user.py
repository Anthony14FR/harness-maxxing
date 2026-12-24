"""Installation without root (install.sh run by a normal user): everything in that user's home, a unit of their own
systemd, this machine only, nothing of the system touched; the server then talks to `systemctl --user` and runs
turns as plain processes. install.sh is sourced with MAXXING_INSTALL_LIB=1: nothing on this machine is changed."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from maxxing import cmd_core, config, deps

ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / "install.sh"


def sh(snippet: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f'MAXXING_INSTALL_LIB=1 source "{INSTALL}"; set +e; {snippet}'],
                          capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin", "HOME": "/root", **env})


def test_user_unit_is_the_users_own():
    out = sh('BIN=/home/u/.local/bin/maxxing WORKSPACE=/home/u/maxxing STATE_DIR=/home/u/.harness-maxxing/state; user_unit_text').stdout
    assert "ExecStart=/home/u/.local/bin/maxxing serve" in out
    assert "Environment=MAXXING_STATE=/home/u/.harness-maxxing/state" in out
    assert "KillMode=process" in out            # a running turn (a plain process there) survives a restart
    assert "WantedBy=default.target" in out
    assert "User=" not in out and "MemoryMax" not in out


def test_a_domain_needs_root():
    r = sh('USERMODE=1 ACCESS=domain DOMAIN=ui.example.com; cfg_get() { :; }; choose_access')
    assert r.returncode != 0 and "ACCESS=domain needs root" in r.stdout + r.stderr
    r = sh('USERMODE=1 ACCESS=; cfg_get() { :; }; choose_access >/dev/null; echo "$ACCESS $BIND"')
    assert r.stdout.split() == ["local", "127.0.0.1"]


def test_missing_packages_are_named_not_installed():
    """Without root nothing is installed: a missing base package stops with the command to type."""
    r = sh('USERMODE=1; pkg_installed() { [ "$1" != git ]; }; apt_get() { echo APT-CALLED; }; user_packages')
    out = r.stdout + r.stderr
    assert r.returncode != 0 and "sudo apt-get install -y git" in out and "APT-CALLED" not in out
    r = sh('USERMODE=1; pkg_installed() { [ "$1" != ffmpeg ]; }; systemctl() { :; }; user_packages')
    assert r.returncode == 0 and "sudo apt-get install -y ffmpeg" in r.stdout


def test_the_sandbox_packages_are_optional_without_root():
    """bubblewrap and socat only serve the Sandbox mode (agent_guard copes without them): their absence warns."""
    for pkg in ("bubblewrap", "socat"):
        r = sh(f'USERMODE=1; pkg_installed() {{ [ "$1" != {pkg} ]; }}; systemctl() {{ :; }}; user_packages')
        assert r.returncode == 0 and f"sudo apt-get install -y {pkg}" in r.stdout, r.stdout + r.stderr


def test_the_users_workspace_is_private(tmp_path):
    """A shared machine is the usual case without root: memory and attachments are not readable by the others."""
    ws = tmp_path / "maxxing"
    r = sh(f'umask 022; USERMODE=1 WORKSPACE={ws} UNIT={tmp_path}/u/harness-maxxing.service; user_unit_text() {{ :; }}; '
           'systemctl() { :; }; service_wait() { :; }; loginctl() { echo yes; }; setup_user_service')
    assert r.returncode == 0, r.stdout + r.stderr
    assert oct(ws.stat().st_mode & 0o777) == "0o700"


def test_the_security_step_is_roots():
    r = sh('USERMODE=1; main --secure')
    assert r.returncode != 0 and "run it as root" in r.stdout + r.stderr


def test_server_talks_to_the_users_systemd(monkeypatch, tmp_path):
    monkeypatch.setattr(cmd_core.mac, "is_mac", lambda: False)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert config.sd() == ["systemctl"]
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert config.user_mode()
    assert config.sd("journalctl") == ["journalctl", "--user"]
    seen = []
    monkeypatch.setattr(cmd_core, "run", lambda cmd, **k: seen.append(cmd) or (0, "active"))
    monkeypatch.setattr(cmd_core, "SYSTEMD_DIR", tmp_path)
    assert cmd_core.systemctl("is-active", cmd_core.SERVICE) == (0, "active")
    assert seen == [["systemctl", "--user", "is-active", "claude-maxxing"]]
    monkeypatch.setattr(cmd_core, "SYSTEMD_DIR", tmp_path / "absent")
    assert cmd_core.systemctl("is-active", cmd_core.SERVICE) == (127, "systemd is not running")
    assert len(seen) == 1


def test_doctor_leaves_the_system_alone(monkeypatch):
    monkeypatch.setattr(cmd_core, "USER_MODE", True)
    monkeypatch.setattr(cmd_core, "_run_ok", lambda *a, **k: (_ for _ in ()).throw(AssertionError("system probed")))
    assert cmd_core.check_security()["level"] == cmd_core.INFO
    assert cmd_core.check_caddy({"public_url": "https://x.example.com"}) is None
    assert cmd_core.check_hardening() is None


def test_components_belong_to_the_user(monkeypatch, tmp_path):
    f = tmp_path / "bin"
    f.write_text("x")
    f.chmod(0o755)
    os.chown(tmp_path, 1000, 1000)
    os.chown(f, 1000, 1000)
    assert deps.foreign_owned(tmp_path) == [str(tmp_path), str(f)] or len(deps.foreign_owned(tmp_path)) == 2
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert deps.foreign_owned(tmp_path) == []
    f.chmod(0o775)                                            # writable by the group: still refused
    assert deps.foreign_owned(tmp_path) == [str(f)]


def test_check_mode_never_turns_on_linger(tmp_path):
    """`install.sh --check` ran `loginctl enable-linger` for a normal user: the check changed the system."""
    log = tmp_path / "loginctl.log"
    fake = f'systemctl() {{ return 1; }}; loginctl() {{ echo "$*" >> "{log}"; }}; sleep() {{ :; }}; '
    sh(fake + 'CHECK_ONLY=1; user_systemd')
    assert not log.exists()
    sh(fake + 'user_systemd')
    assert "enable-linger" in log.read_text()


ASKED = ('USERMODE=1 USER_ONLY=0 ASSUME_YES=0 BIN=/nonexistent/maxxing; has_tty() { return 0; }; '
         'sudo() { echo "SUDO $*"; }; su() { echo "SU $*"; }; ')


def test_a_normal_user_is_asked_before_anything():
    r = sh(ASKED + 'ask_yn() { return 1; }; want_root')
    assert r.returncode == 3 and "nothing was changed" in r.stdout and "SUDO" not in r.stdout
    r = sh(ASKED + 'has_tty() { return 1; }; want_root')
    assert r.returncode == 1 and "sudo -i" in r.stderr


def test_not_asked_when_the_answer_is_known():
    for known in ("USERMODE=0", "USER_ONLY=1", "ASSUME_YES=1", "BIN=/bin/sh"):
        r = sh(ASKED + f'{known}; want_root; echo went-on')
        assert r.stdout.strip() == "went-on", known


@pytest.mark.skipif(not shutil.which("script"), reason="needs script (util-linux) for a terminal")
def test_secrets_of_the_caller_stay_off_the_command_line():
    snippet = (f'MAXXING_INSTALL_LIB=1 source "{INSTALL}"; set +e; ' + ASKED + 'ask_yn() { return 0; }; '
               'sudo() { [ "$1" = -n ] || { echo "SUDO $*"; cat "$WORK/env"; : > "$WORK/env.root"; return 7; }; }; want_root --secure')
    r = subprocess.run(["script", "-qec", f"bash -c {shlex.quote(snippet)}", "/dev/null"], capture_output=True, text=True, timeout=60,
                       env={"PATH": "/usr/bin:/bin", "HOME": "/root", "SHELL": "/bin/bash", "CLAUDE_TOKEN": "sk-secret", "DOMAIN": "ui.example.com"})
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("SUDO"))
    assert "install.sh --secure" in line and "sk-secret" not in line
    assert "sk-secret" in r.stdout and "ui.example.com" in r.stdout
    assert r.returncode == 7                          # the code of the run made as root


def test_the_help_and_the_readme_give_the_user_option():
    """Without --user a normal user is offered root and the run stops on a refusal: the help and the README must name it."""
    usage = sh("usage").stdout
    assert "bash -s -- --user" in usage
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    line = next(ln for ln in readme.splitlines() if ln.startswith("**Without root**"))
    assert "bash -s -- --user" in line
    assert "bash -s -- --user" in (ROOT / "docs" / "user" / "02-installation.md").read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("script"), reason="needs script (util-linux) for a terminal")
def test_going_on_as_root_hands_over_what_the_caller_gave_not_the_user_mode_values(tmp_path):
    """USERMODE forced FIREWALL, SSH_HARDEN, SWAP and SYSTEM_CLOCK to their no-change values before want_root copied the
    caller's variables for root: a first install started by a normal user lost SWAP=1 and SYSTEM_CLOCK=follow."""
    home = tmp_path / "home"
    home.mkdir()
    snippet = ('id() { if [ "$1" = -u ]; then echo 1000; else command id "$@"; fi; }; '
               f'MAXXING_INSTALL_LIB=1 source "{INSTALL}"; set +e; ' + ASKED + 'ask_yn() { return 0; }; '
               'echo "USER $FIREWALL $SSH_HARDEN $SWAP $SYSTEM_CLOCK"; '
               'sudo() { [ "$1" = -n ] || { cat "$WORK/env"; : > "$WORK/env.root"; return 7; }; }; want_root --secure')
    given = {"FIREWALL": "1", "SSH_HARDEN": "1", "SWAP": "1", "SYSTEM_CLOCK": "follow", "TIMEZONE": "Europe/Paris", "ENGINE": "codex", "PORT": "9000"}
    r = subprocess.run(["script", "-qec", f"bash -c {shlex.quote(snippet)}", "/dev/null"], capture_output=True, text=True, timeout=60,
                       env={"PATH": "/usr/bin:/bin", "HOME": str(home), "SHELL": "/bin/bash", **given})
    assert "USER 0 0 0 keep" in r.stdout, "a user installation must keep the no-change values"
    for name, value in given.items():
        assert f"export {name}={value}" in r.stdout, f"{name} given by the caller is not handed to root:\n{r.stdout}"
