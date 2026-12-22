"""Nightly upkeep of the session files (sessions/maintenance.py): a damaged state file never stops the passes."""
from __future__ import annotations

import json

import pytest

from maxxing import config
from maxxing.sessions import maintenance


@pytest.mark.parametrize("raw", ['{"at": "abc"}', '{"retry": 5}', '["not", "an", "object"]', '{"at": 1e999}',
                                 '{"at": 99999999999999, "retry": [1, null, "x"]}'])
def test_a_damaged_state_file_does_not_stop_the_passes(mx, raw):
    path = maintenance._state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw)
    maintenance.run()                                    # raised on every pass before
    st = json.loads(path.read_text())
    assert isinstance(st["at"], float) and st["retry"] == []
