"""An engine that exits 0 without ever starting the turn (no init, no result) fails visibly, never a silent turn."""
from __future__ import annotations

import json
import time

from maxxing.engines import claude_code
from maxxing.sessions import runner as runner_mod, store


def _raw(sid: str) -> list[dict]:
    return [json.loads(x) for x in store.log_path(sid).read_text().splitlines() if x.strip()]


def test_an_engine_that_quits_before_starting_the_turn_is_an_error(mx, monkeypatch, tmp_path):
    quiet = tmp_path / "quiet-claude.sh"
    quiet.write_text("#!/bin/sh\nhead -n 1 >/dev/null\nexit 0\n")   # reads the message, prints nothing, exit 0
    quiet.chmod(0o755)
    monkeypatch.setattr(claude_code, "claude_bin", lambda: str(quiet))
    meta = store.new_meta("", "quiet")
    meta["queue"] = [{"text": "hello", "attachments": [], "source": "web", "kind": "user", "at": time.time()}]
    meta["state"] = "running"
    store.create(meta)
    runner_mod.Runner(meta["id"]).run()
    done = [e for e in _raw(meta["id"]) if e.get("type") == "mx_done"]
    assert done and done[-1]["code"] != 0 and "ended before starting the turn" in done[-1]["stderr"]
    assert store.read(meta["id"])["error"]
