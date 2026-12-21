"""Installing an engine by npm (Settings -> Engine -> Install, also the same version again) never rewrites the binary
a session is starting ("Text file busy"): the package goes to a folder beside it, then the folders are swapped."""
from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from maxxing.engines import helper


def _fake_npm(bin_dir: Path, code: int = 0, makes_binary: bool = True) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "node").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "npm").write_text(
        "#!/bin/sh\n"
        f"[ {code} -ne 0 ] && exit {code}\n"
        'while [ "$1" != "--prefix" ]; do shift; done; p="$2"\n'
        + ('mkdir -p "$p/bin" && printf new > "$p/bin/tool"\n' if makes_binary else 'mkdir -p "$p/lib"\n'))
    for f in ("node", "npm"):
        (bin_dir / f).chmod(0o755)


def _engine(home: Path):
    return SimpleNamespace(LABEL="Tool", home=lambda: home,
                           binary=lambda: str(home / "npm" / "bin" / "tool") if (home / "npm" / "bin" / "tool").exists() else None)


def test_a_reinstall_swaps_in_a_new_folder_instead_of_rewriting_the_binary(tmp_path, monkeypatch):
    _fake_npm(tmp_path / "bin")
    monkeypatch.setattr(helper, "node", lambda *a, **k: str(tmp_path / "bin" / "node"))
    home = tmp_path / "home"
    (home / "npm" / "bin").mkdir(parents=True)
    old = home / "npm" / "bin" / "tool"
    old.write_text("old")
    held = os.open(old, os.O_RDONLY)                  # a session still running the old binary
    try:
        before = os.fstat(held).st_ino
        ok, msg = helper.npm_install(_engine(home), "tool@1.0.0", "1.0.0")
        assert ok, msg
        new = home / "npm" / "bin" / "tool"
        assert new.read_text() == "new"
        assert new.stat().st_ino != before            # a new file: the old one was never written over
        assert os.read(held, 10) == b"old"             # the running one keeps its file
    finally:
        os.close(held)
    assert sorted(p.name for p in home.iterdir()) == ["npm"]    # no npm.new-* / npm.old-* left


def test_a_failed_install_leaves_the_installed_engine_as_it_was(tmp_path, monkeypatch):
    _fake_npm(tmp_path / "bin", code=1)
    monkeypatch.setattr(helper, "node", lambda *a, **k: str(tmp_path / "bin" / "node"))
    home = tmp_path / "home"
    (home / "npm" / "bin").mkdir(parents=True)
    (home / "npm" / "bin" / "tool").write_text("old")
    ok, _ = helper.npm_install(_engine(home), "tool@2.0.0", "2.0.0")
    assert not ok
    assert (home / "npm" / "bin" / "tool").read_text() == "old"
    assert sorted(p.name for p in home.iterdir()) == ["npm"]


@pytest.mark.parametrize("atomic", [True, False])
def test_an_install_without_a_binary_keeps_the_working_one(tmp_path, monkeypatch, atomic):
    """npm exits 0 but brought no binary (a platform package skipped, a renamed bin): the failure is reported and
    the engine that worked still works (also with the two renames used without an atomic swap)."""
    if not atomic:
        monkeypatch.setattr(helper, "_exchange", lambda a, b: False)
    _fake_npm(tmp_path / "bin", makes_binary=False)
    monkeypatch.setattr(helper, "node", lambda *a, **k: str(tmp_path / "bin" / "node"))
    home = tmp_path / "home"
    (home / "npm" / "bin").mkdir(parents=True)
    (home / "npm" / "bin" / "tool").write_text("old")
    ok, _ = helper.npm_install(_engine(home), "tool@9.9.9", "9.9.9")
    assert not ok
    assert (home / "npm" / "bin" / "tool").read_text() == "old"
    assert sorted(p.name for p in home.iterdir()) == ["npm"]


def test_an_npm_folder_that_is_a_link_still_installs(tmp_path, monkeypatch):
    """<home>/npm moved to a bigger disk and linked back: the install goes into the folder the link points to."""
    _fake_npm(tmp_path / "bin")
    monkeypatch.setattr(helper, "node", lambda *a, **k: str(tmp_path / "bin" / "node"))
    home = tmp_path / "home"
    home.mkdir()
    real = tmp_path / "disk" / "npm"
    (real / "bin").mkdir(parents=True)
    (real / "bin" / "tool").write_text("old")
    (home / "npm").symlink_to(real)
    ok, msg = helper.npm_install(_engine(home), "tool@1.0.0", "1.0.0")
    assert ok, msg
    assert (home / "npm").is_symlink() and (home / "npm" / "bin" / "tool").read_text() == "new"
    assert sorted(p.name for p in real.parent.iterdir()) == ["npm"]


def test_a_folder_that_cannot_be_swapped_in_is_reported(tmp_path, monkeypatch):
    _fake_npm(tmp_path / "bin")
    monkeypatch.setattr(helper, "node", lambda *a, **k: str(tmp_path / "bin" / "node"))

    def refused(new, d):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(helper, "_swap_in", refused)
    home = tmp_path / "home"
    ok, msg = helper.npm_install(_engine(home), "tool@1.0.0", "1.0.0")
    assert not ok and "Permission denied" in msg


def test_a_crashed_install_leftover_is_cleaned_by_the_next_one(tmp_path, monkeypatch):
    """The server stopped mid-install (restart, out of memory): its npm.new-<pid> / npm.old-<pid> (hundreds of MB)
    are removed by the next install (installs are serialized by engines.install's lock)."""
    _fake_npm(tmp_path / "bin")
    monkeypatch.setattr(helper, "node", lambda *a, **k: str(tmp_path / "bin" / "node"))
    home = tmp_path / "home"
    (home / "npm" / "bin").mkdir(parents=True)
    for name in ("npm.new-999999", "npm.old-999998"):
        (home / name / "node_modules").mkdir(parents=True)
        (home / name / "node_modules" / "big").write_bytes(b"x" * 1024)
    (home / "npm.new-file").write_text("x")
    ok, msg = helper.npm_install(_engine(home), "tool@1.0.0", "1.0.0")
    assert ok, msg
    assert sorted(p.name for p in home.iterdir()) == ["npm"]


def test_a_first_install_creates_the_folder(tmp_path, monkeypatch):
    _fake_npm(tmp_path / "bin")
    monkeypatch.setattr(helper, "node", lambda *a, **k: str(tmp_path / "bin" / "node"))
    home = tmp_path / "home"
    ok, msg = helper.npm_install(_engine(home), "tool@1.0.0", "1.0.0")
    assert ok, msg and (home / "npm" / "bin" / "tool").read_text() == "new"


def test_a_binary_busy_at_start_is_tried_again_then_reported(monkeypatch):
    calls = []

    def busy(*a, **k):
        calls.append(1)
        raise OSError(errno.ETXTBSY, "Text file busy")

    monkeypatch.setattr(helper.sandbox, "popen", busy)
    monkeypatch.setattr(helper.time, "sleep", lambda s: None)
    t = helper.Turn.__new__(helper.Turn)
    t.interrupted, t.errors, t.cwd = False, [], "/"
    t.eng = SimpleNamespace(LABEL="Tool", API_DOMAINS=(), home=lambda: Path("/nonexistent-home"))
    t.run = SimpleNamespace(tid="t1", box=None)
    monkeypatch.setattr(helper.Turn, "argv", lambda self, b: [b])
    t.run_cli("/bin/tool", {})
    assert len(calls) == 5 and t.errors and "could not start" in t.errors[0]
