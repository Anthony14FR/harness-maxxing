"""Infra probe (maxxing/infra/probe.py): reading docker containers and declared SQLite files, without docker."""
import contextlib
import json
import os
import threading

import pytest

from maxxing.infra import actions, probe


@pytest.mark.parametrize("image", ["prometheuscommunity/postgres-exporter:v0.15", "postgrest/postgrest:v12",
                                   "mongo-express:1", "redis/redisinsight:latest", "rediscommander/redis-commander",
                                   "prom/mysqld-exporter", "oliver006/redis_exporter"])
def test_a_tool_named_after_a_database_is_not_a_database(image):
    assert probe.engine_of(image) is None


@pytest.mark.parametrize("image,engine", [("postgres:16", "postgres"), ("bitnami/postgresql:16", "postgres"),
                                          ("timescale/timescaledb-ha:pg16", "postgres"), ("mongo:7", "mongodb"),
                                          ("redis/redis-stack-server", "redis"), ("mariadb:11", "mariadb"),
                                          ("clickhouse/clickhouse-server", "clickhouse")])
def test_database_images_keep_their_engine(image, engine):
    assert probe.engine_of(image) == engine


def test_published_port_ranges_of_a_container_are_kept(monkeypatch):
    line = json.dumps({"ID": "a" * 64, "Names": "rng", "Image": "postgres:16", "State": "exited", "Status": "Exited",
                       "Ports": "0.0.0.0:5432-5433->5432-5433/tcp, [::]:5432-5433->5432-5433/tcp, 127.0.0.1:8080->80/tcp",
                       "Labels": ""})
    monkeypatch.setattr(probe.shutil, "which", lambda x: "/usr/bin/docker")
    monkeypatch.setattr(probe, "run", lambda args, timeout=8, env=None: (0, line) if args[:2] == ["docker", "ps"] else (1, ""))
    ports = probe.containers()[0]["ports"]
    assert [(p["host_ip"], p["host"], p["container"], p["proto"]) for p in ports] == [
        ("0.0.0.0", 5432, 5432, "tcp"), ("0.0.0.0", 5433, 5433, "tcp"), ("::", 5432, 5432, "tcp"),
        ("::", 5433, 5433, "tcp"), ("127.0.0.1", 8080, 80, "tcp")]


def test_a_huge_port_range_is_capped():
    assert len(probe._docker_ports("0.0.0.0:10000-60000->10000-60000/udp")) == 256


def _in_thread(fn, fifo):
    """fn() in a thread: (finished within 5 s, its result or exception); unblocks a reader stuck on the FIFO."""
    res = {}

    def go():
        try:
            res["r"] = fn()
        except Exception as e:  # noqa: BLE001
            res["r"] = e
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(5)
    done = not t.is_alive()
    if not done:
        with contextlib.suppress(OSError):
            os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        t.join(5)
    return done, res.get("r")


def test_a_declared_sqlite_file_that_became_a_fifo_does_not_block_the_probe(tmp_path):
    fifo = tmp_path / "app.db"
    os.mkfifo(fifo)
    done, r = _in_thread(lambda: probe.sqlite_files({"sqlite_files": [str(fifo)], "sqlite_budget_s": 1}), fifo)
    assert done
    assert r == [{"engine": "sqlite", "where": "file", "path": str(fifo), "size": None, "missing": True}]


def test_declaring_a_fifo_as_sqlite_is_refused_without_blocking(tmp_path):
    fifo = tmp_path / "app.db"
    os.mkfifo(fifo)
    done, r = _in_thread(lambda: actions.declare_sqlite(str(fifo)), fifo)
    assert done
    assert isinstance(r, actions.ActionError) and r.code == "invalid_file"
