"""Scheduled tasks and the Trash: what goes with a deleted agent / topic / project, and what comes back."""
from __future__ import annotations

from maxxing import crons, workspace


def _job(path: str, name: str = "t", **kw) -> str:
    return crons.create_job({"name": name, "kind": "claude", "prompt": "x", "topic_path": path,
                             "schedule": "0 8 * * *", **kw})["id"]


def test_project_delete_takes_the_jobs_of_an_agent_whose_files_are_gone(client, topic, mx):
    ap = f"{topic}/agents/watch"
    (mx["ws"] / ap).mkdir(parents=True)                 # a folder with no agent.json: nothing lists it as an agent
    cid = _job(ap, "watch")
    assert client.delete("/api/workspace/projects/acme").status_code == 200
    assert crons.list_jobs() == []
    assert cid in {x["job"]["id"] for x in crons.deleted_jobs()}


def test_a_task_of_the_topic_that_replaced_it_is_not_deleted_with_the_old_one(client, topic, mx, monkeypatch):
    from maxxing import agents
    a = _job(topic, "a")
    real, made = agents.drop_jobs, []

    def late(ids, prefix, item):                            # the topic is made again, with a task, while the delete runs
        workspace.create_topic("acme", "blog")
        made.append(_job(topic, "b"))
        real(ids, prefix, item)

    monkeypatch.setattr(agents, "drop_jobs", late)
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
    assert [j["id"] for j in crons.list_jobs()] == made
    item = client.get("/api/trash").json()["items"][0]
    assert client.post(f"/api/trash/{item['id']}/restore").json()["restored_to"] == f"{topic}-restored"
    assert {j["id"]: j["topic_path"] for j in crons.list_jobs()} == {made[0]: topic, a: f"{topic}-restored"}


def test_a_topic_stays_when_its_tasks_cannot_be_removed(client, topic, mx):
    ids = [_job(topic, "a"), _job(topic, "b")]
    block = mx["tmp"] / "crontab.tmp"
    block.mkdir()                                       # the crontab cannot be written
    r = client.delete("/api/workspace/projects/acme/topics/blog")
    assert r.status_code == 500 and "scheduled tasks could not be removed" in r.text
    assert (mx["ws"] / topic).is_dir() and client.get("/api/trash").json()["items"] == []
    assert sorted(j["id"] for j in crons.list_jobs(topic)) == sorted(ids)
    block.rmdir()                                       # written again: the same delete goes through
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
    assert crons.list_jobs(topic) == []


def test_a_topic_stays_with_its_tasks_when_their_ids_cannot_be_saved(client, topic, mx, monkeypatch):
    from maxxing import config
    ids = [_job(topic, "a"), _job(topic, "b")]
    real, full = config.write_json, [True]

    def write_json(path, *a, **kw):
        if full[0] and path.name == "crons.json" and path.parent.name.endswith(".agents"):
            raise OSError(28, "No space left on device")
        return real(path, *a, **kw)

    monkeypatch.setattr(config, "write_json", write_json)
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 500
    assert (mx["ws"] / topic).is_dir() and client.get("/api/trash").json()["items"] == []
    assert sorted(j["id"] for j in crons.list_jobs(topic)) == sorted(ids)
    full[0] = False                                     # space again: delete, then restore with both tasks
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
    item = client.get("/api/trash").json()["items"][0]
    assert client.post(f"/api/trash/{item['id']}/restore").json()["ok"]
    assert sorted(j["id"] for j in crons.list_jobs(topic)) == sorted(ids)
