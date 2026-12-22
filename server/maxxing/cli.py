"""`maxxing` command line. Sub-commands are added by each domain (see docs/dev/PLAN.md).

  maxxing serve                 run the web server (systemd service)
  maxxing setup-link            print the one-time setup link, valid 1 h (first run / password lost)
  maxxing password              set a new UI password interactively
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from . import __version__, config


def cmd_serve(a) -> int:
    import uvicorn

    from . import security
    from .app import create_app
    cfg = config.load_config()
    from . import logs
    logs.setup()
    if not security.password_is_set():           # the link itself never goes to the journal (readable by admins)
        print("First run - run `maxxing setup-link` on the server for the one-time setup link", flush=True)
    port = a.port or cfg["port"]
    os.environ["MAXXING_LISTEN_PORT"] = str(port)   # local clients of this server (a turn's MCP servers) follow --port
    from . import proxylisten
    opts = dict(host=a.host or cfg["bind"], port=port, proxy_headers=True, forwarded_allow_ips="127.0.0.1",
                log_level="warning", timeout_graceful_shutdown=3)   # live (SSE) connections never end by themselves
    extra = proxylisten.configured(cfg)
    if extra and extra[1] == port:
        print(f"proxy address {extra[0]}:{extra[1]} not opened: same port as the server", flush=True)
        proxylisten.note_opened(*extra, error="same port as the server")
    if not extra or extra[1] == port:
        uvicorn.run(create_app(), **opts)
        return 0
    uc = uvicorn.Config(proxylisten.wrap(create_app(), cfg), http=proxylisten.guarded_protocol(extra[1]),
                        **opts)                       # + an address for a proxy in a container
    sockets = [uc.bind_socket()]
    try:
        sockets.append(proxylisten.open_socket(*extra))
        proxylisten.note_opened(*extra)
    except OSError as e:
        print(f"proxy address {extra[0]}:{extra[1]} not opened: {e}", flush=True)
        proxylisten.note_opened(*extra, error=str(e) or type(e).__name__)
    server = uvicorn.Server(uc)
    server.run(sockets=sockets)
    return 0 if server.started else 3                # as uvicorn.run: a failed startup is not a clean exit


def _base(cfg: dict) -> str:
    url = cfg.get("public_url")                       # a hand-edited config.json may hold true or a number
    return ((url if isinstance(url, str) else "") or f"http://{cfg['bind']}:{cfg['port']}").rstrip("/")


def cmd_setup_link(a) -> int:
    from . import security
    cfg = config.load_config()
    if security.password_is_set() and not a.reset:
        print("A password is already set. Use `maxxing password` (or --reset to start the setup again).")
        return 1
    if a.reset:
        config.set_secret("password_hash", None)
        security.clear_setup_token()
    print(f"{_base(cfg)}/setup?token={security.ensure_setup_token()}")
    if sys.stdout.isatty():
        print(f"(valid {security.SETUP_TOKEN_TTL // 60} min - run this command again for a fresh link)", file=sys.stderr)
    return 0


def cmd_password(a) -> int:
    pw = getpass.getpass("New UI password: ")
    from . import security
    if len(pw) < security.MIN_PASSWORD or pw != getpass.getpass("Repeat: "):
        print(f"Passwords differ or are shorter than {security.MIN_PASSWORD} characters.", file=sys.stderr)
        return 1
    security.set_password(pw)
    print("Password changed - every browser has to sign in again.")
    return 0


COMMANDS = {}   # name -> (help, configure(parser), handler) - domains register here


def local_time(ts: object, fmt: str, default: str = "?") -> str:
    """`ts` (Unix seconds, a number or numeric text; 0 is a real instant) written with `fmt` in the workspace time
    zone (Settings -> General), as the interface shows it, not in the server's clock (often UTC). `default` for
    None, text that is not a number, NaN / infinity and a date out of range (a damaged line, year 9999 in Tokyo)."""
    import math

    from . import workspace_time
    if ts is None or isinstance(ts, bool):
        return default
    try:
        v = float(ts)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default
    return workspace_time.fmt(v, fmt, default) if math.isfinite(v) else default


def register(name: str, help: str, configure, handler) -> None:
    COMMANDS[name] = (help, configure, handler)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--version"]:                       # nothing to load nor check (argparse prints the same and exits)
        try:
            print(__version__)
            sys.stdout.flush()
        except BrokenPipeError:
            if not _stdout_gone():
                raise
            return 141
        raise SystemExit(0)
    p = argparse.ArgumentParser(prog="maxxing", description="Harness Maxxing " + __version__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the web server")
    s.add_argument("--host"); s.add_argument("--port", type=int); s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("setup-link", help="print a one-time setup link")
    s.add_argument("--reset", action="store_true", help="forget the password and start the setup again")
    s.set_defaults(fn=cmd_setup_link)
    sub.add_parser("password", help="set a new UI password").set_defaults(fn=cmd_password)
    chosen = next((x for x in args if not x.startswith("-")), None)
    _load_plugins(chosen, args)
    from . import agent_guard                       # a sandboxed agent turn: only a few sub-commands
    refused = agent_guard.check_cli(args)
    if refused:
        print(refused, file=sys.stderr)
        return 2
    os.environ.pop(agent_guard.RELAY_ENV, None)     # said once: what this command starts is not run by the relay
    for name, (hlp, configure, handler) in COMMANDS.items():
        s = sub.add_parser(name, help=hlp)
        if name == chosen:                          # only the command being run builds its options
            configure(s)
        s.set_defaults(fn=handler)
    try:
        try:
            a = p.parse_args(argv)
        except SystemExit:
            sys.stdout.flush()                      # --help: its text fails here, not in the flush at exit
            raise
        rc = a.fn(a) or 0
        sys.stdout.flush()                          # a buffered print fails here, not in the flush at exit
        return rc
    except BrokenPipeError:
        if not _stdout_gone():
            raise                                   # a pipe of the command itself (a socket, a child): a real error
        return 141                                  # `| head`: the reader is gone; no traceback, like cat


def _stdout_gone() -> bool:
    """After a BrokenPipeError: True when it is stdout's reader that left (the write end of a pipe without reader
    polls POLLERR); stdout then points at /dev/null so the flush at exit stays quiet."""
    import select
    try:
        fd = sys.stdout.fileno()
        po = select.poll()
        po.register(fd, 0)
        if not any(ev & select.POLLERR for _, ev in po.poll(0)):
            return False
        os.dup2(os.open(os.devnull, os.O_WRONLY), fd)
    except (OSError, ValueError):                   # closed or replaced stdout (no fd): not a reader that left
        return False
    return True


BUILTIN = ("setup-link", "password")   # defined here: nothing else to load (`serve` still loads every domain)


def _load_plugins(chosen: str | None = None, args: list[str] | None = None) -> None:
    """Domain modules that add sub-commands (import errors must not break the CLI). Only the module of the command
    being run, unless the whole list shows: help asked before the command, no command, an unknown one."""
    try:
        from . import commands
    except ModuleNotFoundError:
        return
    args = args or []
    before = args[:args.index(chosen)] if chosen in args else args
    if chosen is None or chosen == "serve" or any(x != "--version" for x in before):   # -h, --he...: root help
        commands.load_all()
    elif chosen not in BUILTIN:
        commands.load(chosen)
        if chosen not in COMMANDS:                  # a command its module did not register: the full list decides
            commands.load_all()


if __name__ == "__main__":
    sys.exit(main())
