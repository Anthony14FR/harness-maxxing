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


def test_a_restore_brings_back_the_archived_copy_of_its_own_folder(client, topic, mx):
    cid = _job(topic, "a", enabled=False)
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
    client.post("/api/workspace/projects/acme/topics", json={"name": "blog"})
    client.post("/api/workspace/projects/acme/topics", json={"name": "other"})
    other = "projects/acme/topics/other"
    crons.restore_job(cid, other)                       # the same id lives on in another folder, with a new prompt
    crons.update_job(cid, {"prompt": "new", "enabled": True})
    crons.delete_job(cid)
    item = next(i for i in client.get("/api/trash").json()["items"] if i["kind"] == "topic")
    assert client.post(f"/api/trash/{item['id']}/restore").json()["ok"]
    back = crons.list_jobs()                            # the copy deleted with the folder, still paused, in its new place
    assert [(j["id"], j["prompt"], j["enabled"], j["topic_path"]) for j in back] == [(cid, "x", False, f"{topic}-restored")]


def test_tasks_that_could_not_come_back_stay_in_the_trash_until_a_retry(client, topic, mx):
    cid = _job(topic, "a")
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
    client.post("/api/workspace/projects/acme/topics", json={"name": "blog"})      # the name is taken: blog-restored
    good = crons.jobs_path().read_text()
    crons.jobs_path().write_text("{")                   # jobs.json cannot be read
    topic_item = next(i for i in client.get("/api/trash").json()["items"] if i["kind"] == "topic")
    r = client.post(f"/api/trash/{topic_item['id']}/restore").json()
    assert r["ok"] and r["restored_to"] == f"{topic}-restored" and r["tasks_left"] == 1
    left = [i for i in client.get("/api/trash").json()["items"] if i["kind"] == "tasks"]
    assert len(left) == 1 and left[0]["name"] and cid not in crons.jobs_path().read_text()
    assert client.post(f"/api/trash/{left[0]['id']}/restore").status_code == 409     # still unreadable: kept
    assert len([i for i in client.get("/api/trash").json()["items"] if i["kind"] == "tasks"]) == 1
    crons.jobs_path().write_text(good)                  # repaired: the retry puts it where the folder is now
    assert client.post(f"/api/trash/{left[0]['id']}/restore").json()["ok"]
    assert [(j["id"], j["topic_path"]) for j in crons.list_jobs()] == [(cid, f"{topic}-restored")]
    assert not [i for i in client.get("/api/trash").json()["items"] if i["kind"] == "tasks"]


def test_a_restore_reads_the_archive_and_writes_the_crontab_once_whatever_the_number_of_tasks(client, topic, mx, monkeypatch):
    for n in (10, 100):
        ids = sorted(_job(topic, f"t{i}", enabled=False) for i in range(n))
        assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
        reads, syncs = [], []
        real_read, real_sync = crons.deleted_jobs, crons.sync_crontab
        monkeypatch.setattr(crons, "deleted_jobs", lambda: reads.append(1) or real_read())
        monkeypatch.setattr(crons, "sync_crontab", lambda jobs: syncs.append(1) or real_sync(jobs))
        item = client.get("/api/trash").json()["items"][0]
        assert client.post(f"/api/trash/{item['id']}/restore").json()["restored_to"] == topic
        monkeypatch.setattr(crons, "deleted_jobs", real_read)
        monkeypatch.setattr(crons, "sync_crontab", real_sync)
        assert len(reads) <= 2 and len(syncs) == 1, (n, len(reads), len(syncs))
        assert sorted(j["id"] for j in crons.list_jobs()) == ids
        assert {j["topic_path"] for j in crons.list_jobs()} == {topic} and not any(j["enabled"] for j in crons.list_jobs())
        for cid in ids:
            crons.delete_job(cid)


def test_a_crontab_that_cannot_be_written_mid_restore_loses_no_task(client, topic, mx):
    ids = sorted(_job(topic, f"t{i}") for i in range(5))
    assert client.delete("/api/workspace/projects/acme/topics/blog").status_code == 200
    block = mx["tmp"] / "crontab.tmp"
    block.mkdir()                                       # the crontab cannot be written
    topic_item = next(i for i in client.get("/api/trash").json()["items"] if i["kind"] == "topic")
    r = client.post(f"/api/trash/{topic_item['id']}/restore").json()
    assert r["ok"] and r["tasks_left"] == 5 and crons.list_jobs() == []
    left = [i for i in client.get("/api/trash").json()["items"] if i["kind"] == "tasks"]
    assert len(left) == 1
    block.rmdir()                                       # written again: the retry brings all five back
    assert client.post(f"/api/trash/{left[0]['id']}/restore").json()["ok"]
    assert sorted(j["id"] for j in crons.list_jobs()) == ids
