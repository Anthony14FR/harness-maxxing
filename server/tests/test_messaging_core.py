"""The messaging core (maxxing/messaging) with a fake app: linking, refusals, routing to sessions, answers, commands,
numbered choices, alerts, formats."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from maxxing.messaging import core as mcore
from maxxing.messaging import format as mfmt
from maxxing.messaging import store
from maxxing.messaging.base import Button, Caps, Channel, FileIn, Incoming, Sent


class Fake(Channel):
    id = "discord"                 # any known id: settings live under it
    name = "Fake"
    caps = Caps(threads=False, edit=True, buttons=3, reply=True, typing=True, max_chars=200, markdown="markdown")

    def __init__(self, core):
        super().__init__(core)
        self.sent: list[dict] = []
        self.edits: list[tuple] = []
        self.n = 0

    async def send(self, chat, text, *, thread=None, reply_to=None, buttons=None, silent=False, incoming=None):
        self.n += 1
        self.sent.append({"chat": chat, "text": text, "thread": thread, "reply_to": reply_to, "buttons": buttons})
        return Sent(str(self.n), chat, thread)

    async def edit(self, sent, text, buttons=None):
        self.edits.append((sent.msg_id, text, buttons))
        return True

    async def download(self, f: FileIn, dest: Path) -> Path:
        dest.write_bytes(b"data")
        return dest


class FakeService:
    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.messages: list[tuple] = []
        self.stopped: list[str] = []

    def create_session(self, path, source="web", title=None, auto_title=False, **kw):
        sid = f"s{len(self.sessions) + 1}"
        self.sessions[sid] = {"id": sid, "path": path, "title": title or "New", "state": "idle"}
        return self.sessions[sid]

    def get_session(self, sid):
        return self.sessions.get(sid)

    def list_sessions(self, path=None, archived=None):
        return list(reversed(self.sessions.values()))

    def send_message(self, sid, text, attachments=None, source="web", ref=None, **kw):
        self.messages.append((sid, text, attachments, source, ref))
        self.sessions[sid]["state"] = "running"
        return {"queued": False}

    def end_offset(self, sid):
        return 0

    def read_events(self, sid, offset=0):
        return [], offset

    def last_assistant_text(self, sid, turn_only=False):
        return "**Hello** from Claude"

    def ended_turn_text(self, sid, at=None, died=False):
        return self.last_assistant_text(sid, True)

    def stop(self, sid):
        self.stopped.append(sid)
        self.sessions[sid]["state"] = "idle"

    def on_turn_end(self, cb):
        pass


@pytest.fixture
def env(mx, monkeypatch):
    svc = FakeService()
    monkeypatch.setattr(mcore, "_service", lambda: svc)
    c = mcore.Core()
    ch = Fake(c)
    c.channels["discord"] = ch
    return c, ch, svc


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


def test_stranger_is_refused_once_and_link_code_links(env):
    c, ch, svc = env
    store.update("discord", enabled=True)

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="hello", msg_id="1"))
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="hello again", msg_id="2"))
        assert len(ch.sent) == 1 and "Settings" in ch.sent[0]["text"]
        assert not svc.messages
        code = store.new_link("discord")["code"]
        await c.receive(ch, Incoming(chat="dm1", user="u1", text=f"my code {code}", msg_id="3", user_name="Me"))
        st = store.settings("discord")
        assert st["owners"] == ["u1"] and st["home"] == "dm1" and st["enabled"]
        assert store.pending_link("discord") is None
    run(go())


def test_link_in_group_is_refused(env):
    c, ch, _ = env
    code = store.new_link("discord")["code"]

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="g1", user="u1", text=code, private=False))
    run(go())
    assert store.settings("discord")["owners"] == []


def test_message_goes_to_a_session_and_the_answer_comes_back(env):
    c, ch, svc = env
    store.update("discord", enabled=True, owners=["u1"], home="dm1")

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="do it", msg_id="10"))
        assert svc.messages and svc.messages[0][1] == "do it" and svc.messages[0][3] == "discord"
        sid, ref = svc.messages[0][0], svc.messages[0][4]
        await c.on_turn_end({"id": sid, "state": "idle", "last_turn": {"refs": [ref]}}, {"ok": True})
        answer = ch.sent[-1]
        assert "Hello" in answer["text"] and answer["reply_to"] == "10"
        answer_id = str(ch.n)
        assert store.bound("discord", "dm1", answer_id) == sid
        # a second message continues the same session (last one, recent)
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="and then", msg_id="11"))
        assert svc.messages[-1][0] == sid
        # /new starts another one
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="/new", msg_id="12"))
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="third", msg_id="13"))
        assert svc.messages[-1][0] != sid
        # a reply to the first answer goes back to the first session
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="back", msg_id="14", reply_to=answer_id))
        assert svc.messages[-1][0] == sid
        for p in list(c._pending.values()):
            if p.task:
                p.task.cancel()
    run(go())


def test_group_needs_a_mention(env):
    c, ch, svc = env
    store.update("discord", enabled=True, owners=["u1"], home="dm1")

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="g1", user="u1", text="talking to friends", private=False, mentioned=False))
        assert not svc.messages
        await c.receive(ch, Incoming(chat="g1", user="u1", text="@bot hi", private=False, mentioned=True))
        assert svc.messages
        for p in list(c._pending.values()):
            if p.task:
                p.task.cancel()
    run(go())


def test_sessions_open_and_stop(env):
    c, ch, svc = env
    store.update("discord", enabled=True, owners=["u1"], home="dm1")
    a = svc.create_session("p", title="Alpha")
    svc.create_session("p", title="Beta")

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="/sessions"))
        assert "Alpha" in ch.sent[-1]["text"] and ch.sent[-1]["buttons"]
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="/open 2"))
        assert store.last("discord", "dm1")["sid"] == a["id"]
        svc.sessions[a["id"]]["state"] = "running"
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="/stop"))
        assert svc.stopped == [a["id"]]
    run(go())


def test_numbered_choice_without_buttons(env, monkeypatch):
    c, ch, _ = env
    ch.caps = Caps(buttons=0, max_chars=500)
    store.update("discord", enabled=True, owners=["u1"], home="dm1")
    acted = []
    from maxxing import feed
    monkeypatch.setattr(feed, "act", lambda i, a, by: acted.append((i, a, by)) or {"id": i, "actions": []})

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.say(ch, "dm1", "Allow?", buttons=[[Button("Allow", "al:7:allow"), Button("Deny", "al:7:deny")]])
        assert "1 = Allow" in ch.sent[-1]["text"] and ch.sent[-1]["buttons"] is None
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="2"))
    run(go())
    assert acted == [(7, "deny", "discord")]


def _plain_choice_env(env, monkeypatch):
    c, ch, _ = env
    ch.caps = Caps(buttons=0, max_chars=60)
    store.update("discord", enabled=True, owners=["u1"], home="dm1")
    acted = []
    from maxxing import feed
    monkeypatch.setattr(feed, "act", lambda i, a, by: acted.append((i, a)) or {"id": i, "actions": []})
    monkeypatch.setattr(mcore, "SEND_RETRIES", (0.0,))
    return c, ch, acted


def test_a_choice_whose_message_never_arrived_does_not_replace_the_visible_one(env, monkeypatch):
    c, ch, acted = _plain_choice_env(env, monkeypatch)
    real = ch.send
    fail = []

    async def send(*a, **kw):
        if fail:
            raise mcore.ChannelError("down", transient=True)
        return await real(*a, **kw)
    ch.send = send

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.say(ch, "dm1", "First", buttons=[[Button("Read", "al:11:read")]])
        fail.append(1)
        assert await c.say(ch, "dm1", "Second", buttons=[[Button("Save", "al:22:save")]]) == []
        fail.clear()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="1"))
    run(go())
    assert acted == [(11, "read")]


def test_a_choice_cut_in_parts_is_installed_with_the_last_one_and_at_once(env, monkeypatch):
    c, ch, acted = _plain_choice_env(env, monkeypatch)
    real = ch.send
    broken = []

    async def send(chat, text, **kw):
        if broken and "Reply with the number" in text:
            raise mcore.ChannelError("down", transient=True)
        return await real(chat, text, **kw)
    ch.send = send

    async def answer_during_bind(*a, **kw):                      # the person answers right after the delivery
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="1"))
    monkeypatch.setattr(mcore, "_remember", answer_during_bind)

    async def go():
        c.loop = asyncio.get_running_loop()
        long = "word " * 40
        await c.say(ch, "dm1", "First", buttons=[[Button("Read", "al:11:read")]])
        broken.append(1)                                         # the part with the options is the one that fails
        await c.say(ch, "dm1", long, buttons=[[Button("Save", "al:22:save")]], bind="x")
        assert len(ch.sent) > 3 and acted == [(11, "read")]      # the old choice stays
        broken.clear()
        await c.say(ch, "dm1", long, buttons=[[Button("Save", "al:33:save")]], bind="x")
    run(go())
    assert acted == [(11, "read"), (33, "save")]


def test_alert_goes_home_with_buttons_and_is_edited(env, monkeypatch):
    c, ch, _ = env
    store.update("discord", enabled=True, owners=["u1"], home="dm1")
    ev = {"id": 5, "title": "Agent wants to run rm", "body": "rm -rf x", "level": "warning", "ref": "approval:r1",
          "actions": [{"id": "allow", "label": "Allow"}, {"id": "deny", "label": "Deny", "style": "danger"},
                      {"id": "open", "label": "Open"}]}

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.alert(ev)
        msg = ch.sent[-1]
        assert msg["chat"] == "dm1" and [b.data for b in msg["buttons"][0]] == ["al:5:allow", "al:5:deny"]
        await c.alert_update("discord", {**ev, "resolved": True, "resolution": "Allowed"})
        assert ch.edits and ch.edits[-1][2] is None and "Allowed" in ch.edits[-1][1]
    run(go())



def test_alert_reaches_the_next_app_when_one_app_state_is_damaged(env, mx):
    """discord.json unreadable: the alert still goes out on Slack (an approval request is never lost)."""
    c, ch, _ = env

    class Slack(Fake):
        id = "slack"
    sl = Slack(c)
    c.channels["slack"] = sl
    for cid in ("discord", "slack"):
        store.update(cid, enabled=True, owners=["u1"], home="dm1")
    p = mx["state"] / "messaging" / "discord.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json")
    ev = {"id": 7, "title": "Agent wants to run rm", "body": "rm -rf x", "level": "warning", "ref": "approval:r1",
          "actions": [{"id": "allow", "label": "Allow"}]}

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.alert(ev)
        assert ch.sent and sl.sent
        await c.alert_update(None, {**ev, "resolved": True, "resolution": "Allowed"})
        assert sl.edits
    run(go())
    assert p.read_text() == "{not json"

def test_files_are_saved_in_the_topic(env, mx):
    c, ch, svc = env
    store.update("discord", enabled=True, owners=["u1"], home="dm1")

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="", msg_id="9", files=[FileIn(ref="x", name="a.pdf")]))
        for p in list(c._pending.values()):
            if p.task:
                p.task.cancel()
    run(go())
    _, text, files, _, _ = svc.messages[-1]
    assert files and Path(files[0]).name == "a.pdf" and "/attachments/discord/" in files[0]
    assert "a.pdf" in text


def test_a_file_with_a_long_cjk_name_reaches_the_session(env, mx):
    """A file of 150 CJK characters (450 bytes) could not be saved ("File name too long"): the message was lost."""
    c, ch, svc = env
    store.update("discord", enabled=True, owners=["u1"], home="dm1")
    raw = "\u6587" * 150 + ".pdf"

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="", msg_id="9", files=[FileIn(ref="x", name=raw)]))
        for p in list(c._pending.values()):
            if p.task:
                p.task.cancel()
    run(go())
    _, _, files, _, _ = svc.messages[-1]
    assert files and Path(files[0]).exists() and Path(files[0]).name.endswith(".pdf")
    assert Path(files[0]).name.startswith("\u6587") and len(Path(files[0]).name.encode()) <= 200


@pytest.mark.parametrize("flavour,expect", [
    ("slack", "*Title*\n• *bold* and <https://x.io|link>"),
    ("whatsapp", "*Title*\n• *bold* and link (https://x.io)"),
    ("plain", "Title\n• bold and link (https://x.io)"),
])
def test_formats(flavour, expect):
    assert mfmt.convert("# Title\n- **bold** and [link](https://x.io)", flavour) == expect


def test_split_keeps_code_blocks_closed():
    text = "intro\n```\n" + "\n".join(f"line {k}" for k in range(80)) + "\n```\nend"
    parts = mfmt.split(text, 200)
    assert len(parts) > 2 and all(len(p) <= 200 for p in parts)
    assert all(p.count("```") % 2 == 0 for p in parts)


@pytest.mark.parametrize("fence", ["~~~", "````"])
def test_a_tilde_or_long_fence_is_opened_as_it_is_closed_and_reopened_when_cut(fence):
    """Markdown apps (Discord, Teams): a ~~~ block was opened as ~~~ but closed as ```, and split() only knows ```:
    the closing ``` opened a block that swallowed the rest, and a cut block was neither closed nor reopened."""
    assert mfmt.convert(f"{fence}py\ncode\n{fence}\nafter", "markdown") == "```py\ncode\n```\nafter"
    parts = mfmt.render(f"intro\n{fence}\n" + "\n".join(f"line {k}" for k in range(150)) + f"\n{fence}\nend", "markdown", 400)
    assert len(parts) > 2 and all(p.count("```") % 2 == 0 for p in parts)
    assert parts[-1].endswith("end") and not any(fence in p for p in parts)


@pytest.mark.parametrize("fence", ["~~~", "````"])
def test_a_backtick_line_inside_a_tilde_or_long_fence_stays_in_the_block(fence):
    out = mfmt.convert(f"{fence}\n```py\n@everyone **bold**\n{fence}\nafter", "markdown")
    lines = out.split("\n")
    assert [ln for ln in lines if ln.startswith("```")] == ["```", "```"], out   # one block: opened, closed
    assert lines[-1] == "after" and "@everyone **bold**" in lines[1:-2]
    parts = mfmt.render(f"{fence}\n```\n" + "\n".join(f"line {k}" for k in range(150)) + f"\n{fence}\nend", "markdown", 400)
    for p in parts:                                     # each cut part: every line of code inside a block
        inside = False
        for ln in p.split("\n"):
            if ln.startswith("```"):
                inside = not inside
            elif ln.startswith("line"):
                assert inside, parts


def test_api_lists_the_apps(client):
    r = client.get("/api/messaging")
    assert r.status_code == 200
    ids = [a["id"] for a in r.json()["apps"]]
    assert "discord" in ids and "whatsapp" in ids


def test_relay_needs_the_key(client):
    r = client.post("/api/messaging/relay", json={"what": "report"}, headers={"X-Maxxing": "1"})
    assert r.status_code == 403


def test_an_attachment_name_held_by_a_dangling_link_is_not_used(tmp_path):
    outside = tmp_path / "outside.txt"
    folder = tmp_path / "attachments"
    folder.mkdir()
    (folder / "invoice.pdf").symlink_to(outside)        # a link planted where the next file would land
    dest = mcore._unique(folder / "invoice.pdf")
    assert dest.name == "invoice-2.pdf"
    dest.write_text("chat file")                        # what a bridge writing through the path does
    assert not outside.exists()


def test_two_attachments_of_the_same_name_at_once_get_two_names(tmp_path):
    folder = tmp_path / "attachments"
    a = mcore._unique(folder / "report.pdf")
    b = mcore._unique(folder / "report.pdf")             # the first one is not written yet
    assert a != b and a.exists() and b.name == "report-2.pdf"


@pytest.mark.parametrize("raw", ["a" * 200 + ".pdf", "\u6587" * 150 + ".pdf", "\u6587" * 90 + ".pdf"])
def test_a_long_attachment_name_keeps_its_extension_and_fits_a_file_name(raw, tmp_path):
    """The name was cut to 120 characters: the extension was lost, and 85 CJK characters or more (3 bytes each)
    went past the 255 bytes Linux allows, so the file could not be created."""
    name = mcore._safe_name(raw, "file")
    assert name.endswith(".pdf") and len(name) <= 120 and len(name.encode()) <= 200
    assert mcore._unique(tmp_path / name).exists()


def test_a_short_attachment_name_is_kept_as_it_is():
    assert mcore._safe_name("_report 2026.pdf_", "file") == "report 2026.pdf"
    assert mcore._safe_name("", "file") == "file"


def test_a_tab_before_backticks_inside_a_block_does_not_close_it():
    """A tab is 4 columns (CommonMark): a tab + ``` line is code, not the closer - it closed the block, the rest
    came out as text and an orphan fence was left open."""
    out = mfmt.convert("```\n\t```\nx\n```", "markdown")
    assert out.count("\n```") == 1 and out.startswith("```\n\t`") and out.endswith("\nx\n```")


@pytest.mark.parametrize("cid", ["discord", "slack", "signal", "matrix"])
def test_owner_message_reaches_its_session_with_a_damaged_state_file(mx, monkeypatch, cid):
    """messaging/<id>.json unreadable (kept as it is): the owner's messages still go to a session, nothing is lost."""
    svc = FakeService()
    monkeypatch.setattr(mcore, "_service", lambda: svc)
    c = mcore.Core()

    class F(Fake):
        id = cid
    ch = F(c)
    c.channels[cid] = ch
    store.update(cid, enabled=True, owners=["u1"], home="dm1")
    p = mx["state"] / "messaging" / f"{cid}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json")

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="do it", msg_id="10"))
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="again", msg_id="11"))
        for pend in list(c._pending.values()):
            if pend.task:
                pend.task.cancel()
    run(go())
    assert [m[1] for m in svc.messages] == ["do it", "again"]
    assert p.read_text() == "{not json"                # never written over


def test_wrong_link_codes_sent_at_once_are_capped(env, monkeypatch):
    """40 codes from 40 chats at the same time (one queue per chat): no more than LINK_MISSES wrong ones are compared
    with the pending code before it is burnt."""
    c, ch, _ = env
    store.update("discord", enabled=True)
    real = store.new_link("discord")["code"]
    compared = []
    orig = mcore.hmac.compare_digest
    monkeypatch.setattr(mcore.hmac, "compare_digest", lambda a, b: compared.append(a) or orig(a, b))
    wrong = [f"HM-{100000 + i}" for i in range(41) if f"HM-{100000 + i}" != real][:39]

    async def go():
        c.loop = asyncio.get_running_loop()
        msgs = [c.receive(ch, Incoming(chat=f"dm{i}", user=f"att{i}", text=g, msg_id=str(i)))
                for i, g in enumerate(wrong)]
        msgs.append(c.receive(ch, Incoming(chat="dmX", user="attX", text=real, msg_id="X")))
        await asyncio.gather(*msgs)
    run(go())
    assert len([a for a in compared if a.decode() != real]) <= mcore.LINK_MISSES
    assert store.pending_link("discord") is None
    assert store.settings("discord")["owners"] in ([], ["attX"])


def test_a_very_long_code_line_never_leaves_an_empty_block_behind():
    code = "a" * 2500
    parts = mfmt.split(mfmt.convert(f"intro\n\n```py\n{code}\n```", "markdown"), 2000)
    assert parts[0] == "intro" and all(len(p) <= 2000 for p in parts)
    assert not any(p.replace("```py", "").replace("```", "").strip() == "" for p in parts)
    assert parts[1].startswith("```py\n") and "".join(parts).count("a") == 2500


def test_fenced_code_under_a_list_item_may_be_indented_by_four_or_more():
    md = "10. Step\n    ```bash\n    echo **x** _a_\n    ```\n    after"
    assert mfmt.convert(md, "markdown") == "10. Step\n```bash\necho **x** _a_\n```\n    after"
    # no list before: four spaces make an indented code block, not a fence (unchanged)
    assert mfmt.convert("text\n\n    ```bash\n    x\n    ```", "markdown") == "text\n\n    ```bash\n    x\n    ```"


@pytest.mark.parametrize("md,expect", [
    ("see [Python](https://x.io/Python_(language)) now", "see <https://x.io/Python_(language)|Python> now"),
    ("[a](https://x.io/f(1)/g(2)) and [b](https://y.io)", "<https://x.io/f(1)/g(2)|a> and <https://y.io|b>"),
    ("(see [a](https://x.io))", "(see <https://x.io|a>)"),           # the outer parenthesis is not the link's
    ("[a](https://x.io/(b) c", "<https://x.io/(b|a> c"),             # never closed: up to the first one, as before
])
def test_a_slack_link_keeps_the_parentheses_of_its_address(md, expect):
    assert mfmt.convert(md, "slack") == expect


def test_a_plain_link_whose_text_is_an_address_with_parentheses_is_written_once():
    url = "https://x.io/Python_(language)"
    assert mfmt.convert(f"[{url}]({url})", "plain") == url
def test_a_free_attachment_name_builds_no_fallback_names(tmp_path, monkeypatch):
    """The 998 numbered names and the random one were all built before the first try, for every file received."""
    import pathlib
    made = []
    real = pathlib.PurePath.with_name
    monkeypatch.setattr(pathlib.PurePath, "with_name", lambda self, n: made.append(n) or real(self, n))
    assert mcore._unique(tmp_path / "report.txt").name == "report.txt" and not made
    assert mcore._unique(tmp_path / "report.txt").name == "report-2.txt" and len(made) == 1
    (tmp_path / "x.txt").touch()
    assert mcore._unique(tmp_path / "x.txt").name == "x-2.txt"
