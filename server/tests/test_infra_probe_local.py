"""Infra probe (maxxing/infra/probe.py): reading docker containers and declared SQLite files, without docker."""
import json

import pytest

from maxxing.infra import probe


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
