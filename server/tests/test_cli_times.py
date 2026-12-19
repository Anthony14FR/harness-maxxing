"""Times printed by the command line are in the workspace time zone (Settings -> General), not in the server's clock."""
from __future__ import annotations

import os
import time

import pytest

from maxxing import cli, config

AT = 1_800_000_000          # 2027-01-15 08:00 UTC = 17:00 in Tokyo


@pytest.fixture
def tokyo(mx):
    """The server's own clock in UTC and the workspace in Tokyo, so the zone used shows."""
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    config.update_config(timezone="Asia/Tokyo")
    yield
    if previous is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = previous
    time.tzset()


def test_local_time_uses_the_workspace_zone(tokyo):
    assert cli.local_time(AT, "%Y-%m-%d %H:%M") == "2027-01-15 17:00"
    assert cli.local_time(str(AT), "%H:%M") == "17:00"


def test_local_time_falls_back_to_utc_for_an_unknown_zone(tokyo):
    config.update_config(timezone="Nowhere/Atlantis")
    assert cli.local_time(AT, "%H:%M") == "08:00"
