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
