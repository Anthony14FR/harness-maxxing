"""Steer keeps Claude's background work: the steered message goes to the SAME claude process (stream-json input,
an `interrupt` control request), so background commands / sub-agents are never killed; Stop still kills all."""
from __future__ import annotations

import json
import time

import pytest

from maxxing.engines import claude_code
from maxxing.sessions import runner as runner_mod

from conftest import all_events, wait_for, wait_idle


def calls(mx) -> list[dict]:
    f = mx["fake_dir"] / "calls.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _raw(mx, sid: str) -> list[dict]:
    from maxxing.sessions import store
    return [json.loads(x) for x in store.log_path(sid).read_text().splitlines() if x.strip()]


def _bg_started(mx, sid: str) -> bool:
    return any(e["type"] == "task" and e.get("state") == "running" and "kind" in e for e in _raw(mx, sid))


def test_steer_while_a_background_task_runs_adds_the_message_without_interrupting(client, topic, mx, monkeypatch):
    """B2.15: background work runs - the steer never interrupts (an interrupt could cut that work): the message is
    added to the turn, the task goes on and finishes, in ONE process."""
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "4")
    sid = client.post("/api/sessions", json={"path": topic, "message": "PAUSE BGTASK:keep long job"}).json()["id"]
    wait_for(lambda: _bg_started(mx, sid), 10)
    client.post(f"/api/sessions/{sid}/messages", json={"text": "also check X NOTOOL"})
    assert client.post(f"/api/sessions/{sid}/steer").json()["steered"] is True
    s = wait_idle(client, sid, 30)
    assert (mx["fake_dir"] / "bg-keep.done").exists()                                 # the background task finished
    assert s["state"] == "idle" and s["error"] is None
    c = calls(mx)
    assert [x.get("continued", False) for x in c] == [False, True]                   # ONE claude process
    evs = all_events(client, sid)
    assert [e["text"] for e in evs if e["type"] == "user"] == ["PAUSE BGTASK:keep long job", "also check X NOTOOL"]
    assert not any(e["type"] == "note" and e["text"].startswith(("Interrupted", "Stopped")) for e in evs)
    assert any(e["type"] == "note" and "without stopping it" in e["text"] for e in evs)
    texts = [e["text"] for e in evs if e["type"] == "assistant"]
    assert not any("interrupted your previous turn" in t for t in texts)             # never interrupted
    assert any("Background task keep finished" in t for t in texts)                  # Claude's own follow-up
    assert not any(e["type"] == "result" and e.get("ok") is False for e in _raw(mx, sid))
    assert all(e["code"] == 0 for e in _raw(mx, sid) if e["type"] == "mx_done")


def test_steer_while_only_background_tasks_run_just_adds_the_message(client, topic, mx, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "5")
    sid = client.post("/api/sessions", json={"path": topic, "message": "BGTASK:bg NOTOOL"}).json()["id"]
    wait_for(lambda: any(e["type"] == "result" for e in _raw(mx, sid)), 10)          # the turn answered...
    assert client.get(f"/api/sessions/{sid}").json()["state"] == "running"           # ...the task still runs
    client.post(f"/api/sessions/{sid}/messages", json={"text": "status? NOTOOL"})
    assert client.post(f"/api/sessions/{sid}/steer").json()["steered"] is True
    s = wait_idle(client, sid, 30)
    assert (mx["fake_dir"] / "bg-bg.done").exists() and s["error"] is None and s["turns"] == 2
    assert [x.get("continued", False) for x in calls(mx)] == [False, True]
    evs = all_events(client, sid)
    assert not any(e["type"] == "note" and e["text"] in ("Stopped.",) for e in evs)
    assert any("interrupted your previous turn" in e["text"] for e in evs if e["type"] == "assistant")


def test_steer_without_stream_input_waits_instead_of_killing(client, topic, mx, monkeypatch):
    """Old way (stdin closed at once): nothing can reach the turn but a kill - the steered message waits for the
    turn's end instead, and its background task finishes."""
    monkeypatch.setenv("MAXXING_STREAM_INPUT", "0")
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "3")
    sid = client.post("/api/sessions", json={"path": topic, "message": "PAUSE BGTASK:gone job"}).json()["id"]
    wait_for(lambda: _bg_started(mx, sid), 10)
    client.post(f"/api/sessions/{sid}/messages", json={"text": "other NOTOOL"})
    assert client.post(f"/api/sessions/{sid}/steer").json()["steered"] is True
    s = wait_idle(client, sid, 30)
    assert s["error"] is None and s["turns"] == 2
    assert [x.get("continued", False) for x in calls(mx)] == [False, False]          # a new process, after
    assert (mx["fake_dir"] / "bg-gone.done").exists()                                 # the task was never cut
    evs = all_events(client, sid)
    assert not any(e["type"] == "note" and e["text"] == "Stopped." for e in evs)


def _closed_stdin_proc(busy: bool = True):
    class P:
        def poll(self):
            return None
    st = runner_mod._Stdin.__new__(runner_mod._Stdin)
    st.closed = True
    pr = runner_mod._Proc(p=P(), stdin=st, lines=iter(()), err_chunks=[], t_err=None)  # type: ignore[arg-type]
    if busy:
        pr.tasks.add("t1")
    return pr


def _queued_steer(monkeypatch, steer: bool = True) -> None:
    m = {"steer_turn": "turn1", "queue": [{"text": "go", **({"steer": True} if steer else {})}]}
    monkeypatch.setattr(runner_mod.store, "read", lambda sid: m)
    monkeypatch.setattr(runner_mod.store, "read_cached", lambda sid: m)


def test_steer_step_never_kills_protected_work_when_stdin_is_closed(monkeypatch):
    _queued_steer(monkeypatch)
    r = runner_mod.Runner("x" * 12)
    monkeypatch.setattr(r, "_kill_child", lambda: pytest.fail("killed"))
    notes: list = []
    monkeypatch.setattr(r, "note", lambda *a, **k: notes.append(a[0]))
    r.steer_pending = True
    assert r._steer_step(_closed_stdin_proc()) is False
    assert not r.stop_flag.is_set() and not r.steer_pending and notes == [runner_mod.STEER_WAITS]


def test_steer_step_ends_a_turn_without_protected_work_when_stdin_is_closed(monkeypatch):
    """Nothing to protect and no interrupt can reach the turn: it ends as it always did."""
    _queued_steer(monkeypatch)
    r = runner_mod.Runner("x" * 12)
    killed: list = []
    monkeypatch.setattr(r, "_kill_child", lambda: killed.append(1))
    r.steer_pending = True
    assert r._steer_step(_closed_stdin_proc(busy=False)) is False
    assert r.stop_flag.is_set() and killed and not r.steer_pending


def test_a_steer_signal_never_kills_a_running_process(monkeypatch):
    """SIGUSR1 only sets a flag once a process runs (the reading loop decides); before the process exists the turn
    has nothing to protect and ends before it starts."""
    r = runner_mod.Runner("x" * 12)
    _queued_steer(monkeypatch)
    r.turn_id = "turn1"
    r.on_steer()
    assert r.interrupted and r.stop_flag.is_set()
    r.stop_flag.clear()
    monkeypatch.setattr(r, "_kill_child", lambda: pytest.fail("killed"))
    r.proc = _closed_stdin_proc()
    r.on_steer()
    assert r.steer_pending and not r.stop_flag.is_set()


@pytest.mark.parametrize("mode", ["closed", "single", "before_proc"])
def test_a_steered_message_taken_back_never_stops_the_turn(monkeypatch, mode):
    """Edit / Clear removed the steered message before the signal (no process yet) or before the reading loop's
    step (input closed, or an engine that takes one message): the turn goes on, nothing is stopped."""
    _queued_steer(monkeypatch, steer=False)
    r = runner_mod.Runner("x" * 12)
    r.turn_id = "turn1"
    monkeypatch.setattr(r, "_kill_child", lambda: pytest.fail("killed"))
    if mode == "before_proc":
        r.on_steer()
        assert not r.stop_flag.is_set() and not r.interrupted
        return
    pr = _closed_stdin_proc(busy=False)
    if mode == "single":
        pr.stream = False
    r.steer_pending = r.interrupted = True
    assert r._steer_step(pr) is False
    assert not r.stop_flag.is_set() and not r.steer_pending and not r.interrupted


def test_a_steer_waits_for_a_background_launch_to_be_confirmed(monkeypatch):
    """The turn answered but a background launch is not announced yet: the steered message is not written (a message
    now would cut the launch short); it stays queued and goes in once the task is announced, or the launch expires."""
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "steer": True})
    pr.agents.clear()
    pr.turn_done = True
    pr.launching = {"a1": None}
    r.steer_pending = True
    assert r._steer_step(pr) is False and r.steer_pending and meta["queue"][0]["steer"] is True
    pr.launching.clear()                                                              # the task was announced
    assert r._steer_step(pr) is True and not r.steer_pending
    assert meta["queue"][0]["steer"] is True                                          # still queued for the next turn
    r.steer_pending = True
    meta["queue"].clear()                                                             # taken back while it waited
    assert r._steer_step(pr) is False and not r.steer_pending


def test_stop_still_kills_the_background_task(client, topic, mx, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "3")
    sid = client.post("/api/sessions", json={"path": topic, "message": "SLOW BGTASK:stop job"}).json()["id"]
    wait_for(lambda: _bg_started(mx, sid), 10)
    client.post(f"/api/sessions/{sid}/stop")
    wait_idle(client, sid, 15)
    time.sleep(3.5)
    assert not (mx["fake_dir"] / "bg-stop.done").exists()


def test_a_turn_with_a_background_task_ends_when_the_task_does(client, topic, mx, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "2")
    sid = client.post("/api/sessions", json={"path": topic, "message": "BGTASK:wait NOTOOL"}).json()["id"]
    s = wait_idle(client, sid, 20)
    assert (mx["fake_dir"] / "bg-wait.done").exists() and s["turns"] == 1 and s["error"] is None
    assert any("Background task wait finished" in e["text"] for e in all_events(client, sid) if e["type"] == "assistant")
    s2 = client.post("/api/sessions", json={"path": topic, "message": "plain NOTOOL"}).json()["id"]
    t0 = time.time()
    assert wait_idle(client, s2, 10)["error"] is None and time.time() - t0 < 8        # no background: exits at once


def test_no_hang_when_claude_exits_without_a_result(client, topic):
    sid = client.post("/api/sessions", json={"path": topic, "message": "NORESULT"}).json()["id"]
    s = wait_idle(client, sid, 15)
    assert s["state"] == "error" or s["error"] is not None or s["turns"] == 1


def test_a_message_sent_while_only_background_tasks_run_is_answered_at_once(client, topic, mx, monkeypatch):
    """A background command that never ends (a dev server) no longer holds the next message in the queue."""
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "60")
    sid = client.post("/api/sessions", json={"path": topic, "message": "BGTASK:dev NOTOOL"}).json()["id"]
    wait_for(lambda: any(e["type"] == "result" for e in _raw(mx, sid)), 10)          # answered, the task runs on
    t0 = time.time()
    client.post(f"/api/sessions/{sid}/messages", json={"text": "next one NOTOOL"})
    wait_for(lambda: [e["type"] for e in _raw(mx, sid) if e["type"] in ("mx_user", "mx_done", "result")]
             == ["mx_user", "result", "mx_done", "mx_user", "result"], 10)
    assert time.time() - t0 < 10
    assert [x.get("continued", False) for x in calls(mx)] == [False, True]           # the same process
    assert not (mx["fake_dir"] / "bg-dev.done").exists()                              # the task still runs
    evs = all_events(client, sid)
    assert not any(e["type"] == "note" for e in evs)
    assert not any("interrupted your previous turn" in e["text"] for e in evs if e["type"] == "assistant")
    assert [bool(e.get("same")) for e in evs if e["type"] == "init"] == [False, True]   # the page keeps the task
    client.post(f"/api/sessions/{sid}/stop")
    assert wait_idle(client, sid, 20)["turns"] == 2


def _done_before_second_start(mx, sid: str, name: str) -> bool:
    """The background task `name` finished (its notification is in the journal) before the second process began."""
    raw = _raw(mx, sid)
    over = [i for i, e in enumerate(raw) if e["type"] == "task" and e.get("id") == f"bg_{name}"
            and e.get("state") == "completed"]
    inits = [i for i, e in enumerate(raw) if e["type"] == "init"]
    return bool(over) and len(inits) >= 2 and over[0] < inits[-1]


@pytest.mark.parametrize("change", [{"plan_mode": True, "model": "other-model"}, {"model": "other-model"},
                                    {"effort": "high"}, {"permission_mode": "acceptEdits"}])
def test_a_message_after_a_settings_change_waits_for_the_background_task(client, topic, mx, monkeypatch, change):
    """B2.3: Plan mode, the model, the effort or the permissions changed while a background task runs: the message
    needs a new process - it waits for the task to end (never stopped), then runs with the new settings."""
    from maxxing.sessions import store
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "4")
    sid = client.post("/api/sessions", json={"path": topic, "message": "BGTASK:bg NOTOOL"}).json()["id"]
    wait_for(lambda: any(e["type"] == "result" for e in _raw(mx, sid)), 10)
    store.update(sid, **change)
    client.post(f"/api/sessions/{sid}/messages", json={"text": "edit files NOTOOL"})
    s = wait_idle(client, sid, 30)
    c = calls(mx)
    assert [x.get("continued", False) for x in c] == [False, False] and s["error"] is None
    assert (mx["fake_dir"] / "bg-bg.done").exists() and _done_before_second_start(mx, sid, "bg")
    argv = c[1]["argv"]
    if "model" in change:
        assert "other-model" in argv
    if change.get("plan_mode"):
        assert argv[argv.index("--permission-mode") + 1] == "plan"
    evs = all_events(client, sid)
    assert any(e["type"] == "note" and "waits for that work to end" in e["text"] for e in evs)
    assert not any(e["type"] == "note" and "were stopped" in e["text"] for e in evs)
    assert "turn_wait" not in store.read(sid)
    # the old process's own turn (the task ended) is counted once, the new turn only for itself: 3 x 0.0123
    assert s["cost_usd"] == pytest.approx(0.0369) and s["turns"] == 2


def test_a_steer_after_a_settings_change_waits_and_starts_a_new_process(client, topic, mx, monkeypatch):
    """A steered message neither: Plan mode turned on during the turn, it never reaches the process that runs
    without it - and it never stops that process's background task: it waits for it."""
    from maxxing.sessions import store
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "4")
    sid = client.post("/api/sessions", json={"path": topic, "message": "PAUSE BGTASK:keep long job"}).json()["id"]
    wait_for(lambda: _bg_started(mx, sid), 10)
    store.update(sid, plan_mode=True)
    client.post(f"/api/sessions/{sid}/messages", json={"text": "also check X NOTOOL"})
    assert client.post(f"/api/sessions/{sid}/steer").json()["steered"] is True
    wait_idle(client, sid, 30)
    c = calls(mx)
    assert [x.get("continued", False) for x in c] == [False, False]                  # a new process
    assert c[1]["argv"][c[1]["argv"].index("--permission-mode") + 1] == "plan"
    assert (mx["fake_dir"] / "bg-keep.done").exists() and _done_before_second_start(mx, sid, "keep")


def _own_turn_started_another(mx, sid: str) -> bool:
    raw = _raw(mx, sid)
    return any(e["type"] == "task" and e.get("id") == "bg_two" and "kind" in e for e in raw) \
        and sum(1 for e in raw if e["type"] == "result") == 2


@pytest.mark.parametrize("how", ["send", "steer", "inject"])
def test_a_message_reaches_the_process_whose_last_task_ended_and_which_started_another(client, topic, mx,
                                                                                      monkeypatch, how):
    """The last background task ends: Claude starts a turn by itself a moment later, and that turn may start new
    background work. Its input was closed in between: a message then waited for that work to end, "Add to plan"
    did nothing and a steer killed the whole process (the work with it)."""
    monkeypatch.setenv("FAKE_CLAUDE_BG_S_one", "1")
    monkeypatch.setenv("FAKE_CLAUDE_BG_THEN", "two")
    monkeypatch.setenv("FAKE_CLAUDE_BG_S_two", "6")
    sid = client.post("/api/sessions", json={"path": topic, "message": "BGTASK:one NOTOOL"}).json()["id"]
    wait_for(lambda: _own_turn_started_another(mx, sid), 15)
    assert client.get(f"/api/sessions/{sid}").json()["state"] == "running"           # the second task runs
    client.post(f"/api/sessions/{sid}/messages", json={"text": "status? NOTOOL"})
    if how == "steer":
        assert client.post(f"/api/sessions/{sid}/steer").json()["steered"] is True
    elif how == "inject":
        client.post(f"/api/sessions/{sid}/inject")
    wait_for(lambda: sum(1 for e in _raw(mx, sid) if e["type"] == "mx_user") == 2, 4)
    assert not (mx["fake_dir"] / "bg-two.done").exists()                             # answered while it still runs
    s = wait_idle(client, sid, 30)
    assert (mx["fake_dir"] / "bg-two.done").exists() and s["error"] is None and s["turns"] == 2
    assert [x.get("continued", False) for x in calls(mx)] == [False, True]           # ONE claude process
    evs = all_events(client, sid)
    assert not any(e["type"] == "note" and (e["text"] == "Stopped." or "could not be added" in e["text"])
                   for e in evs)
    assert [e["code"] for e in _raw(mx, sid) if e["type"] == "mx_done"] == [0, 0]


def test_the_process_ends_once_its_last_task_ended_and_claude_said_so(client, topic, mx, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "1")
    t0 = time.time()
    sid = client.post("/api/sessions", json={"path": topic, "message": "BGTASK:one NOTOOL"}).json()["id"]
    s = wait_idle(client, sid, 20)
    assert time.time() - t0 < 8 and s["error"] is None and s["turns"] == 1
    assert any("Background task one finished" in e["text"] for e in all_events(client, sid) if e["type"] == "assistant")


def _track(pr: runner_mod._Proc, raw: dict) -> None:
    """Claude's own line, as the driver hands it to the runner: translated into Harness events."""
    for e in claude_code.translate(raw, set()):
        pr.track(e)


def _proc() -> runner_mod._Proc:
    return runner_mod._Proc(p=None, stdin=None, lines=iter(()), err_chunks=[], t_err=None)   # type: ignore[arg-type]


def test_the_result_of_a_turn_claude_started_itself_is_not_the_answer_to_the_prompt(monkeypatch):
    own = {"type": "result", "origin": {"kind": "task-notification"}, "num_turns": 0}
    init = {"type": "system", "subtype": "init"}
    monkeypatch.setattr(runner_mod, "TASK_SETTLE_S", 0.2)
    pr = _proc()
    pr.sent()
    for ev in (init, own):                               # a task the previous process left, told at the resume
        _track(pr, ev)
    assert pr.turn_done is False and pr.settle() is False
    _track(pr, init)
    _track(pr, {"type": "result"})
    assert pr.turn_done is True and pr.owed is False
    time.sleep(0.25)
    assert pr.settle() is True
    # no prompt waiting: Claude's own turn ends like any turn, the input closes once nothing else can start
    _track(pr, init)
    _track(pr, own)
    assert pr.turn_done is True and pr.settle() is False
    time.sleep(0.25)
    assert pr.settle() is True
    # the prompt was read inside Claude's own turn (no turn of its own follows): over after the wait, never stuck
    pr.sent()
    _track(pr, own)
    assert pr.turn_done is False
    time.sleep(0.25)
    assert pr.settle() is True and pr.turn_done is True and pr.owed is False


def test_the_input_stays_open_a_moment_after_a_background_task_ended(monkeypatch):
    monkeypatch.setattr(runner_mod, "TASK_SETTLE_S", 0.2)
    pr = _proc()
    pr.sent()
    _track(pr, {"type": "system", "subtype": "task_started", "task_id": "t1", "is_backgrounded": True})
    _track(pr, {"type": "result"})
    time.sleep(0.25)
    assert pr.turn_done and pr.tasks == {"t1"} and pr.settle() is True
    _track(pr, {"type": "system", "subtype": "background_tasks_changed", "tasks": []})
    assert not pr.tasks and pr.settle() is False        # Claude is about to start a turn by itself
    _track(pr, {"type": "system", "subtype": "task_notification", "task_id": "other"})   # not one of its tasks
    time.sleep(0.25)
    assert pr.settle() is True


def test_the_turn_knows_its_sub_agents_at_work():
    pr = _proc()
    use = {"type": "assistant", "message": {"id": "m1", "content": [
        {"type": "tool_use", "id": "t1", "name": "Agent", "input": {"description": "Review", "prompt": "Review."}}]}}
    inner = {"type": "assistant", "parent_tool_use_id": "t1", "message": {"id": "m2", "content": [
        {"type": "tool_use", "id": "t2", "name": "Agent", "input": {"description": "Nested", "prompt": "x"}}]}}
    done = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}}
    _track(pr, use)
    _track(pr, inner)                                    # what the sub-agent itself calls: not the turn's
    assert pr.agents == {"t1"}
    _track(pr, done)
    assert pr.agents == set()
    _track(pr, use)
    _track(pr, {"type": "result"})                       # the turn is over: no sub-agent of it can still run
    assert pr.agents == set()


def _steer_runner(monkeypatch, head: dict):
    from contextlib import contextmanager
    meta = {"queue": [head]}

    @contextmanager
    def edit(_sid):
        yield meta
    monkeypatch.setattr(runner_mod.store, "edit", edit)
    monkeypatch.setattr(runner_mod.store, "read_cached", lambda sid: meta)
    r = runner_mod.Runner("x" * 12)
    r.turn_id, r.steer_pending, r.interrupted = "turn1", True, True
    monkeypatch.setattr(r, "note", lambda *a, **k: None)
    monkeypatch.setattr(r, "_kill_child", lambda: pytest.fail("killed"))
    sent: list[str] = []

    class P:
        def poll(self):
            return None
    st = runner_mod._Stdin.__new__(runner_mod._Stdin)
    st.closed = False
    st.send = lambda line, *a: sent.append(line) or True     # type: ignore[method-assign]
    pr = runner_mod._Proc(p=P(), stdin=st, lines=iter(()), err_chunks=[], t_err=None)  # type: ignore[arg-type]
    pr.agents = {"t1"}
    return r, pr, meta, sent


def test_a_steer_while_a_sub_agent_works_adds_the_message_without_stopping_it(monkeypatch):
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "steer": True})
    assert r._steer_step(pr) is False
    assert sent == [] and pr.interrupt_at is None                                    # no interrupt sent
    assert meta["queue"][0] == {"text": "and also X", "inject": "turn1"}             # written into the turn instead
    assert r.inject_pending and not r.steer_pending and not r.interrupted and not r.stop_flag.is_set()


@pytest.mark.parametrize("head", [{"text": "", "steer": True, "voice": ["a.ogg"]},
                                  {"text": "go", "steer": True, "plan_approved": True}])
def test_a_steer_that_cannot_be_added_waits_for_the_sub_agent(monkeypatch, head):
    """A voice message or a plan approval runs as its own turn: while a sub-agent works the steer waits (no
    interrupt), and interrupts once nothing can be cut short any more."""
    r, pr, meta, sent = _steer_runner(monkeypatch, dict(head))
    assert r._steer_step(pr) is False
    assert pr.interrupt_at is None and sent == [] and r.steer_pending and meta["queue"][0]["steer"] is True
    assert r._steer_step(pr) is False and sent == []                                  # still waiting
    pr.agents.clear()                                                                 # the sub-agent's result came
    assert r._steer_step(pr) is False
    assert pr.interrupt_at is not None and len(sent) == 1 and "interrupt" in sent[0]


def test_a_steer_while_only_background_tasks_run_is_added_not_interrupted(monkeypatch):
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "steer": True})
    pr.agents.clear()
    pr.tasks = {"bg_1"}
    assert r._steer_step(pr) is False and sent == [] and pr.interrupt_at is None
    assert meta["queue"][0] == {"text": "and also X", "inject": "turn1"} and r.inject_pending


def test_a_steer_whose_message_was_taken_back_interrupts_nothing(monkeypatch):
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "steer": True})
    pr.agents.clear()
    meta["queue"] = []                                                                # Edit / Clear after the signal
    assert r._steer_step(pr) is False and sent == [] and not r.steer_pending and not r.interrupted


def test_an_unanswered_interrupt_is_never_escalated_to_a_kill(monkeypatch):
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "steer": True})
    pr.agents.clear()
    notes: list = []
    monkeypatch.setattr(r, "note", lambda *a, **k: notes.append(a[0]))
    monkeypatch.setattr(runner_mod, "INTERRUPT_WAIT_S", 0.0)
    assert r._steer_step(pr) is False and len(sent) == 1                              # the interrupt
    time.sleep(0.01)
    for _ in range(3):
        assert r._steer_step(pr) is False
    assert len(sent) == 1 and r.steer_pending and not r.stop_flag.is_set() and notes == [runner_mod.STEER_SLOW]


def test_an_engine_without_interrupt_never_kills_on_a_steer(monkeypatch):
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "steer": True})
    pr.agents.clear()
    monkeypatch.setattr(r.driver, "encode_interrupt", lambda: None)
    assert r._steer_step(pr) is False and sent == [] and not r.stop_flag.is_set()
    assert meta["queue"][0].get("inject") == "turn1"                                  # added to the turn instead


def test_an_inject_waits_without_rewriting_the_meta(monkeypatch):
    """P1: while a sub-agent works, the reading loop comes back to a pending inject on every line - looked at, never
    written (no meta rewrite, no fsync)."""
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "inject": "turn1"})
    r.steer_pending = False
    monkeypatch.setattr(runner_mod.store, "edit", lambda sid: pytest.fail("meta written"))
    r.inject_pending = True
    for _ in range(5):
        r._inject_step(pr)
    assert sent == [] and r.inject_pending


def test_an_inject_after_a_settings_change_waits_for_the_next_process(monkeypatch):
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "inject": "turn1"})
    r.steer_pending = False
    pr.agents.clear()
    monkeypatch.setattr(runner_mod.store, "append_log", lambda *a, **k: None)
    r.turn_key = runner_mod._settings_key({"model": "a"})
    meta["model"] = "b"                                                               # PATCH model during the turn
    r.inject_pending = True
    r._inject_step(pr)
    assert sent == [] and meta["queue"] == [{"text": "and also X"}]                  # runs after the turn instead


def test_an_engine_that_does_not_keep_tasks_gets_no_message_while_they_run(monkeypatch):
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "inject": "turn1"})
    r.steer_pending = False
    pr.agents.clear()
    pr.tasks = {"bg_1"}
    monkeypatch.setattr(type(r.driver), "inject_keeps_tasks", False)
    r.inject_pending = True
    r._inject_step(pr)
    assert sent == [] and r.inject_pending and meta["queue"][0]["inject"] == "turn1"
    assert not r._deliverable(pr)


def test_a_message_added_to_the_turn_waits_for_the_sub_agent_result(monkeypatch):
    # Claude Code ends a sub-agent at once (a partial hand-back) when a message comes in: written after its result
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "inject": "turn1"})
    r.steer_pending = False
    monkeypatch.setattr(runner_mod.store, "append_log", lambda *a, **k: None)
    r.inject_pending = True
    r._inject_step(pr)
    assert sent == [] and r.inject_pending and meta["queue"]                          # waits, still queued
    pr.agents.clear()                                                                 # the sub-agent's result came
    r._inject_step(pr)
    assert len(sent) == 1 and not r.inject_pending and meta["queue"] == []


def test_a_message_added_to_the_turn_that_stdin_cannot_take_goes_back_in_the_queue(monkeypatch):
    """Claude closes its stdin right after the checks: the injected message is put back to run after the turn,
    never only shown in the log and lost."""
    r, pr, meta, sent = _steer_runner(monkeypatch, {"text": "and also X", "inject": "turn1"})
    r.steer_pending = False
    pr.agents.clear()
    monkeypatch.setattr(runner_mod.store, "append_log", lambda *a, **k: None)

    class Gone:
        def write(self, data):
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self):
            pass

        def close(self):
            pass
    pr.stdin = runner_mod._Stdin(Gone())
    r._inject_step(pr)
    wait_for(lambda: meta["queue"], timeout=5)
    assert meta["queue"] == [{"text": "and also X"}]


def test_a_task_moved_to_the_background_later_is_protected():
    """B2.7: started in the foreground, moved to the background by a later update: followed all the same."""
    pr = _proc()
    pr.sent()
    _track(pr, {"type": "system", "subtype": "task_started", "task_id": "t1", "task_type": "local_bash",
                "is_backgrounded": False})
    assert not pr.busy()
    _track(pr, {"type": "system", "subtype": "task_updated", "task_id": "t1", "patch": {"is_backgrounded": True}})
    assert pr.tasks == {"t1"} and pr.busy()
    _track(pr, {"type": "system", "subtype": "task_notification", "task_id": "t1", "status": "completed"})
    assert not pr.busy()


def test_a_task_still_at_work_after_the_answer_is_protected():
    """B2.7: its start was missed (or said no kind): progress after the turn's answer is background work."""
    pr = _proc()
    pr.sent()
    _track(pr, {"type": "system", "subtype": "task_progress", "task_id": "t9", "description": "x"})
    assert not pr.tasks                                  # during the turn: the turn covers it
    _track(pr, {"type": "result"})
    _track(pr, {"type": "system", "subtype": "task_progress", "task_id": "t9", "description": "x"})
    assert pr.tasks == {"t9"} and pr.busy()


def test_a_background_launch_is_protected_until_its_task_is_announced(monkeypatch):
    """B2.7 / B2.5: an async agent between its call and its task: never left unprotected by the launch receipt."""
    monkeypatch.setattr(runner_mod, "LAUNCH_WAIT_S", 0.2)
    pr = _proc()
    pr.sent()
    use = {"type": "assistant", "message": {"id": "m1", "content": [
        {"type": "tool_use", "id": "a1", "name": "Agent",
         "input": {"description": "Review", "prompt": "Review.", "run_in_background": True}}]}}
    ack = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "a1", "content": "Async agent launched successfully."}]}}
    _track(pr, use)
    _track(pr, ack)
    assert not pr.agents and pr.holds() and pr.busy()   # the receipt came, the task not yet
    _track(pr, {"type": "system", "subtype": "task_started", "task_id": "t1", "tool_use_id": "a1",
                "task_type": "local_agent", "is_backgrounded": True})
    assert not pr.holds() and pr.tasks == {"t1"}
    _track(pr, use)
    _track(pr, ack)
    time.sleep(0.25)
    assert not pr.holds()                                # never announced: not protected forever


def _runner_with_meta(monkeypatch, meta: dict):
    from contextlib import contextmanager

    @contextmanager
    def edit(_sid):
        yield meta
    monkeypatch.setattr(runner_mod.store, "edit", edit)
    r = runner_mod.Runner("x" * 12)
    monkeypatch.setattr(r, "_kill_child", lambda: pytest.fail("killed"))
    return r


def test_a_message_taken_back_leaves_the_busy_process_watched_not_killed(monkeypatch):
    """B2.9: the runner handed its process to a message that left the queue meanwhile (Edit): the process works on,
    watched (_BUSY), never ended while its task runs."""
    class P:
        def poll(self):
            return None
    st = runner_mod._Stdin.__new__(runner_mod._Stdin)
    st.closed = False
    pr = runner_mod._Proc(p=P(), stdin=st, lines=iter(()), err_chunks=[], t_err=None)  # type: ignore[arg-type]
    pr.tasks = {"bg_1"}
    r = _runner_with_meta(monkeypatch, {"queue": [], "state": "running"})
    r.proc, r.keep_proc = pr, True
    assert r._pop(None) is runner_mod._BUSY
    r.keep_proc = False                                  # a turn that failed early on a busy process
    r._retire()
    assert r.keep_proc and r.proc is pr


def test_the_process_of_a_resumed_turn_is_kept_for_the_next_message(client, topic, mx, monkeypatch):
    """B2.8: the thread was lost, a new one started (another attempt): the process of THAT attempt is the one kept -
    a message sent while its background task runs joins it, the task is never cut."""
    monkeypatch.setenv("FAKE_CLAUDE_BG_S", "5")
    sid = client.post("/api/sessions", json={"path": topic, "message": "plain NOTOOL"}).json()["id"]
    wait_idle(client, sid, 15)
    (mx["fake_dir"] / "forget").write_text("")
    client.post(f"/api/sessions/{sid}/messages", json={"text": "BGTASK:kept NOTOOL"})
    wait_for(lambda: sum(1 for e in _raw(mx, sid) if e["type"] == "result" and e.get("ok") is not False) >= 2, 15)
    (mx["fake_dir"] / "forget").unlink()
    client.post(f"/api/sessions/{sid}/messages", json={"text": "next one NOTOOL"})
    s = wait_idle(client, sid, 30)
    assert (mx["fake_dir"] / "bg-kept.done").exists() and s["error"] is None
    assert [x.get("continued", False) for x in calls(mx)][-1] is True                # joined the kept process


def test_a_steer_behind_a_sub_agent_says_it_waits_never_that_it_was_added(monkeypatch):
    """Several steers during one long sub-agent: one note, the true one; the queue says that the message joins."""
    from maxxing.sessions import normalize, service
    r, pr, meta, _ = _steer_runner(monkeypatch, {"text": "and also X", "steer": True})
    said: list = []
    monkeypatch.setattr(r, "note", lambda text, *a, **k: said.append(text))
    monkeypatch.setattr(runner_mod.store, "append_log", lambda *a, **k: None)
    for text in ("and also X", "and also Y"):
        meta["queue"] = [{"text": text, "steer": True}]
        r.steer_pending = True
        r._steer_step(pr)
        r._inject_step(pr)
    assert said == [runner_mod.INJECT_WAITS]
    meta.update(state="running", pid=1, turn_id="turn1")
    assert service._queue_preview(meta)[0]["joins"] is True
    assert "joins" not in service._queue_preview({**meta, "turn_id": "turn2"})[0]
    ev = normalize.normalize({"type": "mx_note", "text": said[0], "level": "info", "at": 1.0})[0]
    assert ev["code"] == "wait_agents"


def test_every_note_code_has_its_translation_key():
    from pathlib import Path

    from maxxing.sessions import notes
    web = Path(__file__).resolve().parents[2] / "web/src"
    row, en = (web / "pages/sessions/Items.tsx").read_text(), (web / "i18n/en.ts").read_text()
    for code in notes.CODES.values():
        assert f"{code}: 'sessions.note.{code}'" in row and f"'sessions.note.{code}'" in en
