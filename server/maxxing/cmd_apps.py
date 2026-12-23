"""`maxxing apps` - connected apps (app tokens: a game mod, a shortcut, a script on another machine).

    maxxing apps list [--json]            connected apps, when each was last used
    maxxing apps invite [--name NAME]     a one-time pairing code (15 min) to type in the app
    maxxing apps rename ID NAME
    maxxing apps revoke ID                the app's token stops working at once
"""
from __future__ import annotations

import json
import sys
import time

from . import cli


def _configure(p) -> None:
    sub = p.add_subparsers(dest="action", required=True)
    ls = sub.add_parser("list", help="connected apps")
    ls.add_argument("--json", action="store_true")
    iv = sub.add_parser("invite", help="a one-time pairing code (15 min)")
    iv.add_argument("--name", default="", help="name shown in the list once paired")
    rn = sub.add_parser("rename", help="rename a connected app")
    rn.add_argument("id")
    rn.add_argument("name")
    rv = sub.add_parser("revoke", help="disconnect an app: its token stops working at once")
    rv.add_argument("id")


def _ago(at: float | None) -> str:
    if not at:
        return "never"
    s = int(time.time() - float(at))
    for n, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if s >= n:
            return f"{s // n} {unit} ago"
    return "just now"


def _handler(a) -> int:
    from . import apptokens
    try:
        if a.action == "list":
            rows = apptokens.apps()
            if a.json:
                print(json.dumps(rows, indent=2))
            elif not rows:
                print("no connected app (maxxing apps invite)")
            for r in rows if not a.json else []:
                print(f"{r['id']:<14} {r['name'][:32]:<32} last used {_ago(r.get('last_used'))}")
            return 0
        if a.action == "invite":
            inv = apptokens.new_invite(a.name)
            print(f"{inv['code']}  (valid {inv['expires_in'] // 60} min, one app)")
            return 0
        if a.action == "rename":
            ok = apptokens.rename(a.id, a.name)
        else:
            ok = apptokens.revoke(a.id)
    except apptokens.AppsError as e:
        print(f"apps {a.action}: {e.message}", file=sys.stderr)
        return 2
    if not ok:
        print(f"{a.id}: no such app", file=sys.stderr)
        return 1
    print(f"{a.id} {'renamed' if a.action == 'rename' else 'revoked'}")
    return 0


cli.register("apps", "connected apps (app tokens): list, invite, rename, revoke", _configure, _handler)
