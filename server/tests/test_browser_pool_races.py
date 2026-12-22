"""Races of the browser pool."""
from __future__ import annotations

import asyncio
import time

from maxxing import browser
from maxxing.browser import pool as pool_mod, tabs as tabs_mod


def test_tidy_saves_every_profile_when_one_appears_during_the_save(tmp_path, monkeypatch):
    monkeypatch.setattr(browser, "tabs_dir", lambda: tmp_path)
    p = pool_mod.Pool()
    p.tabs("main"); p.tabs("p2")
    monkeypatch.setattr(pool_mod.unit, "server_memory", lambda: (0, 0))

    async def nothing():
        pass
    monkeypatch.setattr(p, "_close_sessions", nothing)
    saved = []
    orig = tabs_mod.Tabs.save

    def save(self):
        saved.append(self.pid)
        time.sleep(0.05)
        return orig(self)
    monkeypatch.setattr(tabs_mod.Tabs, "save", save)

    async def main():
        task = asyncio.create_task(p.tidy())
        await asyncio.sleep(0.02)
        p.tabs("p3")                      # the Browser page lists a profile seen for the first time
        await task
    asyncio.run(main())
    assert saved[:2] == ["main", "p2"]

