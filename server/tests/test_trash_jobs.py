"""Scheduled tasks and the Trash: what goes with a deleted agent / topic / project, and what comes back."""
from __future__ import annotations

import shutil

from maxxing import crons, workspace

from conftest import wait_idle  # noqa: F401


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

    def late(ids, prefix):                              # the topic is made again, with a task, while the delete runs
        workspace.create_topic("acme", "blog")
        made.append(_job(topic, "b"))
        real(ids, prefix)

    monkeypatch.setattr(agents, "drop_jobs", late)
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
    assert [j["id"] for j in crons.list_jobs()] == made
    item = client.get("/api/trash").json()["items"][0]
    assert client.post(f"/api/trash/{item['id']}/restore").json()["restored_to"] == f"{topic}-restored"
    assert {j["id"]: j["topic_path"] for j in crons.list_jobs()} == {made[0]: topic, a: f"{topic}-restored"}
