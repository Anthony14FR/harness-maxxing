"""Infra probe (maxxing/infra/probe.py): reading docker containers and declared SQLite files, without docker."""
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
