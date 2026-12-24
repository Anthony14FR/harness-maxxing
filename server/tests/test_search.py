from __future__ import annotations

import json
import sqlite3
import os
import threading
import time

from maxxing import config, search
from maxxing.sessions import store


def _session(path: str, title: str, messages: list[tuple[str, str]]) -> str:
    m = store.new_meta(path, title)
    store.create(m)
    with open(store.log_path(m["id"]), "a") as f:
        for role, text in messages:
            if role == "user":
                f.write(json.dumps({"type": "mx_user", "text": text, "attachments": [], "source": "web", "at": 1.0}) + "\n")
            else:
                f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}) + "\n")
    return m["id"]


def test_index_and_query(client, mx):
    ws = config.workspace()
    (ws / "memory.md").write_text("# Global\n- La facturation des clients se fait le 5 du mois\n")
    d = ws / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    (d / "notes.md").write_text("Plan éditorial: articles sur la tâche de relance client\n")
    (d / "big.md").write_text("x" * (search.MAX_FILE_BYTES + 10))
    (d / "image.png").write_bytes(b"\x89PNG\0\0")
    client.post("/api/tasks", json={"title": "Relancer le fournisseur", "notes": "appeler lundi", "labels": ["urgent"]})
    sid = _session("projects/acme/topics/blog", "Refonte du site", [("user", "Peux-tu préparer la facture du mois ?"),
                                                                    ("assistant", "Voici la facture préparée.")])
    search.refresh()

    r = client.get("/api/search", params={"q": "factur"}).json()
    kinds = {x["kind"] for x in r["results"]}
    assert {"memory", "session"} <= kinds
    s = next(x for x in r["results"] if x["kind"] == "session")
    assert s["id"] == sid and "\x02" in s["snippet"] and s["path"] == "projects/acme/topics/blog"

    # accent-insensitive, any order, all words required
    assert any(x["kind"] == "file" for x in client.get("/api/search", params={"q": "tache relance"}).json()["results"])
    assert not client.get("/api/search", params={"q": "tache zzzz"}).json()["results"]
    # tasks, kind filter, path words
    t = client.get("/api/search", params={"q": "fournisseur", "kinds": "task"}).json()["results"]
    assert len(t) == 1 and t[0]["title"] == "Relancer le fournisseur"
    assert client.get("/api/search", params={"q": "acme notes"}).json()["results"][0]["title"] == "notes.md"
    # skipped: too big, binary
    assert not client.get("/api/search", params={"q": "xxxx"}).json()["results"]
    # sessions endpoint goes through the index (markers stripped)
    hits = client.get("/api/sessions/search", params={"q": "facture"}).json()
    assert hits and hits[0]["id"] == sid and "\x02" not in hits[0]["snippet"]


def test_incremental_and_cleanup(client, mx):
    ws = config.workspace()
    f = ws / "doc.md"
    f.write_text("alpha bravo\n")
    sid = _session("", "Root", [("user", "premier message")])
    search.refresh()
    assert search.search("bravo")["results"]
    # file edited -> reindexed; appended session messages -> indexed from the offset
    f.write_text("charlie delta\n")
    os.utime(f, (1, 2))
    with open(store.log_path(sid), "a") as fh:
        fh.write(json.dumps({"type": "mx_user", "text": "second message zoulou", "attachments": [], "source": "web", "at": 2.0}) + "\n")
    search.refresh()
    assert not search.search("bravo")["results"] and search.search("charlie")["results"]
    assert search.search("zoulou")["results"][0]["id"] == sid
    # renamed session -> title updated; deleted file / session -> dropped
    store.update(sid, title="Nouveau titre")
    f.unlink()
    search.refresh()
    assert search.search("nouveau titre")["results"][0]["id"] == sid
    assert not search.search("charlie")["results"]
    store.remove(sid)
    search.refresh()
    assert not search.search("zoulou")["results"]
    st = client.get("/api/search/stats").json()
    assert st["bytes"] > 0


def test_a_memory_archive_bigger_than_a_plain_file_is_still_found(client, mx):
    d = config.workspace() / "projects" / "acme"
    d.mkdir(parents=True, exist_ok=True)
    (d / "memory-archive.md").write_text("# Archive\n" + "- old fact about nothing\n" * 12_000 + "- zanzibarite decision\n")
    assert (d / "memory-archive.md").stat().st_size > search.MAX_FILE_BYTES
    search.refresh(deep=True)
    hits = client.get("/api/search", params={"q": "zanzibarite"}).json()["results"]
    assert [h["title"] for h in hits] == ["memory-archive.md"] and hits[0]["kind"] == "memory"


def test_a_long_memory_file_answers_fast_with_its_excerpt(client, mx):
    """snippet() costs the square of the text's size: a 3 MB memory-archive.md held every search ~15 s."""
    d = config.workspace() / "projects" / "acme"
    d.mkdir(parents=True, exist_ok=True)
    (d / "memory-archive.md").write_text("# Archive\n" + "- old fact about the zanzibarite rollout\n" * 75_000)
    search.refresh(deep=True)
    t0 = time.perf_counter()
    hits = search.search("zanzibarite")["results"]
    assert time.perf_counter() - t0 < 2.5
    assert [h["title"] for h in hits] == ["memory-archive.md"]
    snip = hits[0]["snippet"]
    assert "\x02zanzibarite\x03" in snip and len(snip.split()) <= 20, snip
    assert "the \x02zanzibarite\x03 rollout" in search._excerpt("an old fact about the zanzibarite rollout", "Zanz", 8)
    assert search._excerpt("nothing here at all", "zz", 2) == "nothing here…"


def test_long_excerpts_are_cut_outside_the_reader_lock_and_stop_when_cancelled(client, mx, monkeypatch):
    """A cancelled query must not keep cutting the excerpts of long texts while holding the next query back."""
    for name in ("a", "b", "c"):
        d = config.workspace() / "projects" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "memory-archive.md").write_text("# Archive\n" + "- old fact about the zanzibarite rollout\n" * 3000)
    monkeypatch.setattr(search, "SNIPPET_SQL_MAX", 1000)
    search.refresh(deep=True)
    real, calls, free, state = search._excerpt, [], [], {"cancel": False}

    def watch(*a, **k):
        got = []
        t = threading.Thread(target=lambda: got.append(search._rlock.acquire(blocking=False)))
        t.start()
        t.join()
        if got[0]:
            search._rlock.release()
        free.append(got[0])
        calls.append(1)
        state["cancel"] = True                                   # the palette sent the next query
        return real(*a, **k)
    monkeypatch.setattr(search, "_excerpt", watch)
    r = search.search("zanzibarite", cancelled=lambda: state["cancel"])
    assert r["results"] == [] and r.get("cancelled")
    assert len(calls) == 1 and free == [True]                    # one text started, the reader lock was free
    state["cancel"] = False
    monkeypatch.setattr(search, "_excerpt", real)
    assert len(search.search("zanzibarite")["results"]) == 3


def test_a_long_text_excerpt_shows_the_word_looked_for_not_a_short_one():
    body = "le début. " + "rien " * 30_000 + "the zanzibarite rollout"
    out = search._excerpt(body, "le zanzibarite", 8)
    assert "\x02zanzibarite\x03" in out and "\x02le\x03" not in out, out
    assert not out.endswith("…"), out                       # the hit is at the very end of the text
    assert not search._excerpt("x " * 10 + "zanzibarite\n\nrollout\n", "zanzibarite", 8).endswith("…")
    assert search._excerpt("a b zanzibarite c d e f g h i j", "zanzibarite", 4).endswith("…")
    assert "\x02le\x03" in search._excerpt("rien le reste", "le", 4)          # a short word alone is still found


def test_a_sub_folder_of_agents_does_not_hide_the_files_next_to_it(client, mx):
    ws = config.workspace()
    agents = ws / "projects" / "p" / "topics" / "t" / "agents"
    agents.mkdir(parents=True)
    (agents / "README.md").write_text("zqxagentsreadme771\n")
    search.refresh(True, True)
    assert len(_q(client, "zqxagentsreadme771")) == 1
    (agents / "writer").mkdir()
    (agents / "writer" / "notes.md").write_text("zqxwriter772\n")
    search.refresh(True, True)
    assert len(_q(client, "zqxagentsreadme771")) == 1 and len(_q(client, "zqxwriter772")) == 1


def test_a_query_with_separate_accent_marks_finds_the_same_notes(client, mx):
    ws = config.workspace()
    (ws / "projects" / "p" / "topics" / "t").mkdir(parents=True)
    (ws / "projects" / "p" / "topics" / "t" / "notes.md").write_text("la facture d'\u00e9lectricit\u00e9 de mars\n")
    search.refresh(True, True)
    decomposed = "e\u0301lectricite\u0301"
    assert len(_q(client, "\u00e9lectricit\u00e9")) == 1
    assert len(_q(client, decomposed)) == 1
    assert search.fts_query(decomposed) == search.fts_query("\u00e9lectricit\u00e9")
    assert search.fts_query_any(decomposed) == search.fts_query_any("\u00e9lectricit\u00e9")
    assert "\x02\u00e9lectricit\u00e9\x03" in search._excerpt("la facture d'\u00e9lectricit\u00e9", decomposed, 8)


def test_a_long_text_excerpt_follows_the_rules_of_the_search():
    body = "le début depuis the client. " + "rien " * 30_000 + "livraison zanzibarite du mois de mai"
    assert "\x02de\x03 mai" in search._excerpt(body, "de", 8) and "\x02depuis" not in search._excerpt(body, "de", 8)
    out = search._excerpt(body, "the zanzibarite", 8, True)          # loose: "the" is too common to count
    assert "\x02zanzibarite\x03" in out and "\x02the" not in out, out


def test_query_parsing():
    assert search.fts_query("Fact  client!") == '"Fact"* "client"*'
    assert search.fts_query('a "b') == '"a" "b"'
    assert search.fts_query("  ") is None


def test_wal_truncated_after_a_pass_that_wrote(mx):
    import sqlite3
    import time as _time
    ws = config.workspace()
    for i in range(200):
        (ws / f"note-{i}.md").write_text(f"note {i} " + "lorem ipsum dolor " * 200)
    search.refresh()
    wal = config.STATE / "search.db-wal"
    assert not wal.exists() or wal.stat().st_size == 0
    # a reader holding a snapshot: the checkpoint gives up quickly, the next pass truncates
    (ws / "late.md").write_text("late words")
    rd = sqlite3.connect(search.db_path())
    rd.execute("BEGIN")
    rd.execute("SELECT count(*) FROM items").fetchone()
    (ws / "later.md").write_text("later words")
    t = _time.monotonic()
    search.refresh()
    assert _time.monotonic() - t < 5
    rd.rollback()
    rd.close()
    (ws / "last.md").write_text("last words")
    search.refresh()
    assert wal.stat().st_size == 0
    assert search.checkpoint()[0] == 0


def _q(client, q, kinds=""):
    return client.get("/api/search", params={"q": q, "kinds": kinds, "limit": 100}).json()["results"]


def test_big_project_never_hides_the_others(client, mx, monkeypatch):
    """A project full of files used to take every place (alphabetical fill): the others had nothing indexed."""
    monkeypatch.setattr(search, "MAX_FILES", 40)
    monkeypatch.setattr(search, "BUCKET_MIN", 5)
    ws = config.workspace()
    big = ws / "projects" / "aaa-data" / "topics" / "dump"
    for i in range(30):
        d = big / f"part{i:02d}"
        d.mkdir(parents=True)
        for j in range(10):
            (d / f"n{j}.py").write_text(f"VALUE_{i}_{j} = 1\n")
    z = ws / "projects" / "zzz-shop" / "topics" / "orders"
    z.mkdir(parents=True)
    (z / "memory.md").write_text("Le transporteur zebulon livre le mardi\n")
    (z / "CLAUDE.md").write_text("# Topic orders\nRegle: verifier le colis quokka\n")
    (z / "notes.md").write_text("relance pangolin\n")
    (ws / "projects" / "zzz-shop" / "memory.md").write_text("Projet ornithorynque\n")
    search.refresh()
    assert [r["kind"] for r in _q(client, "zebulon")] == ["memory"]
    assert _q(client, "quokka", "memory") and _q(client, "ornithorynque", "memory")
    assert _q(client, "pangolin")                                  # a fair share for the last topic too
    st = search._state["files"]
    assert st["files"] <= 40 and st["cut"] >= 1


def test_walk_stops_at_the_cap(client, mx, monkeypatch):
    monkeypatch.setattr(search, "MAX_FILES", 10)
    monkeypatch.setattr(search, "BUCKET_MIN", 1)
    monkeypatch.setattr(search, "BUCKET_MAX", 10)
    ws = config.workspace()
    root = ws / "projects" / "acme" / "topics" / "data"
    for i in range(50):
        d = root / f"d{i:02d}"
        d.mkdir(parents=True)
        (d / "a.txt").write_text("x\n")
        (d / "b.txt").write_text("y\n")
    seen = []
    real = os.walk

    def walk(top, *a, **k):
        for cur, dirs, files in real(top, *a, **k):
            seen.append(cur)
            yield cur, dirs, files
    monkeypatch.setattr(search.os, "walk", walk)
    search.refresh()
    data_dirs = [s for s in seen if "/topics/data/" in s]
    assert len(data_dirs) < 10                                  # stopped early, not all 50 folders


def test_data_files_leave_the_index_and_the_base_shrinks(client, mx, monkeypatch, caplog):
    import logging
    caplog.set_level(logging.INFO, logger="maxxing.search")
    ws = config.workspace()
    d = ws / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    (d / "notes.md").write_text("texte gardé\n")
    con = search._db()
    # rows left by the previous rules: a .json data file, a dummy rules version
    fp = str(d / "export.json")
    (d / "export.json").write_text('{"produit": "wombat"}')
    con.execute("INSERT INTO items(src, kind, ref, path, title, body, at) VALUES (?,?,?,?,?,?,?)",
                (f"f:{fp}", "file", fp, fp, "export.json", "wombat", 1.0))
    con.execute("INSERT OR REPLACE INTO src(key, sig) VALUES (?, ?)", (f"f:{fp}", "1:1"))
    con.execute("INSERT OR REPLACE INTO meta VALUES('file_rules', '1')")
    con.commit()
    search.refresh()
    assert not _q(client, "wombat") and _q(client, "garde")
    assert con.execute("SELECT v FROM meta WHERE k='file_rules'").fetchone()[0] == search.FILE_RULES
    assert "compacted" in caplog.text                          # VACUUM once, when the rules changed
    caplog.clear()
    search.refresh()
    assert "compacted" not in caplog.text


def test_background_pass_reads_memory_but_walks_rarely(client, mx):
    ws = config.workspace()
    t = ws / "projects" / "acme" / "topics" / "blog"
    t.mkdir(parents=True)
    search.refresh()                                            # full walk
    (t / "memory.md").write_text("souvenir capybara\n")
    (t / "notes.md").write_text("note okapi\n")
    search.refresh(True, None)                                  # the loop, right after a walk
    assert _q(client, "capybara", "memory") and not _q(client, "okapi")
    (t / "memory.md").unlink()
    search.refresh(True, None)
    assert not _q(client, "capybara")
    search._state["files_at"] = 0.0                             # FILES_EVERY_S elapsed
    search.refresh(True, None)
    assert _q(client, "okapi")


def test_search_stats_every_session_on_each_query(client, mx, monkeypatch):
    for i in range(5):
        _session("projects/acme/topics/blog", f"Session {i}", [("user", f"hello zebra {i}")])
    search.refresh()
    calls = []
    real = search._index_sessions
    monkeypatch.setattr(search, "_index_sessions", lambda con: (calls.append(1), real(con))[1])
    for _ in range(5):                                   # a burst of keystrokes: the sessions are walked once
        assert client.get("/api/search", params={"q": "zebra"}).json()["results"]
    assert len(calls) <= 1
    monkeypatch.setattr(search, "SESSIONS_FRESH_S", 0.0)
    calls.clear()
    client.get("/api/search", params={"q": "zebra"})
    assert len(calls) == 1


def test_unchanged_sessions_are_not_read_again(client, mx, monkeypatch):
    sids = [_session("", f"Session {i}", [("user", f"message {i}")]) for i in range(5)]
    search.refresh()
    reads = []
    real = store.read
    me = threading.get_ident()
    # this thread's reads only: the sessions watcher of the test server reads the same metas on its own (_scan)
    monkeypatch.setattr(store, "read", lambda sid: (reads.append(sid) if threading.get_ident() == me else None) or real(sid))
    search.refresh()
    search.search("message")
    assert reads == []                                   # nothing changed: no meta parsed again
    with open(store.log_path(sids[0]), "a") as fh:
        fh.write(json.dumps({"type": "mx_user", "text": "nouveau yankee", "attachments": [], "source": "web", "at": 2.0}) + "\n")
    store.update(sids[1], title="Titre changé")
    reads.clear()                                        # (update() reads the meta itself)
    search.refresh()
    assert sorted(reads) == sorted(sids[:2])
    assert search.search("yankee")["results"][0]["id"] == sids[0]
    assert search.search("titre changé")["results"][0]["id"] == sids[1]


def test_a_lone_surrogate_in_a_log_breaks_neither_the_session_nor_the_index(client, mx):
    bad = _session("", "Coupée", [])
    with open(store.log_path(bad), "a") as fh:      # a text cut inside an emoji: valid JSON, not valid UTF-8
        fh.write('{"type":"assistant","message":{"role":"assistant","content":[{"type":"text",'
                 '"text":"cut \\ud800 zebrafish"}]}}\n')
    good = _session("", "Saine", [("assistant", "fine quokkaword")])
    for q in ("from=0", "tail=50"):
        r = client.get(f"/api/sessions/{bad}/events?{q}")
        assert r.status_code == 200 and "cut � zebrafish" in r.text
    search.refresh()
    assert [x["id"] for x in search.search("quokkaword")["results"]] == [good]
    assert [x["id"] for x in search.search("zebrafish")["results"]] == [bad]


def test_a_moved_session_is_found_under_its_new_topic(client, mx):
    sid = _session("projects/acme/topics/blog", "Déplacée", [("user", "okapiword")])
    search.refresh()
    store.update(sid, path="projects/zeta/topics/t2")
    search.refresh()
    assert [x["path"] for x in search.search("okapiword")["results"]] == ["projects/zeta/topics/t2"]


def test_a_fifo_named_like_a_text_file_does_not_block_the_index(client, mx):
    import threading
    d = config.workspace() / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    os.mkfifo(d / "pipe.md")
    os.mkfifo(d / "memory.md")
    (d / "notes.md").write_text("une note sur le fromage\n")
    t = threading.Thread(target=search.refresh, daemon=True)
    t.start()
    t.join(8)
    blocked = t.is_alive()
    for _ in range(20):                                  # unblock the reader (each FIFO in turn) before failing
        if not t.is_alive():
            break
        for name in ("memory.md", "pipe.md"):
            os.close(os.open(d / name, os.O_RDWR))
        t.join(0.5)
    assert not blocked, "the index blocked reading a FIFO"
    assert [r["title"] for r in _q(client, "fromage")] == ["notes.md"]


def test_a_link_to_a_file_outside_the_workspace_is_not_indexed(client, mx, tmp_path):
    secret = tmp_path / "outside" / "app.conf"
    secret.parent.mkdir()
    secret.write_text("password=zqxsecretvalue123\n")
    d = config.workspace() / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    (d / "notes.md").write_text("zqxsecretvalue123 dans une vraie note\n")
    os.symlink(secret, d / "link.txt")
    os.symlink(secret, d / "memory.md")
    os.symlink(d / "notes.md", d / "inside.md")              # a link inside the workspace is still read
    search.refresh()
    assert sorted(r["title"] for r in _q(client, "zqxsecretvalue123")) == ["inside.md", "notes.md"]

def test_a_topic_folder_linked_outside_the_workspace_is_not_indexed(client, mx, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("zqxlinkedsecret456\n")
    topics = config.workspace() / "projects" / "acme" / "topics"
    topics.mkdir(parents=True)
    os.symlink(outside, topics / "linked")
    inside = topics / "real"
    inside.mkdir()
    (inside / "notes.md").write_text("zqxlinkedsecret456 dans une vraie note\n")
    os.symlink(inside, topics / "alias")                     # a folder link inside the workspace is still read
    search.refresh()
    assert sorted(r["title"] for r in _q(client, "zqxlinkedsecret456") if r["title"] != "secret.txt") == ["notes.md", "notes.md"]
    assert all(r["title"] != "secret.txt" for r in _q(client, "zqxlinkedsecret456"))


def test_a_non_utf8_file_name_does_not_stop_the_index(client, mx):
    d = config.workspace() / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    (d / os.fsdecode(b"bad\xff.md")).write_text("fichier mal nomme\n")
    bad_dir = d / os.fsdecode(b"x\xff")
    bad_dir.mkdir()
    (bad_dir / "memory.md").write_text("memoire mal nommee\n")
    (d / "notes.md").write_text("une note sur le comte\n")
    search.refresh()
    assert [r["title"] for r in _q(client, "comte")] == ["notes.md"]
    assert _q(client, "nomme") == [] and _q(client, "nommee") == []


def test_a_session_whose_title_matches_never_hides_the_others(mx):
    big = _session("", "Kangaroo planning", [("user", f"step {i} of the plan") for i in range(200)])
    others = {_session("", f"Shop {i}", [("user", "we should buy a kangaroo plush")]) for i in range(5)}
    search.refresh()
    ids = [x["id"] for x in search.search("kangaroo")["results"]]
    assert set(ids) == others | {big} and len(ids) == 6          # one entry per session
    # a message row shows its session's title; a rename rewrites the title row only
    assert {x["title"] for x in search.search("plush")["results"]} == {f"Shop {i}" for i in range(5)}
    store.update(big, title="Wallaby planning")
    con = search._db()
    before = con.total_changes
    search.refresh()
    assert con.total_changes - before < 50                       # the title row, not its 200 messages
    assert [x["title"] for x in search.search("wallaby")["results"]] == ["Wallaby planning"]
    assert search.search("step 7")["results"][0]["title"] == "Wallaby planning"


def test_an_index_of_the_previous_schema_is_migrated(mx):
    sid = _session("", "Kangaroo planning", [("user", f"step {i}") for i in range(80)])
    other = _session("", "Shop", [("user", "a kangaroo plush")])
    search.refresh()
    con = search._db()                                           # as version 1 wrote it: title on every row
    con.executescript("""
        DROP TRIGGER items_au;
        CREATE TRIGGER items_au AFTER UPDATE ON items BEGIN
            INSERT INTO fts(fts, rowid, title, body) VALUES ('delete', old.id, old.title, old.body);
            INSERT INTO fts(rowid, title, body) VALUES (new.id, new.title, new.body); END;
        UPDATE items SET title = (SELECT t.title FROM items t WHERE t.src = items.src AND t.body = '')
            WHERE kind = 'session';
        UPDATE meta SET v = '1' WHERE k = 'schema';
    """)
    search._con = None                                           # next start
    search.refresh()
    con = search._db()
    assert con.execute("SELECT v FROM meta WHERE k='schema'").fetchone()[0] == search.SCHEMA_VERSION
    assert con.execute("SELECT COUNT(*) FROM items WHERE kind='session' AND title!=''").fetchone()[0] == 2
    assert {x["id"] for x in search.search("kangaroo")["results"]} == {sid, other}


def test_a_log_ending_in_a_cut_line_is_not_rewritten_on_every_query(mx):
    sid = _session("", "Cut", [("user", "complete message")])
    with open(store.log_path(sid), "a") as fh:
        fh.write('{"type":"mx_user","text":"cut in the mid')         # a runner killed mid-write
    search.refresh()
    con = search._db()
    before = con.total_changes
    search.refresh()
    search.search("complete")
    assert con.total_changes == before and f"s:{sid}" in search._seen
    with open(store.log_path(sid), "a") as fh:                      # the line is completed later: indexed
        fh.write('dle zanzibar","attachments":[],"source":"web","at":2.0}\n')
    search.refresh()
    assert search.search("zanzibar")["results"][0]["id"] == sid


def test_broad_queries_rank_only_the_newest_matches_and_can_be_cancelled(mx, monkeypatch):
    old = _session("", "Old", [("user", "deploy the server")])
    search.refresh()
    new = _session("", "New", [("user", "deploy again")])
    search.refresh()
    monkeypatch.setattr(search, "RANK_MAX", 1)
    assert [x["id"] for x in search.search("deploy")["results"]] == [new]
    monkeypatch.setattr(search, "RANK_MAX", 5000)
    assert {x["id"] for x in search.search("deploy")["results"]} == {old, new}
    assert search.fts_query("de facture") == '"de" "facture"*'   # 2 letters: the word itself, not a prefix
    r = search.search("deploy", cancelled=lambda: True)          # the palette already sent the next query
    assert r["results"] == [] and r.get("cancelled")
    with search._rlock:                                          # waiting for the reader: gives up when cancelled
        assert search.search("deploy", cancelled=lambda: True).get("cancelled")


async def test_an_aborted_request_stops_its_query(monkeypatch):
    import asyncio
    import time as _time
    from maxxing.api import search as search_api

    def slow(q, kinds, limit, cancelled):                       # a query that only ends when cancelled
        while not cancelled():
            _time.sleep(0.01)
        return {"results": [], "cancelled": True}
    monkeypatch.setattr(search_api.engine, "search", slow)

    class Gone:                                                  # the palette aborted the request
        async def is_disconnected(self):
            return True
    r = await asyncio.wait_for(search_api.search(Gone(), q="de", kinds="", limit=30), 5)
    assert r["cancelled"]


def test_a_group_line_with_a_non_text_value_does_not_stop_the_index(client, topic, mx):
    assert client.put("/api/settings", json={"agents_page": True}).status_code == 200
    for name in ("writer", "editor"):
        r = client.post("/api/agents", json={"topic_path": topic, "name": name, "display_name": name.capitalize(),
                                             "sandbox": False})
        assert r.status_code == 200, r.text
    r = client.post("/api/agent-groups", json={"project": "acme", "name": "team", "display_name": "Team",
                                               "goal": "Write.", "members": [
                                                   {"path": f"{topic}/agents/writer", "role": "writes"},
                                                   {"path": f"{topic}/agents/editor", "role": "edits"}]})
    assert r.status_code == 200, r.text
    room = config.state_dir("agents", "rooms") / "acme__team.jsonl"
    room.write_text("[" * 100000 + "\n"                                   # nested deeper than Python parses
                    + json.dumps({"kind": "message", "text": 5, "at": "x"}) + "\n"
                    + json.dumps({"kind": "message", "text": "cut \ud800 zqxsurrogate", "at": 1.0}) + "\n"   # a lone surrogate
                    + json.dumps({"kind": "message", "text": "zqxgroupline", "at": 1.0}) + "\n")
    (config.workspace() / "fresh.md").write_text("zqxfreshfile321\n")
    search.refresh()
    assert [r["title"] for r in _q(client, "zqxfreshfile321")] == ["fresh.md"]
    assert _q(client, "zqxgroupline") and _q(client, "zqxsurrogate")


def test_a_group_log_ending_in_an_unfinished_line_is_left_alone_until_it_changes(client, topic, mx, monkeypatch):
    from maxxing import agent_rooms
    assert client.put("/api/settings", json={"agents_page": True}).status_code == 200
    for name in ("writer", "editor"):
        assert client.post("/api/agents", json={"topic_path": topic, "name": name, "display_name": name.capitalize(),
                                                "sandbox": False}).status_code == 200
    r = client.post("/api/agent-groups", json={"project": "acme", "name": "team", "display_name": "Team",
                                               "goal": "Write.", "members": [
                                                   {"path": f"{topic}/agents/writer", "role": "writes"},
                                                   {"path": f"{topic}/agents/editor", "role": "edits"}]})
    assert r.status_code == 200, r.text
    room = config.state_dir("agents", "rooms") / "acme__team.jsonl"
    done = json.dumps({"kind": "message", "text": "zqxfirstline", "at": 1.0}) + "\n"
    last = json.dumps({"kind": "message", "text": "zqxlastline", "at": 2.0})
    room.write_text(done + last[:20])                                # the writer stopped in the middle of a line
    search.refresh(full=False)
    assert _q(client, "zqxfirstline") and not _q(client, "zqxlastline")
    loads, before = [], search._db().total_changes
    real = agent_rooms.load
    monkeypatch.setattr(agent_rooms, "load", lambda *a, **k: loads.append(1) or real(*a, **k))
    for _ in range(10):
        search.refresh(full=False)
    assert loads == [] and search._db().total_changes == before     # nothing read, nothing written
    with open(room, "a") as f:
        f.write(last[20:] + "\n")                                    # the line is finished: indexed once
    search.refresh(full=False)
    search.refresh(full=False)
    assert len(_q(client, "zqxlastline")) == 1 and len(_q(client, "zqxfirstline")) == 1


def test_env_example_files_are_indexed(client, mx):
    d = config.workspace() / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    (d / ".env.example").write_text("ZQX_FOO_BAR=1\n")
    search.refresh()
    assert [r["title"] for r in _q(client, "ZQX_FOO_BAR")] == [".env.example"]


def test_a_link_into_a_hidden_or_skipped_folder_is_not_indexed(client, mx):
    ws = config.workspace()
    (ws / ".hid").mkdir()
    (ws / ".hid" / "k.md").write_text("zqxhiddenlink789\n")
    (ws / "node_modules").mkdir()
    (ws / "node_modules" / "n.md").write_text("zqxhiddenlink789\n")
    os.symlink(ws / ".hid" / "k.md", ws / "sl1.md")
    os.symlink(ws / "node_modules" / "n.md", ws / "sl2.md")
    (ws / "real.md").write_text("zqxhiddenlink789 dans une vraie note\n")
    search.refresh()
    assert [r["title"] for r in _q(client, "zqxhiddenlink789")] == ["real.md"]


def test_a_link_named_like_a_note_to_a_secret_file_is_not_indexed(client, mx):
    ws = config.workspace()
    (ws / ".env").write_text("zqxlinkedenv456=1\n")
    (ws / "tasks.json").write_text('{"zqxlinkedenv456": 1}\n')
    os.symlink(ws / ".env", ws / "a.md")
    os.symlink(ws / "tasks.json", ws / "b.md")
    (ws / "real.md").write_text("zqxlinkedenv456 dans une vraie note\n")
    search.refresh()
    assert [r["title"] for r in _q(client, "zqxlinkedenv456")] == ["real.md"]


def test_snippets_come_from_the_best_row_of_each_shown_result(mx):
    # snippets are made for the shown rows only, after the ranking: each one must still be its own session's text
    ids = {_session("", f"Run {i}", [("user", f"harbour report number{i} filed"),
                                     ("assistant", f"the harbour harbour harbour summary number{i}")])
           for i in range(40)}
    search.refresh()
    r = search.search("harbour", limit=5)["results"]
    assert len(r) == 5 and {x["id"] for x in r} <= ids
    for x in r:
        n = x["title"].split()[1]
        assert "\x02harbour\x03" in x["snippet"] and f"number{n}" in x["snippet"]
        assert "summary" in x["snippet"]                       # the best row (most hits), not the first message
    one = search.search("number7 report")["results"]
    assert len(one) == 1 and one[0]["title"] == "Run 7" and "\x02number7\x03" in one[0]["snippet"]


def test_a_unicode_line_separator_in_a_message_does_not_split_the_log_line(client, mx):
    sid = _session("", "Separators", [("user", "second zebraxyz")])
    with open(store.log_path(sid), "a", encoding="utf-8") as f:     # a writer that keeps non-ASCII text as it is
        f.write(json.dumps({"type": "mx_user", "text": "avant\u2028zebraxyz apres", "attachments": [], "source": "web",
                            "at": 1.0}, ensure_ascii=False) + "\n")
    search.refresh()
    rows = search._db().execute("SELECT count(*) FROM items WHERE src=? AND body LIKE '%zebraxyz%'", (f"s:{sid}",)).fetchone()
    assert rows[0] == 2


def test_a_title_with_a_lone_surrogate_does_not_stop_the_index(client, mx):
    bad = _session("", "x", [("assistant", "broken quokkatitle")])
    p = store.meta_path(bad)
    p.write_text(p.read_text().replace('"title": "x"', '"title": "a\\ud800b"'), encoding="utf-8")   # valid JSON
    good = _session("", "Saine", [("assistant", "fine quokkaword")])
    search.refresh()
    assert [x["id"] for x in search.search("quokkaword")["results"]] == [good]


def test_a_folder_link_to_a_hidden_or_skipped_folder_is_not_indexed(client, mx):
    ws = config.workspace()
    (ws / ".hid").mkdir()
    (ws / ".hid" / "memory.md").write_text("zqxfolderlink321\n")
    (ws / "projects" / "p" / "attachments").mkdir(parents=True)
    (ws / "projects" / "p" / "attachments" / "memory.md").write_text("zqxfolderlink321\n")
    topics = ws / "projects" / "p" / "topics"
    topics.mkdir(parents=True)
    os.symlink(ws / ".hid", topics / "hid")
    os.symlink(ws / "projects" / "p" / "attachments", topics / "att")
    real = topics / "real"
    real.mkdir()
    (real / "notes.md").write_text("zqxfolderlink321 dans une vraie note\n")
    search.refresh(True, True)
    hits = [r["path"] for r in _q(client, "zqxfolderlink321")]
    assert len(hits) == 1 and hits[0].endswith("projects/p/topics/real/notes.md")


def test_a_container_folder_linked_outside_the_workspace_is_not_indexed(client, mx, tmp_path):
    ws = config.workspace()
    outside = tmp_path / "outside"
    (outside / "t").mkdir(parents=True)
    (outside / "t" / "memory.md").write_text("zqxcontainer654\n")
    (outside / "t" / "notes.md").write_text("zqxcontainer654\n")
    (ws / "projects" / "p").mkdir(parents=True)
    os.symlink(outside, ws / "projects" / "p" / "topics")
    search.refresh(True, True)
    assert _q(client, "zqxcontainer654") == []


def test_a_session_with_a_bad_date_does_not_stop_the_index(client, mx):
    ids = [_session("projects/acme/topics/blog", f"Zebra {i}", [("user", "zebra")]) for i in range(3)]
    f = store.meta_path(ids[1])
    m = json.loads(f.read_text())
    m["updated"] = [1]
    f.write_text(json.dumps(m))
    search.refresh()
    found = {x["id"] for x in client.get("/api/search", params={"q": "zebra"}).json()["results"]}
    assert set(ids) == found


def test_a_corrupt_search_db_is_rebuilt(client, mx):
    sid = _session("projects/acme/topics/blog", "Refonte", [("user", "zebra")])
    search.refresh()
    search._db().close()
    search._con = None
    search.db_path().write_bytes(os.urandom(5000))
    search.refresh()
    assert sid in {x["id"] for x in client.get("/api/search", params={"q": "zebra"}).json()["results"]}


def test_hidden_jarvis_sessions_do_not_take_the_places_of_visible_results(client, mx):
    from maxxing import jarvis, workspace
    pdir = config.workspace() / jarvis.PREFIX
    pdir.mkdir(parents=True)
    workspace._set_folder_meta(pdir, "system", jarvis.MARK)
    for i in range(5):
        _session(jarvis.PATH, f"Hidden {i}", [("user", "zebra zebra zebra")])
    sid = _session("projects/acme/topics/blog", "Visible", [("user", "a zebra passed by")])
    search.refresh()
    assert jarvis.hides(jarvis.PREFIX)
    ids = [x["id"] for x in client.get("/api/search", params={"q": "zebra", "limit": 3}).json()["results"]]
    assert ids == [sid]


def test_a_session_event_with_a_non_text_value_does_not_stop_the_index(client, mx):
    bad = _session("", "Abîmée", [])
    with open(store.log_path(bad), "a") as fh:
        fh.write('{"type":"mx_user","text":{"a":1},"attachments":[],"source":"web","at":1.0}\n')
    good = _session("", "Saine", [("assistant", "fine zqxkoalaword")])
    search.refresh()
    assert [x["id"] for x in search.search("zqxkoalaword")["results"]] == [good]


def test_a_session_without_a_log_is_not_read_again_while_nothing_changes(client, mx, monkeypatch):
    m = store.new_meta("", "Sans journal")
    store.create(m)
    store.log_path(m["id"]).unlink(missing_ok=True)
    search.refresh()
    reads = []
    real = store.read
    monkeypatch.setattr(store, "read", lambda sid: (reads.append(sid), real(sid))[1])
    search.refresh()
    search.refresh()
    assert reads == []


def test_a_file_swapped_for_an_outside_link_after_its_check_is_not_indexed(client, mx, monkeypatch, tmp_path):
    # notes.md is vetted as a real file, then replaced by a link to a file outside the workspace before it is read
    secret = tmp_path / "outside" / "key.md"
    secret.parent.mkdir()
    secret.write_text("zqxswapsecret987\n")
    d = config.workspace() / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    for name in ("a.md", "b.md"):
        (d / name).write_text("plain note\n")
    real_check = search._file_stat

    def racy_check(fp, base):
        st = real_check(fp, base)
        if st is not None and os.path.basename(fp) in ("a.md", "b.md"):
            os.unlink(fp)
            os.symlink(secret, fp)
            if os.path.basename(fp) == "b.md":            # the stat itself already saw the outside file
                st = os.stat(fp)
        return st

    monkeypatch.setattr(search, "_file_stat", racy_check)
    search.refresh(True, True)
    assert search._db().execute("SELECT count(*) FROM items WHERE body LIKE '%zqxswapsecret987%'").fetchone()[0] == 0
    monkeypatch.setattr(search, "_file_stat", real_check)
    (d / "c.md").write_text("zqxswapsecret987 in a real note\n")
    os.symlink(d / "c.md", d / "inside.md")                  # a link inside the workspace is still read
    search.refresh(True, True)
    assert sorted(r["title"] for r in _q(client, "zqxswapsecret987")) == ["c.md", "inside.md"]


def test_a_container_folder_linked_to_a_hidden_folder_is_not_indexed(client, mx):
    ws = config.workspace()
    (ws / ".private" / "x").mkdir(parents=True)
    (ws / ".private" / "x" / "memory.md").write_text("zqxhiddenagent741\n")
    (ws / ".private" / "x" / "notes.md").write_text("zqxhiddenagent741\n")
    (ws / "node_modules" / "t").mkdir(parents=True)
    (ws / "node_modules" / "t" / "memory.md").write_text("zqxhiddenagent741\n")
    t = ws / "projects" / "p" / "topics" / "t"
    t.mkdir(parents=True)
    os.symlink(ws / ".private", t / "agents")
    (ws / "projects" / "q").mkdir()
    os.symlink(ws / "node_modules", ws / "projects" / "q" / "topics")
    (t / "notes.md").write_text("zqxhiddenagent741 in a real note\n")
    mem, buckets = search._layout(str(ws))                   # the walk never enters them (not only the read refusing)
    assert not [d for d in mem + [b for b, _ in buckets] if "/agents/" in d or "/projects/q/" in d]
    search.refresh(True, True)
    hits = [r["path"] for r in _q(client, "zqxhiddenagent741")]
    assert len(hits) == 1 and hits[0].endswith("projects/p/topics/t/notes.md")


def test_projects_and_topics_named_like_a_build_folder_are_searched(client, mx):
    ws = config.workspace()
    for p, t in (("build", "docs"), ("acme", "coverage"), ("acme", "docs")):
        d = ws / "projects" / p / "topics" / t
        d.mkdir(parents=True)
        (d / "memory.md").write_text(f"remember zqxmem{p}{t}\n")
        (d / "notes.md").write_text(f"note zqxnote{p}{t}\n")
    art = ws / "projects" / "acme" / "topics" / "docs" / "build"
    art.mkdir()
    (art / "out.md").write_text("artifact zqxartifact\n")
    search.refresh()
    search.refresh()
    for w in ("zqxmembuilddocs", "zqxnotebuilddocs", "zqxmemacmecoverage", "zqxnoteacmecoverage",
              "zqxmemacmedocs", "zqxnoteacmedocs"):
        assert _q(client, w), w
    assert not _q(client, "zqxartifact")                          # a build folder inside a topic stays skipped


def test_a_failed_read_of_the_tasks_is_retried_on_the_next_pass(client, mx, monkeypatch):
    from maxxing.api import tasks as tasks_api
    client.post("/api/tasks", json={"title": "Old zqxtitle"})
    search.refresh()
    assert _q(client, "zqxtitle")
    tid = _q(client, "zqxtitle")[0]["id"]
    assert client.patch(f"/api/tasks/{tid}", json={"title": "New zqxrenamed"}).status_code == 200
    real, calls = tasks_api.load, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("one failed read")
        return real(*a, **k)

    monkeypatch.setattr(tasks_api, "load", flaky)
    search.refresh()
    assert _q(client, "zqxtitle")                                 # the last indexed version is kept meanwhile
    search.refresh()
    assert [r["title"] for r in _q(client, "zqxrenamed")] == ["New zqxrenamed"]


def test_a_refresh_during_a_search_does_not_mix_two_tasks(client, mx, monkeypatch):
    for city in ("Tours", "Lyon"):                                # Lyon last: the highest rowid, reused below
        client.post("/api/tasks", json={"title": f"{city} zqxfacture", "notes": f"facture de {city}"})
    search.refresh()
    real_reader = search._reader
    done = []

    class Wrap:
        """Between the ranking and the reading of the texts: Lyon is deleted, another row takes its rowid."""
        def __init__(self, con):
            self.con = con

        def execute(self, sql, *a):
            if sql.lstrip().startswith("SELECT id, body FROM items") and not done:
                done.append(1)
                other = sqlite3.connect(search.db_path())
                lyon = other.execute("SELECT id FROM items WHERE title LIKE 'Lyon%'").fetchone()[0]
                other.execute("DELETE FROM items WHERE id = ?", (lyon,))
                other.execute("INSERT INTO items(src, kind, ref, path, title, body, at) "
                              "VALUES ('t:x','task','zz','','Other','facture de Tours zqxfacture', 1)")
                other.commit()
                other.close()
            return self.con.execute(sql, *a)

        def __getattr__(self, n):
            return getattr(self.con, n)

    monkeypatch.setattr(search, "_reader", lambda: Wrap(real_reader()))
    res = search.search("zqxfacture")["results"]
    monkeypatch.undo()
    assert done
    by = {r["title"].split()[0]: r for r in res}
    assert "Lyon" in by["Lyon"]["snippet"] and "Tours" not in by["Lyon"]["snippet"]
    assert "Tours" in by["Tours"]["snippet"]
    assert not search._reader().in_transaction                    # the read transaction is closed


def test_a_folder_search_keeps_its_only_hit_behind_better_ones_elsewhere(client, mx):
    from maxxing import cmd_search
    ws = config.workspace()
    store = ws / "projects" / "acme" / "topics" / "store"
    blog = ws / "projects" / "acme" / "topics" / "blog"
    other = ws / "projects" / "acme" / "topics" / "blog_x"        # "_" must not act as a wildcard
    for d in (store, blog, other):
        d.mkdir(parents=True)
    for i in range(48):
        (store / f"n{i}.md").write_text("horizon " * 20 + f"store {i}\n")
    (blog / "only.md").write_text("one note about the horizon\n")
    (other / "near.md").write_text("horizon horizon horizon\n")
    search.refresh()
    rel = "projects/acme/topics/blog"
    for within in (rel, str(ws / rel)):
        for limit in (1, 8):
            res, _ = cmd_search.find("horizon", ["file"], limit, within)
            assert [r["title"] for r in res] == ["only.md"], (within, limit)
    assert len(cmd_search.find("horizon", ["file"], 8)[0]) == 8   # without --in: unchanged
    res, _ = cmd_search.find("horizon", ["file"], 5, "projects/acme/topics/bl_g")
    assert res == []                                              # a wildcard character is literal


def test_a_folder_given_with_dots_and_slashes_is_the_same_folder(client, mx):
    from maxxing import cmd_search
    ws = config.workspace()
    d = ws / "projects" / "acme" / "topics" / "blog"
    d.mkdir(parents=True)
    (d / "test.md").write_text("an albatros over the sea\n")
    search.refresh()
    rel = "projects/acme/topics/blog"
    for within in (rel, "./" + rel, "projects//acme/topics/./blog/", f"{ws}/./{rel}", f"{ws}//{rel}"):
        res, _ = cmd_search.find("albatros", ["file"], 8, within)
        assert [r["title"] for r in res] == ["test.md"], within
    for root in (".", "./", str(ws), f"{ws}/."):
        assert [r["title"] for r in cmd_search.find("albatros", ["file"], 8, root)[0]] == ["test.md"], root


def _session_with_words():
    return _session("projects/acme/topics/blog", "Pistache", [
        ("user", "Le fournisseur Pistache prépare le dernier devis."),
        ("user", "On parle d'IA ici."),
        ("user", "Navette seule."),
        ("user", "La navette verte arrive demain."),
        ("user", "Le point précédent. " * 85 + "Mon échéancier vient de changer."),
        ("user", "Le point précédent. " * 85 + "Voir ALPHA-403. fin")])


def test_the_walk_cap_counts_the_entries_of_one_flat_folder_as_they_are_read(client, mx, monkeypatch):
    d = config.workspace() / "projects" / "acme" / "flat"
    d.mkdir(parents=True)
    for i in range(120):
        (d / f"note{i:03}.md").write_text("flatword text")
    sub = d.parent / "sub"
    sub.mkdir()
    (sub / "deep.md").write_text("flatword deep")
    monkeypatch.setattr(search, "MAX_SCAN_ENTRIES", 40)
    taken = []
    real = search._take
    monkeypatch.setattr(search, "_take", lambda con, base, fp, *a: taken.append(fp) or real(con, base, fp, *a))
    search.refresh(deep=True)
    assert len([t for t in taken if "/flat/" in t]) <= 40, len(taken)
    monkeypatch.setattr(search, "MAX_SCAN_ENTRIES", 20_000)      # below the cap: every file and sub-folder is indexed
    taken.clear()
    search.refresh(deep=True)
    assert len([t for t in taken if "/flat/" in t]) == 120 and any(t.endswith("deep.md") for t in taken)


def test_session_search_never_returns_the_title_row_for_a_message(client, mx):
    from maxxing import cmd_search
    sid = _session_with_words()
    search.refresh()
    one = cmd_search._in_session("Pistache", sid, 1)
    assert len(one) == 1 and "fournisseur" in one[0]["text"]       # not the empty title row


def test_session_search_on_a_new_process_does_not_walk_the_files(client, mx, monkeypatch):
    from maxxing import cmd_search
    sid = _session_with_words()
    monkeypatch.setitem(search._state, "full_at", 0.0)             # a process that has built nothing yet
    monkeypatch.setitem(search._state, "sessions_at", 0.0)
    walks = []
    real = search._index_files
    monkeypatch.setattr(search, "_index_files", lambda *a, **k: walks.append(1) or real(*a, **k))
    assert "fournisseur" in cmd_search._in_session("Pistache", sid, 1)[0]["text"]
    assert walks == []


def test_session_search_is_strict_first_and_keeps_short_words(client, mx):
    from maxxing import cmd_search
    sid = _session_with_words()
    search.refresh()
    assert any("IA" in h["text"] for h in cmd_search._in_session("IA", sid, 5))
    assert "verte" in cmd_search._in_session("navette verte", sid, 1)[0]["text"]   # both words before "Navette" alone


def test_session_search_excerpt_is_centered_on_the_matched_word(client, mx):
    from maxxing import cmd_search
    sid = _session_with_words()
    search.refresh()
    for q in ("echeancier", "échéancier"):
        assert "échéancier" in cmd_search._in_session(q, sid, 1)[0]["text"], q
    for q in ("ALPHA-403?", "ALPHA-403"):
        assert "ALPHA-403" in cmd_search._in_session(q, sid, 1)[0]["text"], q


def test_search_api_kinds_ignore_spaces_around_the_names(client, mx):
    ws = config.workspace()
    (ws / "memory.md").write_text("# Global\n- le bouvreuil niche ici\n")
    (ws / "notes.md").write_text("un bouvreuil dans la note\n")
    search.refresh()
    def got(kinds):
        return {x["kind"] for x in client.get("/api/search", params={"q": "bouvreuil", "kinds": kinds}).json()["results"]}
    want = got("memory,file")
    assert want == {"memory", "file"}
    for k in ("memory, file", "file, memory", "memory , file"):
        assert got(k) == want, k
