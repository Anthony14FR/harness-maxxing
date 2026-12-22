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


class _Watcher:
    def __init__(self, tabs):
        self.tabs, self.n, self.closed = tabs, 0, []

    async def open_tab(self, url, nav):
        await asyncio.sleep(0.05)
        self.n += 1
        return f"T{self.n}"

    async def close_tab(self, tid, sleep=False):
        self.closed.append(tid)
        self.tabs.gone(tid, keep=sleep)

    async def show(self, tid):
        pass


def test_a_tab_closed_while_it_wakes_up_does_not_come_back(tmp_path, monkeypatch):
    monkeypatch.setattr(browser, "tabs_dir", lambda: tmp_path)
    t = tabs_mod.Tabs("main")
    t.items["k1"] = {"key": "k1", "url": "https://a.example/", "title": "", "by": {"kind": "you"}, "nav": "me",
                     "at": 1.0, "used": 1.0, "asleep": True, "target": None}
    b = type("B", (), {})()
    b.tabs, b.watcher, b.create_lock, b.last_use = t, _Watcher(t), asyncio.Lock(), 0
    p = pool_mod.Pool()
    p._tabs["main"] = t
    p.browsers["main"] = b
    p._changed = lambda: None

    async def main():
        w = asyncio.create_task(p.create(b, {"kind": "you"}, "https://a.example/", "me", key="k1"))
        await asyncio.sleep(0.01)
        await p.close_tab("main", "k1")   # its x clicked while the page is being opened
        await w
    asyncio.run(main())
    assert not t.items
    assert b.watcher.closed == ["T1"]
