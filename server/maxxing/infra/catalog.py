"""The app catalogue of Infra -> Apps -> New app: open source apps that install in one click as Docker apps
(infra/docker.app_add, same rules as a compose file written by hand).

Each entry builds its compose file for a host port picked free on this server; its data lives in the app folder
(./data/<x>), its passwords are generated and kept in the vault (`secrets`, as APP_<NAME>_<KEY>), the plain settings
go to .env (`env`, editable later in the app's page). Images are pinned to a major version (or the one line the
project publishes): "Update" pulls the latest build of that line. `needs_host`: the app only works on its own
address (HTTPS, cookies, its own URL in the settings), never as a page reachable from the server only.

Every image and tag here was checked on its registry; `user`: the uid that must own the data folders (an image
that runs as a user, not root).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import yaml


def _n8n(c: dict) -> dict:
    return {"services": {"app": {
        "image": "n8nio/n8n:2", "ports": [f"127.0.0.1:{c['port']}:5678"], "mem_limit": "1g",
        "env_file": [".env"], "volumes": ["./data/n8n:/home/node/.n8n"]}}}


def _kuma(c: dict) -> dict:
    return {"services": {"app": {
        "image": "louislam/uptime-kuma:2", "ports": [f"127.0.0.1:{c['port']}:3001"],
        "volumes": ["./data/kuma:/app/data"]}}}


def _vaultwarden(c: dict) -> dict:
    return {"services": {"app": {
        "image": "vaultwarden/server:1.38.0", "ports": [f"127.0.0.1:{c['port']}:80"], "env_file": [".env"],
        "volumes": ["./data/vaultwarden:/data"]}}}


def _umami(c: dict) -> dict:
    return {"services": {
        "app": {"image": "ghcr.io/umami-software/umami:3", "ports": [f"127.0.0.1:{c['port']}:3000"],
                "environment": {"DATABASE_URL": "postgresql://umami:${DB_PASSWORD}@db:5432/umami",
                                "APP_SECRET": "${APP_SECRET}"},
                "depends_on": ["db"]},
        "db": {"image": "postgres:17-alpine", "volumes": ["./data/db:/var/lib/postgresql/data"],
               "environment": {"POSTGRES_DB": "umami", "POSTGRES_USER": "umami", "POSTGRES_PASSWORD": "${DB_PASSWORD}"}}}}


def _gitea(c: dict) -> dict:
    return {"services": {"app": {
        "image": "gitea/gitea:1", "ports": [f"127.0.0.1:{c['port']}:3000"], "env_file": [".env"],
        "volumes": ["./data/gitea:/data", "/etc/timezone:/etc/timezone:ro", "/etc/localtime:/etc/localtime:ro"]}}}


def _wordpress(c: dict) -> dict:
    return {"services": {
        "app": {"image": "wordpress:6-apache", "ports": [f"127.0.0.1:{c['port']}:80"], "depends_on": ["db"],
                "environment": {"WORDPRESS_DB_HOST": "db", "WORDPRESS_DB_USER": "wordpress",
                                "WORDPRESS_DB_PASSWORD": "${DB_PASSWORD}", "WORDPRESS_DB_NAME": "wordpress"},
                "volumes": ["./data/wordpress:/var/www/html"]},
        "db": {"image": "mariadb:11", "volumes": ["./data/db:/var/lib/mysql"],
               "environment": {"MARIADB_DATABASE": "wordpress", "MARIADB_USER": "wordpress",
                               "MARIADB_PASSWORD": "${DB_PASSWORD}", "MARIADB_ROOT_PASSWORD": "${DB_ROOT_PASSWORD}"}}}}


def _ghost(c: dict) -> dict:
    return {"services": {
        "app": {"image": "ghost:6-alpine", "ports": [f"127.0.0.1:{c['port']}:2368"], "depends_on": ["db"],
                "env_file": [".env"],
                "environment": {"database__client": "mysql", "database__connection__host": "db",
                                "database__connection__user": "ghost", "database__connection__password": "${DB_PASSWORD}",
                                "database__connection__database": "ghost"},
                "volumes": ["./data/ghost:/var/lib/ghost/content"]},
        "db": {"image": "mysql:8.4", "volumes": ["./data/db:/var/lib/mysql"],
               "environment": {"MYSQL_DATABASE": "ghost", "MYSQL_USER": "ghost", "MYSQL_PASSWORD": "${DB_PASSWORD}",
                               "MYSQL_ROOT_PASSWORD": "${DB_ROOT_PASSWORD}"}}}}


def _nextcloud(c: dict) -> dict:
    return {"services": {"app": {
        "image": "nextcloud:33-apache", "ports": [f"127.0.0.1:{c['port']}:80"], "mem_limit": "1g", "env_file": [".env"],
        "environment": {"SQLITE_DATABASE": "nextcloud", "NEXTCLOUD_ADMIN_USER": "admin",
                        "NEXTCLOUD_ADMIN_PASSWORD": "${ADMIN_PASSWORD}"},
        "volumes": ["./data/nextcloud:/var/www/html"]}}}


def _memos(c: dict) -> dict:
    return {"services": {"app": {
        "image": "neosmemo/memos:26.11", "ports": [f"127.0.0.1:{c['port']}:5230"],
        "volumes": ["./data/memos:/var/opt/memos"]}}}


def _metabase(c: dict) -> dict:
    return {"services": {"app": {
        "image": "metabase/metabase:v0.66.x", "ports": [f"127.0.0.1:{c['port']}:3000"], "mem_limit": "1536m",
        "environment": {"MB_DB_FILE": "/metabase-data/metabase.db"}, "volumes": ["./data/metabase:/metabase-data"]}}}


def _env_n8n(c: dict) -> dict:
    host = c.get("host")
    env = {"GENERIC_TIMEZONE": c.get("timezone") or "UTC", "N8N_DIAGNOSTICS_ENABLED": "false"}
    if host:
        env.update({"N8N_HOST": host, "N8N_PROTOCOL": "https", "WEBHOOK_URL": f"https://{host}/"})
    else:
        env["N8N_SECURE_COOKIE"] = "false"             # reachable from the server only: no HTTPS in front
    return env


# id -> entry. `build(ctx)` -> compose dict; `env(ctx)` -> plain .env values; ctx = {port, host, timezone}.
APPS: dict[str, dict[str, Any]] = {
    "n8n": {"name": "n8n", "category": "automation", "summary": "Workflow automation: connect apps and APIs without code.",
            "web": "https://n8n.io", "build": _n8n, "env": _env_n8n, "secrets": [], "user": {"data/n8n": 1000},
            "mem": "1 GB"},
    "uptime-kuma": {"name": "Uptime Kuma", "category": "monitoring", "summary": "Watch sites and services, get alerted when one is down.",
                    "web": "https://uptime.kuma.pet", "build": _kuma, "mem": "512 MB"},
    "vaultwarden": {"name": "Vaultwarden", "category": "security", "summary": "Password manager compatible with the Bitwarden apps.",
                    "web": "https://github.com/dani-garcia/vaultwarden", "build": _vaultwarden, "needs_host": True,
                    "env": lambda c: {"DOMAIN": f"https://{c['host']}", "SIGNUPS_ALLOWED": "true"}, "mem": "512 MB"},
    "umami": {"name": "Umami", "category": "analytics", "summary": "Simple, private website analytics (no cookies).",
              "web": "https://umami.is", "build": _umami, "secrets": ["DB_PASSWORD", "APP_SECRET"], "mem": "2 x 512 MB"},
    "gitea": {"name": "Gitea", "category": "dev", "summary": "Your own Git hosting: repositories, issues, pull requests.",
              "web": "https://about.gitea.com", "build": _gitea, "needs_host": True,
              "env": lambda c: {"USER_UID": "1000", "USER_GID": "1000", "GITEA__server__ROOT_URL": f"https://{c['host']}/",
                                "GITEA__server__DISABLE_SSH": "true"}, "mem": "512 MB"},
    "wordpress": {"name": "WordPress", "category": "website", "summary": "The classic website and blog builder.",
                  "web": "https://wordpress.org", "build": _wordpress, "needs_host": True,
                  "secrets": ["DB_PASSWORD", "DB_ROOT_PASSWORD"], "mem": "2 x 512 MB"},
    "ghost": {"name": "Ghost", "category": "website", "summary": "Publishing platform for blogs and newsletters.",
              "web": "https://ghost.org", "build": _ghost, "needs_host": True, "secrets": ["DB_PASSWORD", "DB_ROOT_PASSWORD"],
              "env": lambda c: {"url": f"https://{c['host']}"}, "mem": "2 x 512 MB"},
    "nextcloud": {"name": "Nextcloud", "category": "files", "summary": "Files, calendar and contacts in your own cloud.",
                  "web": "https://nextcloud.com", "build": _nextcloud, "needs_host": True, "secrets": ["ADMIN_PASSWORD"],
                  "env": lambda c: {"NEXTCLOUD_TRUSTED_DOMAINS": c["host"], "OVERWRITEPROTOCOL": "https"}, "mem": "1 GB",
                  "login": "admin / ADMIN_PASSWORD"},
    "memos": {"name": "Memos", "category": "notes", "summary": "Lightweight notes and memos, like a private timeline.",
              "web": "https://usememos.com", "build": _memos, "mem": "512 MB"},
    "metabase": {"name": "Metabase", "category": "analytics", "summary": "Dashboards and questions on your databases.",
                 "web": "https://www.metabase.com", "build": _metabase, "mem": "1.5 GB"},
}


def entry(app_id: str) -> dict:
    from .actions import ActionError
    e = APPS.get(app_id)
    if not e:
        raise ActionError(f"no app {app_id!r} in the catalogue (see maxxing infra app catalog)", "unknown_app")
    return e


def listing() -> list[dict]:
    """The catalogue as shown in the page and by the CLI (no functions)."""
    return [{"id": k, "name": e["name"], "category": e["category"], "summary": e["summary"], "web": e["web"],
             "needs_host": bool(e.get("needs_host")), "mem": e.get("mem"), "login": e.get("login")}
            for k, e in APPS.items()]


def render(app_id: str, port: int, host: str | None, timezone: str | None = None) -> tuple[str, dict, list[str], dict]:
    """(compose text, plain env, secret names, data folders to own {relative path: uid}) for this server."""
    from .actions import ActionError
    e = entry(app_id)
    if e.get("needs_host") and not host:
        raise ActionError(f"{e['name']} needs its own address (a domain or sub-domain pointing to this server)", "needs_host")
    ctx = {"port": port, "host": host, "timezone": timezone}
    build: Callable[[dict], dict] = e["build"]
    env_fn = e.get("env")
    compose = "# " + e["name"] + " - from the app catalogue of Infra\n" + yaml.safe_dump(build(ctx), sort_keys=False)
    return compose, (env_fn(ctx) if env_fn else {}), list(e.get("secrets") or []), dict(e.get("user") or {})
