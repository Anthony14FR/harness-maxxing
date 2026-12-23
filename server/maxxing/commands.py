"""Loads the CLI sub-commands contributed by each domain (each module calls cli.register).

A command being run imports only the module that registers it (WHERE); the full list (global help, an unknown or
new command) imports them all. A command missing from WHERE still works: it just loads everything."""
import importlib
import logging

MODULES = ("cmd_core", "cmd_cron", "cmd_backup", "cmd_telegram", "cmd_messaging", "cmd_sessions", "cmd_observe",
           "cmd_voice", "cmd_custom", "cmd_import", "cmd_video", "cmd_memory", "cmd_search", "cmd_memory_review",
           "cmd_feed", "cmd_packs", "cmd_keys", "cmd_infra", "cmd_twofactor", "cmd_mcp", "cmd_deps", "cmd_agents",
           "cmd_proxy", "cmd_mail", "cmd_mailserver", "cmd_team", "cmd_browser", "cmd_devices", "cmd_engines",
           "cmd_local_models", "cmd_hub", "cmd_heavy", "cmd_jarvis", "cmd_topics", "cmd_webhooks", "cmd_themes",
           "cmd_community", "cmd_apps")

WHERE = {   # command -> the module that registers it (checked against the modules by a test)
    "init": "cmd_core", "doctor": "cmd_core", "update": "cmd_core", "status": "cmd_core", "harden": "cmd_core",
    "uninstall": "cmd_core", "cron": "cmd_cron", "backup": "cmd_backup", "telegram": "cmd_telegram",
    "messaging": "cmd_messaging", "sessions": "cmd_sessions", "usage": "cmd_observe", "logs": "cmd_observe",
    "metrics": "cmd_observe", "voice": "cmd_voice", "custom": "cmd_custom", "import": "cmd_import",
    "video": "cmd_video", "pdf": "cmd_video", "memory": "cmd_memory", "search": "cmd_search",
    "memory-review": "cmd_memory_review", "feed": "cmd_feed", "packs": "cmd_packs", "keys": "cmd_keys",
    "infra": "cmd_infra", "2fa": "cmd_twofactor", "mcp": "cmd_mcp", "deps": "cmd_deps", "agents": "cmd_agents",
    "proxy": "cmd_proxy", "mail": "cmd_mail", "mailserver": "cmd_mailserver", "team": "cmd_team",
    "browser": "cmd_browser", "devices": "cmd_devices", "engines": "cmd_engines", "local-models": "cmd_local_models",
    "hub": "cmd_hub", "managed": "cmd_hub", "heavy": "cmd_heavy", "jarvis": "cmd_jarvis", "topics": "cmd_topics",
    "webhooks": "cmd_webhooks", "themes": "cmd_themes", "community": "cmd_community", "apps": "cmd_apps",
}

_loaded: set[str] = set()


def _load(m: str) -> None:
    if m in _loaded:
        return
    _loaded.add(m)
    try:
        importlib.import_module(f"maxxing.{m}")
    except ModuleNotFoundError as e:
        if e.name != f"maxxing.{m}":
            logging.getLogger("maxxing").exception("CLI module %s failed", m)


def load_all() -> None:
    for m in MODULES:
        _load(m)


def load(name: str | None) -> None:
    """The module of command `name` when it is known, else every module."""
    m = WHERE.get(name or "")
    if m is None:
        load_all()
    else:
        _load(m)
