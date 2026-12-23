"""Bug hunt on the shared messaging core: turn ends, numbered choices, /open, link-code guessing, threads, deleted
sessions, alert errors on numbered answers, two-step sign-in from an app, the relay thread."""
from __future__ import annotations

import asyncio
import time

import pytest

from maxxing import twofactor
from maxxing.messaging import core as mcore
from maxxing.messaging import notify, store
from maxxing.messaging.base import Button, Caps, ChannelError, Incoming

from test_messaging_core import Fake, FakeService, run


@pytest.fixture
def env(mx, monkeypatch):
    svc = FakeService()
    monkeypatch.setattr(mcore, "_service", lambda: svc)
    c = mcore.Core()
    ch = Fake(c)
    c.channels["discord"] = ch
    store.update("discord", enabled=True, owners=["u1"], home="dm1")
    return c, ch, svc


def _cancel(c):
    for p in list(c._pending.values()):
        if p.task:
            p.task.cancel()


def test_turn_without_text_never_repeats_the_answer_before(env):
    c, ch, svc = env
    asked = []
    svc.last_assistant_text = lambda sid, turn_only=False: "old"
    # the turn that ended, by its start: never the turn after it, already running from the queue
    svc.ended_turn_text = lambda sid, at=None, died=False: asked.append(at) or ""

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="do it", msg_id="10"))
        sid, ref = svc.messages[-1][0], svc.messages[-1][4]
        await c.on_turn_end({"id": sid, "state": "idle", "last_turn": {"refs": [ref], "at": 12.5}}, {"ok": True})
    run(go())
    assert asked == [12.5] and "old" not in ch.sent[-1]["text"]


def test_a_turn_that_died_unrecorded_ends_the_wait(env):
    c, ch, svc = env

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="do it", msg_id="10"))
        sid = svc.messages[-1][0]
        # last_turn is the turn before (no ref of ours), the session is in error: nothing else will come
        await c.on_turn_end({"id": sid, "state": "error", "error": "boom", "last_turn": {"refs": ["older"]},
                             "turn_died": True}, None)
        assert sid not in c._pending
    run(go())
    assert "boom" in ch.sent[-1]["text"]


def test_each_answer_replies_to_its_own_message_and_gets_a_fresh_status(env):
    c, ch, svc = env

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="first", msg_id="10"))
        sid, r1 = svc.messages[-1][0], svc.messages[-1][4]
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="second", msg_id="11"))
        r2 = svc.messages[-1][4]
        assert svc.messages[-1][0] == sid
        from maxxing.messaging.base import Sent
        c._pending[sid].status, c._pending[sid].steps = Sent("st", "dm1"), 4
        await c.on_turn_end({"id": sid, "state": "running", "last_turn": {"refs": [r1]}}, {"ok": True})
        assert ch.sent[-1]["reply_to"] == "10"
        p = c._pending[sid]
        assert p.status is None and p.steps == 0          # turn 2 does not edit turn 1's finished status
        await c.on_turn_end({"id": sid, "state": "idle", "last_turn": {"refs": [r2]}}, {"ok": True})
        assert ch.sent[-1]["reply_to"] == "11" and sid not in c._pending
        _cancel(c)
    run(go())


def test_open_zero_or_negative_is_refused(env):
    c, ch, svc = env
    svc.create_session("p", title="Alpha")
    svc.create_session("p", title="Beta")

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="/sessions"))
        for arg in ("0", "-1"):
            await c.receive(ch, Incoming(chat="dm1", user="u1", text=f"/open {arg}"))
            assert "No session" in ch.sent[-1]["text"]
        assert not store.last("discord", "dm1")
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="/OPEN@hmbot 1"))
        assert store.last("discord", "dm1")["sid"] == "s2"
    run(go())


def test_a_number_after_another_message_goes_to_claude_not_to_an_old_choice(env, monkeypatch):
    c, ch, svc = env
    ch.caps = Caps(buttons=0, max_chars=500)
    acted = []
    from maxxing import feed
    monkeypatch.setattr(feed, "act", lambda i, a, by: acted.append((i, a)) or {"id": i, "actions": []})

    async def go():
        c.loop = asyncio.get_running_loop()
        sent = await c.say(ch, "dm1", "Allow?", buttons=[[Button("Allow", "al:7:allow"), Button("Deny", "al:7:deny")]])
        await c.say(ch, "dm1", "Claude: pick option 1 or 2")      # an answer of Claude in between
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="2", msg_id="20"))
        assert acted == [] and svc.messages[-1][1] == "2"
        # replying to the choice itself still answers it
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="1", msg_id="21", reply_to=sent[-1].msg_id))
        assert acted == [(7, "allow")]
        _cancel(c)
    run(go())


def test_numbered_answer_that_fails_says_why(env, monkeypatch):
    c, ch, _ = env
    ch.caps = Caps(buttons=0, max_chars=500)
    from maxxing import feed

    def boom(i, a, by):
        raise feed.FeedError(404, "not_found", "No such event")
    monkeypatch.setattr(feed, "act", boom)

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.say(ch, "dm1", "Allow?", buttons=[[Button("Allow", "al:7:allow")]])
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="1"))
    run(go())
    assert "No such event" in ch.sent[-1]["text"]


def test_guessing_link_codes_burns_the_code(env):
    c, ch, _ = env
    store.update("discord", owners=[], home="")
    code = store.new_link("discord")["code"]
    wrong = "HM-100000" if code != "HM-100000" else "HM-100001"

    async def go():
        c.loop = asyncio.get_running_loop()
        for k in range(mcore.LINK_MISSES):
            await c.receive(ch, Incoming(chat="x", user="evil", text=wrong, msg_id=str(k)))
        await c.receive(ch, Incoming(chat="x", user="evil", text=code, msg_id="99"))
    run(go())
    assert store.settings("discord")["owners"] == [] and store.pending_link("discord") is None


def test_one_wrong_code_does_not_stop_the_owner(env):
    c, ch, _ = env
    store.update("discord", owners=[], home="")
    code = store.new_link("discord")["code"]

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm9", user="me", text="HM-000000", msg_id="1"))
        await c.receive(ch, Incoming(chat="dm9", user="me", text=code, msg_id="2"))
    run(go())
    assert store.settings("discord")["owners"] == ["me"]


def test_new_in_a_thread_takes_the_thread_over(env):
    c, ch, svc = env
    ch.caps = Caps(threads=True, edit=True, buttons=3, max_chars=500, markdown="markdown")

    async def go():
        c.loop = asyncio.get_running_loop()
        old = svc.create_session("p", title="Old")
        store.set_thread("discord", old["id"], "dm1", "T1", "Old")
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="/new", thread="T1"))
        new = list(svc.sessions)[-1]
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="hello", thread="T1", msg_id="5"))
        assert svc.messages[-1][0] == new != old["id"]
        _cancel(c)
    run(go())


def test_a_deleted_session_behind_a_reply_or_thread_starts_a_new_one(env):
    c, ch, svc = env
    ch.caps = Caps(threads=True, edit=True, buttons=3, max_chars=500, markdown="markdown")

    async def go():
        c.loop = asyncio.get_running_loop()
        store.bind("discord", "dm1", ["m1"], "gone1")
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="hi", msg_id="2", reply_to="m1"))
        assert svc.messages[-1][0] in svc.sessions
        store.set_thread("discord", "gone2", "dm1", "T9")
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="in thread", msg_id="3", thread="T9"))
        sid = svc.messages[-1][0]
        assert sid in svc.sessions and store.sid_of_thread("discord", "dm1", "T9") == sid
        _cancel(c)
    run(go())


# ---- two-step sign-in from an app ------------------------------------------------------------
def _challenge(cid="c1", expires_in=60.0):
    now = time.time()
    c = twofactor.Challenge(id=cid, code="123456", purpose="login", ip="1.2.3.4", ua="x", expires=now + expires_in,
                            created=now)
    with twofactor._lock:
        twofactor._ch[cid] = c
    return c


def test_answer_from_app_only_with_two_step_on_there(env):
    twofactor.reset()
    try:
        c = _challenge()
        assert twofactor.answer_from_app("c1", True, "discord") is False    # two_factor off for discord
        assert c.status == "pending"
        store.update("discord", two_factor=True)
        assert twofactor.answer_from_app("c1", True, "discord") is True and c.status == "approved"
        assert twofactor.answer_from_app("c1", False, "discord") is False   # replay of the other button
        _challenge("c2", expires_in=-1)
        assert twofactor.answer_from_app("c2", True, "discord") is False    # expired
    finally:
        twofactor.reset()


def test_removing_the_last_app_turns_two_step_off(env):
    store.update("discord", two_factor=True)
    twofactor.set_on(True)
    assert twofactor.available() and twofactor.is_on()
    twofactor.app_removed("discord")            # api/messaging.py calls it before the settings are dropped
    assert not twofactor.is_on()


def test_two_step_button_from_a_stranger_is_refused(env):
    c, ch, _ = env
    store.update("discord", two_factor=True)
    twofactor.reset()
    try:
        chal = _challenge()

        async def go():
            c.loop = asyncio.get_running_loop()
            return await c.button(ch, "dm1", "evil", "2fa:c1:ok")
        assert run(go()) == "⛔" and chal.status == "pending"
    finally:
        twofactor.reset()


def test_relay_thread_is_not_a_daemon(mx, monkeypatch):
    store.update("discord", enabled=True)
    started = []

    class T:
        def __init__(self, target, args, daemon=None):
            started.append(daemon)

        def start(self):
            pass
    monkeypatch.setattr(notify.threading, "Thread", T)
    monkeypatch.setattr(mcore, "_core", None)
    notify.report("crons", "done")
    assert started == [False]


def test_an_app_that_cannot_edit_never_reads_the_turn_events(env, monkeypatch):
    c, ch, svc = env
    ch.caps = Caps(threads=False, edit=False, buttons=3, reply=True, typing=True, max_chars=200, markdown="markdown")
    reads = []
    svc.read_events = lambda sid, offset=0: reads.append(sid) or ([], offset)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(mcore.asyncio, "sleep", lambda s: real_sleep(0))

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="do it", msg_id="10"))
        await real_sleep(0.3)
        _cancel(c)
    run(go())
    assert reads == []


def test_conversation_locks_go_away_once_unused(env):
    c, ch, svc = env

    async def go():
        c.loop = asyncio.get_running_loop()
        await c.receive(ch, Incoming(chat="dm1", user="u1", text="do it", msg_id="10"))
        _cancel(c)
    run(go())
    import gc
    gc.collect()
    assert len(c._lanes) == 0


def _flaky(ch, fail_at: set[int], **err):
    """ch.send fails with ChannelError on the given call numbers (1-based); returns the list of texts it received."""
    got: list[str] = []
    real = ch.send

    async def send(chat, text, **kw):
        got.append(text)
        if len(got) in fail_at:
            raise ChannelError("Discord: HTTP 503", **err)
        return await real(chat, text, **kw)
    ch.send = send
    return got


def _long(ch, monkeypatch):
    ch.caps = Caps(buttons=0, max_chars=100)
    monkeypatch.setattr(mcore, "SEND_RETRIES", (0, 0))
    return "\n\n".join(f"paragraph {k} " + "x" * 80 for k in range(4))


def test_a_part_that_failed_on_a_transient_error_is_sent_again(env, monkeypatch):
    c, ch, _ = env
    text = _long(ch, monkeypatch)
    got = _flaky(ch, {2}, code="error", transient=True)
    sent = run(c.say(ch, "dm1", text))
    assert len(sent) == 4 and len(got) == 5 and got[1] == got[2]     # the 2nd part twice, the others once


def test_a_refused_part_is_never_sent_again(env, monkeypatch):
    c, ch, _ = env
    text = _long(ch, monkeypatch)
    got = _flaky(ch, {2}, code="forbidden")
    assert len(run(c.say(ch, "dm1", text))) == 1 and len(got) == 2


def test_a_part_that_keeps_failing_stops_after_the_retries_and_says_the_rest_is_in_harness(env, monkeypatch):
    c, ch, _ = env
    text = _long(ch, monkeypatch)
    got = _flaky(ch, {2, 3, 4}, code="error", transient=True)
    assert len(run(c.say(ch, "dm1", text))) == 1
    assert len(got) == 5 and "Harness" in got[-1] and ch.sent[-1]["text"] == got[-1]
