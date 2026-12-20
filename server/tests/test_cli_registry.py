"""The CLI imports only the module of the command being run: its table must match what the modules register."""
import json
import subprocess
import sys

from maxxing import cli, commands


def test_where_matches_the_registrations():
    code = ("import importlib, json\n"
            "from maxxing import cli, commands\n"
            "seen = {}\n"
            "for m in commands.MODULES:\n"
            "    known = set(cli.COMMANDS)\n"
            "    importlib.import_module('maxxing.' + m)\n"
            "    seen.update({n: m for n in cli.COMMANDS if n not in known})\n"
            "print(json.dumps(seen))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert json.loads(r.stdout.strip().splitlines()[-1]) == commands.WHERE


def _run(*args):
    code = ("import sys; from maxxing import cli\n"
            "try: rc = cli.main(sys.argv[1:])\n"
            "except SystemExit as e: rc = e.code\n"
            "print(sorted(m[8:] for m in sys.modules if m.startswith('maxxing.cmd_')), file=sys.stderr)\n"
            "sys.exit(rc)")
    return subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True, timeout=60)


def test_a_command_loads_only_its_module():
    r = _run("cron", "--help")
    assert r.returncode == 0 and "maxxing cron" in r.stdout
    assert r.stderr.strip().splitlines()[-1] == "['cmd_cron']"


def test_the_full_list_still_shows():
    for args in (("--help",), ("-h", "cron"), ("nosuchcommand",)):
        r = _run(*args)
        out = r.stdout + r.stderr
        assert "memory-review" in out and "local-models" in out, args


def test_version_fast_path():
    r = _run("--version")
    assert r.returncode == 0 and r.stdout.strip() == cli.__version__
    assert r.stderr.strip().splitlines()[-1] == "[]"
