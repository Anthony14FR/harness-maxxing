"""The tiles of the browser screen (noVNC) when several viewers open it at once."""
from __future__ import annotations

import asyncio

from maxxing.browser import vnc


class _Cdp:
    closed = False

    async def call(self, method, params, timeout=5, session=None):
        await asyncio.sleep(0.05)                 # a real devtools round trip
        if method == "Browser.getWindowForTarget":
            return {"windowId": 1}
        return {}


class _Watcher:
    def __init__(self):
        self.cdp = _Cdp()
        self.pages = {"t1": 1, "t2": 2}

    def front(self, nav):
        return {"n1": "t1", "n2": "t2"}.get(nav)

    def nav_of(self, tid):
        return {"t1": "n1", "t2": "n2"}[tid]


def test_two_viewers_joining_one_tile_at_once_kick_the_first_instead_of_failing(tmp_path):
    (tmp_path / "vnc.sock").touch()               # a browser with a single tile
    lay = vnc.Layout(_Watcher(), tmp_path)

    async def go():
        return await asyncio.gather(lay.join(1, "n1"), lay.join(2, "n2"), return_exceptions=True)
    first, second = asyncio.run(go())
    assert first is None and lay.kicks[1].is_set()
    assert second == 0 and lay.tiles == ["n2"]
