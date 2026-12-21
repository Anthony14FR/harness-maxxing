"""Files routes doing less work: the root and the allowed folders resolved once per /stat request, the search sorting
only the names that match, identical listings in flight shared."""
from __future__ import annotations

import asyncio
import os
import random
import time

from maxxing.api import files as files_api


def test_stat_resolves_the_root_and_the_allowed_folders_once(client, mx, monkeypatch):
    root = mx["files"]
    (root / "in").mkdir()
    (root / "out").mkdir()
    for i in range(5):
        (root / "in" / f"{i}.png").write_bytes(b"x")
    (root / "out" / "x.png").write_bytes(b"x")
    os.symlink(root / "out" / "x.png", root / "in" / "link.png")
    calls = {"n": 0}
    real = files_api._root

    def counting():
        calls["n"] += 1
        return real()
    monkeypatch.setattr(files_api, "_root", counting)
    paths = [str(root / "in" / f"{i}.png") for i in range(5)] + [
        str(root / "in" / "link.png"), str(root / "out" / "x.png"), str(root / "in" / ".." / "out" / "x.png")]
    got = client.post("/api/files/stat", json={"paths": paths, "within": [str(root / "nope"), str(root / "in")]}).json()
    assert calls["n"] == 1
    m = got["mtimes"]
    assert all(m[p] is not None for p in paths[:5])
    assert m[paths[5]] is None and m[paths[6]] is None and m[paths[7]] is None   # a link out, outside, `..`
    # each path still alone: the same answers as confined() one by one
    for p in paths:
        try:
            one = files_api.confined(p, [str(root / "nope"), str(root / "in")]).stat().st_mtime
        except Exception:  # noqa: BLE001
            one = None
        assert m[p] == one


def test_stat_keeps_the_error_of_an_allowed_folder_outside_the_root(mx):
    root = mx["files"]
    (root / "a.png").write_bytes(b"x")
    # the first allowed folder is outside the files root: every path is refused, as confined() does
    assert files_api._stat([str(root / "a.png")], ["/etc", str(root)])["mtimes"] == {str(root / "a.png"): None}
    assert files_api._stat([str(root / "a.png")], [str(root), "/etc"])["mtimes"][str(root / "a.png")] is not None


def test_search_files_gives_the_same_order_as_sorting_everything():
    rnd = random.Random(7)
    for _ in range(200):
        n = rnd.choice([3, 50, 64, 65, 300])
        names = [rnd.choice(["ab", "x", "AB", "zz", "q"]) + str(rnd.randrange(10_000)) for _ in range(n)]
        for term in ("ab", "zz1", "nothing", "1"):
            assert [x for x in files_api._search_files(names, term) if term in x.lower()] == \
                [x for x in sorted(names) if term in x.lower()]


def test_search_finds_the_same_files(client, mx, monkeypatch):
    from maxxing import workspace
    d = workspace.root() / "many"
    d.mkdir(parents=True)
    for i in range(300):
        (d / f"f{i:03d}{'-hit' if i % 37 == 0 else ''}.txt").write_text("")
    got = client.get("/api/files/search", params={"q": "hit"}).json()
    assert [r["name"] for r in got] == sorted(f"f{i:03d}-hit.txt" for i in range(0, 300, 37))
    assert all(r["type"] == "file" for r in got)


def test_identical_listings_in_flight_are_shared_while_the_folder_is_unchanged(mx, monkeypatch):
    root = mx["files"]
    d = root / "big"
    d.mkdir()
    (d / "a.txt").write_text("a")
    old = time.time() - 60
    os.utime(d, (old, old))
    runs = {"n": 0}
    real = files_api._list

    def slow(p, *scanned):
        runs["n"] += 1
        time.sleep(0.3)
        return real(p, *scanned)
    monkeypatch.setattr(files_api, "_list", slow)

    async def two():
        return await asyncio.gather(files_api.list_dir(str(d)), files_api.list_dir(str(d)))

    a, b = asyncio.run(two())
    assert runs["n"] == 1 and a.body == b.body and b"a.txt" in a.body
    assert files_api._listings == {}                                  # gone once it ended

    async def changed_meanwhile():
        first = asyncio.ensure_future(files_api.list_dir(str(d)))
        await asyncio.sleep(0.1)
        (d / "b.txt").write_text("b")                                 # the folder changed: its own listing
        second = await files_api.list_dir(str(d))
        return await first, second

    runs["n"] = 0
    first, second = asyncio.run(changed_meanwhile())
    assert runs["n"] == 2 and b"b.txt" in second.body

    runs["n"] = 0                                                     # changed less than LIST_RACY_S ago: not shared
    a, b = asyncio.run(two())
    assert runs["n"] == 2


def test_a_listing_already_read_is_not_shared_with_a_later_request(mx, monkeypatch):
    import json
    import threading
    d = mx["files"] / "rewritten"
    d.mkdir()
    f = d / "f.txt"
    f.write_text("12345")
    old = time.time() - 60
    os.utime(d, (old, old))
    read, release, runs = threading.Event(), threading.Event(), []
    real = files_api._list

    def slow(p, *scanned):
        out = real(p, *scanned)
        runs.append(1)
        if len(runs) == 1:                                            # the first listing has read the folder
            read.set()
            release.wait(10)
        return out
    monkeypatch.setattr(files_api, "_list", slow)

    async def main():
        first = asyncio.ensure_future(files_api.list_dir(str(d)))
        await asyncio.to_thread(read.wait, 10)
        before = os.stat(d).st_mtime_ns
        f.write_text("x" * 100)                                       # rewritten in place: folder mtime unchanged
        assert os.stat(d).st_mtime_ns == before
        second = asyncio.ensure_future(files_api.list_dir(str(d)))
        await asyncio.sleep(0.3)
        release.set()
        await first
        return json.loads((await second).body)

    body = asyncio.run(main())
    assert [e["size"] for e in body["entries"] if e["name"] == "f.txt"] == [100]
    assert len(runs) == 2 and files_api._listings == {}
