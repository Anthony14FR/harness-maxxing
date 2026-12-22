"""Settings -> Providers, sign-in and accounts of an engine: guards on the web sources (no component test runner)."""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "src"
ENGINES = WEB / "features" / "engines"


def test_a_second_device_sign_in_shows_its_code_instead_of_the_done_of_the_first():
    # the login state of the first sign-in ("done") stays cached; the panel of the next one read it before the
    # answer of its own start and closed at once, the CLI waiting for a code nobody saw
    src = (ENGINES / "EnginesSettings.tsx").read_text(encoding="utf-8")
    begin = re.search(r"const begin = \(\) => start\.mutate\((.*)\)\n", src)
    assert begin, "begin() of DeviceSignIn not found"
    body = begin.group(1)
    assert "qc.setQueryData(['engines', 'login', e.id], d)" in body
    assert body.index("setQueryData") < body.index("setAsked(true)")


def test_an_account_limited_for_days_shows_the_day_it_comes_back():
    # a weekly limit (seven_day) ends days later: "back at 19:01" alone reads as today
    src = (ENGINES / "AccountsBlock.tsx").read_text(encoding="utf-8")
    line = src[src.index("'providers.accounts.limited'"):]
    line = line[:line.index("</span>")]
    assert "wt.dayKey(a.limited_until) === wt.today" in line
    assert "day: 'numeric'" in line and "month: 'short'" in line
