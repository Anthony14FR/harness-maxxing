#!/usr/bin/env python3
"""UI check: a real browser clicks through the built interface (web/dist) served by the mock backend.

    scripts/ui-check.sh                      every journey, computer + phone, English + French (~3 min)
    scripts/ui-check.sh --only pages,login   some journeys (names: --list)
    scripts/ui-check.sh --shots DIR          a screenshot of every failure in DIR

Nothing real is touched: the script starts web/mock/server.mjs on a free port (fake data, no Claude, no state on
disk) and stops it at the end. Exit code 0 = every journey passed, 1 = at least one failed (each failure is printed
with the page, the size and what was expected), 2 = the check could not run (no browser, no build).

What every page must satisfy (`healthy`): no JavaScript error, no API answer 5xx, not the "page not found" screen,
something drawn in <main>, and on a phone nothing wider than the screen.
Journeys use roles, addresses and the mock's own data rather than interface wording where they can; the ones that
need a label run in English.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
DESKTOP = {"width": 1280, "height": 900}
PHONE = {"width": 400, "height": 800}
SMALL_PHONE = {"width": 360, "height": 740}
PAGES = ["/", "/sessions", "/jarvis", "/agents", "/tasks", "/team", "/mail", "/infra", "/git", "/files", "/feed",
         "/docs", "/x/radar", "/settings"]
SESSION = "Draft: 5 ways to speed up checkout"          # a session of the mock (scenario "ready")
NOT_FOUND: list[str] = []                                # filled by main()
PASSWORD = "password123"                                 # the mock's password (scenario "login")


LOCALES = {"en": "en-US", "fr": "fr-FR", "es": "es-ES", "de": "de-DE", "it": "it-IT", "pt": "pt-BR", "zh": "zh-CN", "ja": "ja-JP"}
TRANSLATED = [f.stem for f in sorted((WEB / "src/i18n").glob("??.ts")) if f.stem not in ("en", "fr")]


def text_of(lang: str, key: str) -> str | None:
    """One text of a dictionary (src/i18n/<lang>.ts)."""
    m = re.search(r"""['"]%s['"]: (['"])(.+?)\1,""" % re.escape(key), (WEB / f"src/i18n/{lang}.ts").read_text())
    return m.group(2) if m else None


def settings_sections() -> list[str]:
    """The ids of pages/settings/sections.ts that are pages (the groups of the same file are not)."""
    src = (WEB / "src/pages/settings/sections.ts").read_text()
    return re.findall(r"\{ id: '([a-z-]+)', group:", src)


def not_found_titles() -> list[str]:
    """The title of the not-found screen in every language of the interface (src/i18n/*.ts, key error.notFound)."""
    out = []
    for f in (WEB / "src/i18n").glob("??.ts"):
        m = re.search(r"""['"]error\.notFound['"]: (['"])(.+?)\1,""", f.read_text())
        if m:
            out.append(m.group(2))
    return out


def chrome() -> str | None:
    """The Chromium to drive: MAXXING_E2E_CHROME, the one Harness installed, else Playwright's own cache."""
    if os.environ.get("MAXXING_E2E_CHROME"):
        return os.environ["MAXXING_E2E_CHROME"]
    state = Path(os.environ.get("MAXXING_STATE") or "/var/lib/claude-maxxing")
    cache = Path.home() / ".cache/ms-playwright"
    for pat in (state.glob("tools/browsers/chromium-*/chrome-linux*/chrome"),
                cache.glob("chromium-*/chrome-linux*/chrome"),
                cache.glob("chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell")):
        found = sorted(pat)
        if found:
            return str(found[-1])
    return None                                           # Playwright's default (raises when it has none)


class Mock:
    """web/mock/server.mjs on a free port, every optional page on."""

    def __init__(self) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"
        env = {**os.environ, "MOCK_PORT": str(self.port), "MOCK_FEATURES": "all", "MOCK_METERS": "off"}
        if os.environ.get("MAXXING_E2E_DIST"):
            env["MOCK_DIST"] = os.environ["MAXXING_E2E_DIST"]
        self.proc = subprocess.Popen(["node", str(WEB / "mock/server.mjs")], env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                urllib.request.urlopen(self.base + "/api/auth/state", timeout=1).read()
                return
            except OSError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("the mock server did not start (node web/mock/server.mjs)")

    def call(self, method: str, path: str, body: dict | None = None):
        data = None if method == "GET" else json.dumps(body or {}).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "X-Maxxing": "1"})
        raw = urllib.request.urlopen(req, timeout=5).read()
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def scenario(self, name: str, lang: str = "en") -> None:
        """Back to a fresh state of `name` (setup | login | onboarding | ready), the start guide closed."""
        self.call("POST", "/__mock/scenario", {"name": name})
        if name == "ready":
            self.call("PUT", "/api/settings", {"language": lang})
            self.call("POST", "/api/guide/reset")

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


class Failure(Exception):
    pass


class Run:
    def __init__(self, browser, mock: Mock, shots: Path | None) -> None:
        self.browser, self.mock, self.shots = browser, mock, shots
        self.least = 20
        self.errors: list[str] = []                       # JavaScript errors and API 5xx of the page in use

    def page(self, size: dict = DESKTOP, lang: str = "en"):
        self.least = 8 if lang in ("zh", "ja") else 20      # characters a drawn page has at least: fewer in Chinese or Japanese
        phone = size is PHONE or size is SMALL_PHONE
        ctx = self.browser.new_context(viewport=size, is_mobile=phone, has_touch=phone,
                                       locale=LOCALES.get(lang, "en-US"))
        pg = ctx.new_page()
        pg.set_default_timeout(15000)
        self.errors = []
        pg.on("pageerror", lambda e: self.errors.append(f"JavaScript error: {str(e)[:200]}"))
        pg.on("response", lambda r: r.status >= 500 and "/api/" in r.url
              and self.errors.append(f"{r.status} on {r.url.split('/api/', 1)[1][:80]}"))
        return pg

    def go(self, pg, path: str) -> None:
        pg.goto(self.mock.base + path, wait_until="load")
        self.settle(pg)

    def settle(self, pg) -> None:
        """The page is drawn: <main> exists and its loading skeletons are gone (or 4 s passed)."""
        try:
            pg.wait_for_selector("main", state="attached")
        except Exception:  # noqa: BLE001
            said = " ".join(pg.locator("body").inner_text().split())[:160]
            raise Failure(f"the page did not draw (the screen says: {said!r})") from None
        try:
            pg.wait_for_function("() => { const m = document.querySelector('main');"
                                 " return m && m.innerText.trim().length > 20"
                                 " && !m.querySelector('[data-slot=skeleton], .animate-pulse') }", timeout=4000)
        except Exception:  # noqa: BLE001 - judged by healthy()
            pass
        pg.wait_for_timeout(250)

    def healthy(self, pg, phone: bool = False) -> None:
        if self.errors:
            raise Failure("; ".join(dict.fromkeys(self.errors)))
        state = pg.evaluate("""titles => { const m = document.querySelector('main'); return {
            text: m ? m.innerText.trim().length : -1,
            lost: titles.some(t => document.title.includes(t)),
            wide: document.scrollingElement.scrollWidth - window.innerWidth } }""", NOT_FOUND)
        if state["text"] < self.least:
            raise Failure("nothing drawn in the page" if state["text"] >= 0 else "no <main> in the page")
        if state["lost"]:
            raise Failure("the page-not-found screen is shown")
        if phone and state["wide"] > 2:
            raise Failure(f"the page is {state['wide']} px wider than the phone screen")


# ---- journeys -------------------------------------------------------------------------------------------------------
def j_guide(r: Run) -> None:
    """A new installation offers the start guide once; closed, it stays closed."""
    r.mock.call("POST", "/__mock/scenario", {"name": "ready"})
    pg = r.page()
    r.go(pg, "/")
    dialog = pg.get_by_role("dialog")
    dialog.wait_for()
    dialog.get_by_role("button").nth(2).click()           # "Close, I don't need it"
    dialog.wait_for(state="hidden")
    r.go(pg, "/")
    pg.wait_for_timeout(800)
    if pg.get_by_role("dialog").count():
        raise Failure("the start guide came back after it was closed")
    r.healthy(pg)


def _pages(r: Run, size: dict, lang: str) -> None:
    r.mock.scenario("ready", lang)
    pg, bad = r.page(size, lang), []
    for path in PAGES + [f"/settings/{s}" for s in settings_sections()]:
        r.errors = []
        try:
            r.go(pg, path)
            r.healthy(pg, phone=size is PHONE)
        except Exception as e:  # noqa: BLE001 - every page is tried, the list is the result
            bad.append(f"{path}: {str(e).splitlines()[0][:220]}")
            shot(r, pg, f"pages-{lang}-{size['width']}-{path.strip('/').replace('/', '_') or 'home'}")
    if lang != "en":                                      # the language really changed
        r.go(pg, "/files" if size is DESKTOP else "/settings")
        word = text_of(lang, "nav.settings")
        if not word or word not in pg.content():
            bad.append(f"the interface is not in {lang} after the language was set to {lang}")
    if bad:
        raise Failure(f"{len(bad)} page(s) in {lang}:\n      " + "\n      ".join(bad))


def j_guide_tools(r: Run) -> None:
    """The guide's Tools step: the Browser and Devices are off, each is switched on from the card."""
    r.mock.scenario("ready")
    r.mock.call("PUT", "/api/settings", {"browser_feature": False, "devices_feature": False})
    r.mock.call("PUT", "/api/guide", {"status": "running", "level": "beginner", "mode": "full", "uses": [],
                                      "steps": ["tools", "final"], "index": 0, "done": []})
    pg = r.page()
    r.go(pg, "/")
    for key in ("browser_feature", "devices_feature"):
        b = pg.locator(f'[data-testid="guide-tool-{key}"]')
        b.wait_for()
        b.click()
        b.wait_for(state="detached")                       # on: its button leaves the card
    got = r.mock.call("GET", "/api/settings")
    r.mock.call("PUT", "/api/settings", {"browser_feature": False, "devices_feature": False})
    r.mock.call("POST", "/api/guide/reset")
    if not (got.get("browser_feature") and got.get("devices_feature")):
        raise Failure("the card's buttons did not switch the Browser and Devices on")
    r.healthy(pg)


def j_pages(r: Run) -> None:
    """Every page and every Settings section opens, on a computer, in English."""
    _pages(r, DESKTOP, "en")


def j_pages_phone(r: Run) -> None:
    """The same on a phone: nothing wider than the screen."""
    _pages(r, PHONE, "en")


def j_pages_fr(r: Run) -> None:
    """The same in French, on a computer."""
    _pages(r, DESKTOP, "fr")


def j_pages_fr_phone(r: Run) -> None:
    """The same in French, on a phone."""
    _pages(r, PHONE, "fr")


def j_pages_translated(r: Run) -> None:
    """The same in every other language of the interface (es, de, zh, ja...), on a computer."""
    for lang in TRANSLATED:
        _pages(r, DESKTOP, lang)


def j_pages_translated_phone(r: Run) -> None:
    """The same in every other language, on a phone: a longer word must not push the page wider."""
    for lang in TRANSLATED:
        _pages(r, PHONE, lang)


def j_not_found(r: Run) -> None:
    """An unknown address shows the not-found screen with a way back."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/no-such-page")
    if not any(t in pg.title() for t in NOT_FOUND):
        raise Failure(f"an unknown address does not show the not-found screen (title: {pg.title()!r})")
    pg.locator("main button").first.click()
    pg.wait_for_function("() => location.pathname === '/'")
    r.settle(pg)
    r.healthy(pg)


def j_docs_links(r: Run) -> None:
    """A link to another docs page (`NN-slug.md#heading`) opens it and scrolls to the heading."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/docs/getting-started")
    link = pg.locator("article a", has_text="Telegram").first
    link.wait_for()
    link.click()
    pg.wait_for_function("() => location.pathname === '/docs/telegram' && location.hash === '#threads'")
    pg.wait_for_selector("article h2#threads")
    r.settle(pg)
    if not pg.evaluate("() => { const b = document.getElementById('threads').getBoundingClientRect();"
                       " return b.top >= 0 && b.top < innerHeight }"):
        raise Failure("the heading the link points to is not in view")
    r.healthy(pg)


def j_setup(r: Run) -> None:
    """A server without a password sends every address to the setup form."""
    r.mock.scenario("setup")
    pg = r.page()
    r.go(pg, "/sessions")
    if "/setup" not in pg.url or pg.locator("input[type=password]").count() < 2:
        raise Failure(f"expected the setup form with two password fields, got {pg.url}")
    r.healthy(pg)


def j_login(r: Run) -> None:
    """Signed out: any page asks for the password, a wrong one is refused, the right one opens the page asked."""
    r.mock.scenario("login")
    pg = r.page()
    r.go(pg, "/sessions")
    if "/login" not in pg.url:
        raise Failure(f"a signed-out visitor reached {pg.url}")
    field = pg.locator("input[type=password]")
    field.fill("not-the-password")
    field.press("Enter")
    pg.wait_for_timeout(1200)
    if "/login" not in pg.url:
        raise Failure("a wrong password signed in")
    if not pg.locator("[role=alert], [aria-invalid=true]").count():
        raise Failure("a wrong password shows no error")
    field.fill(PASSWORD)
    field.press("Enter")
    pg.wait_for_url("**/sessions**")
    r.settle(pg)
    r.healthy(pg)


def j_onboarding(r: Run) -> None:
    """The first-run steps: the first one is shown and Continue moves to the second."""
    r.mock.scenario("onboarding")
    pg = r.page()
    r.go(pg, "/")
    if "/welcome" not in pg.url:
        raise Failure(f"expected the first-run steps, got {pg.url}")
    first = pg.locator("main h1").inner_text()
    pg.locator("main").get_by_role("button", name="Continue").click()
    pg.wait_for_function("t => document.querySelector('main h1')?.innerText !== t", arg=first)
    r.healthy(pg)


def _open_session(r: Run, pg) -> None:
    r.go(pg, "/sessions")
    pg.get_by_role("button", name="blog", exact=False).first.click()
    pg.get_by_text(SESSION).first.click()
    pg.wait_for_url("**session=**")
    pg.locator("main textarea").first.wait_for()


def j_session(r: Run) -> None:
    """Open a session from the list, send a message: it appears in the conversation and the box is emptied."""
    r.mock.scenario("ready")
    pg = r.page()
    _open_session(r, pg)
    box, text = pg.locator("main textarea").first, "ui-check: hello from the browser"
    box.fill(text)
    box.press("Enter")
    pg.locator("main").get_by_text(text).first.wait_for()
    if box.input_value():
        raise Failure("the message box still holds the message after it was sent")
    r.healthy(pg)


def j_session_reload(r: Run) -> None:
    """A draft typed in a session survives a reload of the page."""
    r.mock.scenario("ready")
    pg = r.page()
    _open_session(r, pg)
    pg.locator("main textarea").first.fill("ui-check: a draft kept")
    pg.wait_for_timeout(900)
    pg.reload()
    r.settle(pg)
    box = pg.locator("main textarea").first
    box.wait_for()
    pg.wait_for_timeout(600)
    if box.input_value() != "ui-check: a draft kept":
        raise Failure(f"the draft was lost by a reload (box: {box.input_value()!r})")


def j_new_session(r: Run) -> None:
    """New session opens a message box ready to type in."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/sessions")
    pg.locator("main").get_by_role("button", name="New session").first.click()
    pg.locator("textarea").first.wait_for()
    r.healthy(pg)


def j_session_phone(r: Run) -> None:
    """On a phone: the menu lists the sessions, one tapped opens with its message box and the menu closes."""
    r.mock.scenario("ready")
    pg = r.page(PHONE)
    r.go(pg, "/sessions")
    pg.get_by_role("button", name="Menu").first.click()
    drawer = pg.get_by_role("dialog")
    drawer.wait_for()
    topic = drawer.get_by_role("treeitem").filter(has_text="blog").last
    topic.wait_for()
    pg.wait_for_timeout(400)                              # the list settles (a topic unfolds by itself when it is open)
    if topic.get_attribute("aria-expanded") != "true":
        topic.locator("svg").first.click()                # its arrow unfolds it
    drawer.get_by_text(SESSION).first.click()
    drawer.wait_for(state="hidden")
    pg.locator("main textarea").first.wait_for()
    r.healthy(pg, phone=True)


def j_queue_bounded(r: Run) -> None:
    """Twenty waiting messages: the queue card is a scrollable list (first and last message reachable) and the message box stays on screen."""
    r.mock.scenario("ready")
    sid = next(x["id"] for x in r.mock.call("GET", "/api/sessions") if x["title"] == SESSION)
    for i in range(1, 21):
        r.mock.call("POST", f"/api/sessions/{sid}/messages", {"text": f"{i} - Prepare a review of the weekly sales curves, confirm the totals of each sheet, then detail the goals."})
    for size in (SMALL_PHONE, PHONE, {"width": 820, "height": 1180}, DESKTOP):
        pg = r.page(size)
        r.go(pg, f"/sessions?session={sid}")
        box = pg.locator("textarea:visible").last
        box.wait_for()
        pg.wait_for_timeout(600)
        got = pg.evaluate("""() => { const ol = document.querySelector('[aria-live] ol'); if (!ol) return null
            const top = (e) => e.getBoundingClientRect().top, bottom = (e) => e.getBoundingClientRect().bottom, li = ol.querySelectorAll('li')
            ol.scrollTop = 0; const first = top(li[0]) >= top(ol) - 1
            ol.scrollTop = 1e5; const last = bottom(li[li.length - 1]) <= bottom(ol) + 1
            const t = document.querySelector('textarea:not([hidden])').getBoundingClientRect()
            return { n: li.length, first, last, scroll: ol.scrollHeight > ol.clientHeight, inside: t.top >= 0 && t.bottom <= innerHeight } }""")
        if not got or got["n"] < 20:
            raise Failure(f"{size['width']} px: the queue of 20 messages is not shown ({got})")
        if not (got["first"] and got["last"] and got["scroll"] and got["inside"]):
            raise Failure(f"{size['width']} px: the queue is not a bounded scrollable list with the message box on screen ({got})")
        pg.context.close()


def j_agent_phone(r: Run) -> None:
    """On a small phone the agent's name fits in its header, a tap on the avatar opens the profile, the x of a
    special character is big enough for a finger, and the list keeps its state filter when an agent is opened from it."""
    r.mock.scenario("ready")
    pg = r.page(SMALL_PHONE)
    r.go(pg, "/agents/acme/blog/proofreader")
    name = pg.locator("h1 span.truncate").first
    name.wait_for()
    pg.wait_for_timeout(300)
    if name.evaluate("e => e.scrollWidth > e.clientWidth"):
        raise Failure(f"the agent's name is cut on a 360 px phone: {name.inner_text()!r}")
    pg.get_by_role("button", name=text_of("en", "agents.panel.open") or "Profile").first.click()
    pg.get_by_test_id("agent-profile").wait_for()
    r.healthy(pg, phone=True)
    # the x that deletes a character made on this server (the mock's robot) is big enough for a finger
    r.go(pg, "/agents/acme/blog/proofreader?settings=1")
    pg.get_by_test_id("agent-settings-look").click()
    pg.get_by_test_id("avatar-tab-special").click()
    x = pg.get_by_test_id("avatar-special-remove-robot")
    x.wait_for()
    box = x.evaluate("e => { const b = e.getBoundingClientRect(); return [b.width, b.height] }")
    if min(box) < 32:
        raise Failure(f"the x deleting a special character is {box[0]:.0f}x{box[1]:.0f} px on a phone (32 at least)")
    # the drawer takes the list away as it closes: the filter picked in it is still on when it opens again
    r.go(pg, "/agents")
    drawer = pg.get_by_role("dialog")
    pg.get_by_role("button", name="Menu").first.click()
    drawer.get_by_test_id("agents-filter-active").click()
    drawer.locator('a[href^="/agents/acme/"]').first.click()
    drawer.wait_for(state="hidden")
    pg.get_by_role("button", name="Menu").first.click()
    chip = drawer.get_by_test_id("agents-filter-active")
    chip.wait_for()
    if chip.get_attribute("aria-pressed") != "true":
        raise Failure("on a phone the Agents list went back to All after an agent was opened from it")
    # a folder name a group cannot have is said (red field, message), not only a grayed-out button
    r.go(pg, "/agents/groups/new?project=acme")
    pg.get_by_test_id("group-create").wait_for()
    pg.get_by_test_id("group-member-choice").first.get_by_role("checkbox").check()
    pg.get_by_test_id("group-member-choice").nth(1).get_by_role("checkbox").check()
    pg.get_by_text(text_of("en", "groups.create.more") or "More options").click()
    slug = pg.get_by_test_id("group-slug")
    slug.fill("ma super equipe")
    if slug.get_attribute("aria-invalid") != "true":
        raise Failure("a group folder name with spaces is not marked invalid")
    if not pg.get_by_role("alert").filter(has_text=text_of("en", "workspace.nameInvalid") or "letters").count():
        raise Failure("a group folder name with spaces gets no message")
    slug.fill("ok-team")
    if slug.get_attribute("aria-invalid") == "true":
        raise Failure("a valid group folder name is marked invalid")


def j_palette(r: Run) -> None:
    """Ctrl+K opens the command palette; a page typed and Enter goes there."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/")
    pg.keyboard.press("Control+k")
    box = pg.get_by_role("combobox")
    box.wait_for()
    box.fill("Appearance")
    pg.wait_for_timeout(500)
    pg.keyboard.press("Enter")
    pg.wait_for_url("**/settings/appearance**")
    r.settle(pg)
    r.healthy(pg)


def j_theme(r: Run) -> None:
    """The mode button of the sidebar switches between dark and light, and the choice survives a reload."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/")
    dark = "() => document.documentElement.classList.contains('dark')"
    before = pg.evaluate(dark)
    button = pg.get_by_role("button", name=re.compile(r"^Mode"))
    for _ in range(3):                                    # the button walks through dark / light / system
        button.click()
        pg.wait_for_timeout(300)
        if pg.evaluate(dark) != before:
            break
    else:
        raise Failure("the mode button never changed dark / light")
    pg.reload()
    r.settle(pg)
    if pg.evaluate(dark) == before:
        raise Failure("the dark / light choice was lost by a reload")


def j_setting_saved(r: Run) -> None:
    """A switch of Settings -> Features is saved: it is still changed after a reload."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings/features")
    switch = pg.locator("main [role=switch]:not([disabled])").first
    switch.wait_for()
    before = switch.get_attribute("aria-checked")
    switch.click()
    pg.wait_for_function("([b]) => document.querySelector('main [role=switch]:not([disabled])')"
                         "?.getAttribute('aria-checked') !== b", arg=[before])
    pg.wait_for_timeout(500)
    r.go(pg, "/settings/features")
    after = pg.locator("main [role=switch]:not([disabled])").first.get_attribute("aria-checked")
    if after == before:
        raise Failure("the switch went back to its old value after a reload")
    r.healthy(pg)


def j_settings_nav(r: Run) -> None:
    """Settings: a section clicked in the list opens it."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings")
    pg.locator('main nav a[href="/settings/security"]:visible').first.click()
    pg.wait_for_url("**/settings/security")
    r.settle(pg)
    if not pg.locator("main input[type=password]").count():
        raise Failure("Settings -> Security shows no password field")
    # the tab strip of a narrow window follows its own width: the open section stays in view when the window shrinks
    pg = r.page(SMALL_PHONE)               # (a touch device: its tab strip is the one shown)
    pg.set_viewport_size({"width": 820, "height": 1180})
    r.go(pg, "/settings/providers")
    tab = pg.locator("ul a[data-active]:visible").first
    tab.wait_for()
    pg.set_viewport_size(SMALL_PHONE)
    pg.wait_for_function("""() => { const b = [...document.querySelectorAll('ul a[data-active]')].find(x => x.offsetHeight)?.getBoundingClientRect()
        return !!b && b.left >= 0 && b.right <= innerWidth }""", timeout=5000)
    r.healthy(pg)


def j_files(r: Run) -> None:
    """Files: a file clicked in the list is shown in the viewer, with its content."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/files")
    empty = pg.locator("main h3").count()                 # the "select a file" screen
    pg.get_by_role("button", name=re.compile(r"^CLAUDE\.md")).first.click()
    pg.wait_for_function("n => document.querySelectorAll('main h3').length < n || /CLAUDE\\.md/.test(location.href)",
                         arg=max(empty, 1))
    r.settle(pg)
    if "CLAUDE.md" not in pg.locator("main").inner_text():
        raise Failure("the viewer does not show the file that was clicked")
    r.healthy(pg)


def j_team(r: Run) -> None:
    """Team: a message typed and sent appears in the conversation."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/team")
    box, text = pg.locator("main [role=textbox], main textarea").last, "ui-check: hello team"
    box.click()
    pg.keyboard.type(text)
    pg.keyboard.press("Enter")
    pg.locator("main").get_by_text(text).first.wait_for()
    r.healthy(pg)


def j_nav(r: Run) -> None:
    """Every link of the sidebar leads to its page without a full reload losing the shell."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/")
    hrefs = pg.eval_on_selector_all('nav a[href^="/"]', "els => [...new Set(els.map(a => a.getAttribute('href')))]")
    if len(hrefs) < 6:
        raise Failure(f"the sidebar has only {len(hrefs)} links")
    for href in hrefs:
        r.errors = []
        pg.locator(f'nav a[href="{href}"]').first.click()
        pg.wait_for_function("h => location.pathname === h || location.pathname.startsWith(h + '/')", arg=href)
        r.settle(pg)
        try:
            r.healthy(pg)
        except Failure as e:
            raise Failure(f"{href}: {e}") from None
        if not pg.locator(f'nav a[href="{href}"]').count():
            raise Failure(f"the sidebar disappeared on {href}")


def j_sign_out(r: Run) -> None:
    """Sign out (Settings -> Security) goes back to the sign-in form, and the pages are closed again."""
    r.mock.scenario("login")
    pg = r.page()
    r.go(pg, "/")
    pg.locator("input[type=password]").fill(PASSWORD)
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => !location.pathname.startsWith('/login')")
    r.go(pg, "/settings/security")
    pg.locator("main").get_by_role("button", name="Sign out", exact=True).click()
    pg.wait_for_url("**/login**")
    r.go(pg, "/sessions")
    if "/login" not in pg.url:
        raise Failure("the pages are still open after a sign-out")


def j_usage_filters(r: Run) -> None:
    """A long model stays readable on a phone. Clearing filters also clears the download URL."""
    r.mock.scenario("ready")
    pg = r.page(SMALL_PHONE)
    model = "openrouter/deepseek/deepseek-v3.2-speciale"

    def tokens(route):
        response = route.fetch()
        data = response.json()
        data["facets"] = {"funding": ["api", "local"], "model": [model], "key": ["example"]}
        route.fulfill(response=response, json=data)

    pg.route("**/api/stats/tokens*", tokens)
    r.go(pg, "/settings/usage")
    toggle = pg.get_by_test_id("usage-toggle")
    toggle.click()
    filters = pg.get_by_test_id("usage-filters")
    filters.get_by_role("combobox").nth(1).click()
    pg.get_by_role("option", name=model, exact=True).click()
    toggle.click()
    pg.locator("li").filter(has_text=model).first.wait_for()
    export = pg.get_by_test_id("usage-export-json")
    if filters.count() or "model=" not in (export.get_attribute("href") or ""):
        raise Failure("closing the filters must keep the active model in the export")
    pg.get_by_test_id("usage-clear").click()
    if "model=" in (export.get_attribute("href") or ""):
        raise Failure("the download still filters by model after Clear all")
    r.healthy(pg)


def j_usage_agents(r: Run) -> None:
    """Settings -> Usage counts each agent, and the table can be downloaded as it is shown."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings/usage")
    pg.locator("main").get_by_text("Agent", exact=True).first.click()
    table = pg.locator('[data-testid="usage-table"]')
    table.get_by_text("Blog Writer").first.wait_for()
    href = pg.locator('[data-testid="usage-export-csv"]').get_attribute("href") or ""
    if "group=agents" not in href or "format=csv" not in href:
        raise Failure(f"the CSV link does not download the agents shown: {href!r}")
    pg.locator('[data-testid="alert-errors"]').click()            # the alerts: a switch is saved and stays off
    pg.wait_for_function("""() => document.querySelector('[data-testid="alert-errors"]')?.getAttribute('aria-checked') === 'false'""")
    r.go(pg, "/settings/usage")
    if pg.locator('[data-testid="alert-errors"]').get_attribute("aria-checked") != "false":
        raise Failure("the alert switched off is on again after a reload")
    r.healthy(pg)


def j_memory_review(r: Run) -> None:
    """Settings -> Memory shows what Harness wrote by itself and where it comes from; Accept writes, Undo takes back."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings/memory")
    box = pg.locator('[data-testid="memory-review"]')
    box.get_by_text("Articles go out on Tuesdays.").wait_for()
    if box.locator("li").count() != 2:
        raise Failure("the review does not list its two entries")
    box.locator("li").nth(1).get_by_text("agents/writer/memory.md").wait_for()      # where the line was written
    box.locator("li").first.get_by_role("button", name="Accept").click()
    box.locator("li").first.get_by_role("button", name="Undo").wait_for()            # written: it can be taken back
    box.locator("li").nth(1).get_by_role("button", name="Undo").click()
    pg.wait_for_function("""() => document.querySelectorAll('[data-testid="memory-review"] li').length === 1""")
    r.healthy(pg)


def j_logs_search(r: Run) -> None:
    """Settings -> System: a search in the logs says how many lines match; /metrics shows its token once."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings/system")
    pg.locator('main input[maxlength="200"]').fill("cron")
    pg.wait_for_function("""() => /\\d/.test(document.querySelector('[data-testid="logs-count"]')?.innerText || '')""")
    pg.locator('[data-testid="metrics-switch"]').click()
    pg.locator('[data-testid="metrics-url"]').wait_for()
    if "/metrics" not in pg.locator('[data-testid="metrics-url"]').inner_text():
        raise Failure("the metrics address is not shown once the switch is on")
    # a search that fails is not an empty journal: the error and a retry, then the lines once the journal answers
    down = {"on": True}

    def logs(route):
        if down["on"] and "q=wait" in route.request.url:
            route.fulfill(status=503, content_type="application/json", body='{"error":{"code":"down","message":"Journal unavailable"}}')
        else:
            route.fallback()

    pg.route("**/api/system/logs*", logs)
    pg.locator('main input[maxlength="200"]').fill("wait")      # a text not searched yet (the answers are cached)
    pg.get_by_test_id("logs-error").wait_for(timeout=20000)
    if "No log lines" in pg.get_by_test_id("logs-box").inner_text():
        raise Failure("a failed log search says there are no log lines")
    down["on"] = False
    pg.get_by_test_id("logs-error").get_by_role("button", name="Retry").click()
    pg.get_by_test_id("logs-error").wait_for(state="detached")
    r.errors.clear()                                          # the 503 above were asked for
    r.healthy(pg)


def _voice_routes(pg, engine: str, wake: dict | None = None) -> list:
    """The voice answers of the mock backend (it has none): Whisper ready; with `wake`, the voice-mode settings too
    (a PUT sets the fields it carries, after 150 ms like a far server). Returns the list of the bodies PUT."""
    puts: list = []
    st = {"wake": False, "wake_phrase": ""}
    voice = {"settings": {"engine": engine, "language": "auto", "mic": True, "call": True, "listen": True}, "ready": True, "reason": None, "ffmpeg": True,
             "local": {"installed": True, "loaded": None, "recommended": "small", "ram_gb": 8, "cpus": 4, "models": []},
             "keys": {"groq": False, "openai": False, "openrouter": False}, "key_names": {"groq": "G", "openai": "O", "openrouter": "R"},
             "install": {"state": "idle"}, "max_seconds": 300}
    call = lambda: {"settings": {"mode": "local", "provider": None, "openai_key": None, "gemini_key": None, "openai_model": "", "openai_voice": "",
                                 "gemini_model": "", "gemini_voice": "", "reply_provider": "piper", "reply_model": "", "reply_voice": "", "talker_model": "auto",
                                 "local_voice": "", "local_speed": 1, "silence_ms": 800, **st}, "talker_options": [], "provider": None,
                    "keys": {"openai": {"found": [], "using": None}, "gemini": {"found": [], "using": None}},
                    "local": {"ready": True, "reason": None, "tts": {"ready": True, "voices": [], "catalogue": [], "languages": [], "no_voice": [], "install": {"state": "idle"}}},
                    "cloud": {"ready": False, "reason": "no_key"}, "ready": True, "voices": {"openai": [], "gemini": [], "local": []}, "silence_range": [300, 2000],
                    "wake": {"ready": True, "reason": None, "max_seconds": 5}}

    def handle(route):
        path = urlsplit(route.request.url).path
        if path == "/api/voice":
            route.fulfill(json=voice)
        elif path == "/api/voice/call":
            route.fulfill(json=call())
        elif path == "/api/voice/call/settings":
            body = json.loads(route.request.post_data or "{}")
            puts.append(body)
            time.sleep(0.15)
            st.update(body)
            route.fulfill(json=call())
        else:
            route.fallback()

    pg.route("**/api/voice**", handle)
    return puts


def j_wake_word(r: Run) -> None:
    """Settings -> Voice: a click on the wake-word switch right after typing the phrase (the blur saves the phrase) is not lost."""
    r.mock.scenario("ready")
    pg = r.page()
    puts = _voice_routes(pg, "local")
    pg.add_init_script("navigator.mediaDevices && (navigator.mediaDevices.getUserMedia = async () => new MediaStream())")
    r.go(pg, "/settings/voice")
    pg.wait_for_selector("#mxb", state="detached")                  # the start screen is gone: the raw mouse below hits the page
    phrase = pg.get_by_test_id("vmode-wake-phrase")
    phrase.scroll_into_view_if_needed()
    phrase.fill("Hey Harness")
    switch = pg.locator("#vmode-wake")
    switch.evaluate("e => e.scrollIntoView({ block: 'center' })")      # clear of the floating buttons of the corner
    box = switch.bounding_box()
    pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    pg.mouse.down()                      # the blur sends the phrase; the answer comes after the click is over
    pg.wait_for_timeout(120)
    pg.mouse.up()
    pg.wait_for_function("() => document.querySelector('#vmode-wake')?.getAttribute('aria-checked') === 'true'", timeout=5000)
    if not any(b.get("wake") is True for b in puts) or not any(b.get("wake_phrase") == "Hey Harness" for b in puts):
        raise Failure(f"the phrase and the switch were not both saved: {puts}")
    r.healthy(pg)


def j_voice_chip(r: Run) -> None:
    """A voice message heard while it uploads keeps playing when the upload ends (the chip never stays on Pause with no sound)."""
    r.mock.scenario("ready")
    pg = r.page()
    pg.context.grant_permissions(["microphone"])
    _voice_routes(pg, "local")

    held: list = []
    pg.route("**/api/uploads*", lambda route: held.append(route))      # a slow connection: the upload waits until we say
    _open_session(r, pg)
    pg.locator("[data-voice-button]").first.click()
    pg.wait_for_timeout(4000)
    pg.locator("[data-voice-overlay] button").last.click()
    chip = pg.get_by_test_id("voice-chip")
    chip.wait_for()
    chip.locator("button").first.click()
    chip.get_by_role("button", name="Pause").wait_for()
    pg.wait_for_timeout(1000)
    if not held:
        raise Failure("the recording was not being uploaded")
    held.pop().fallback()                # the upload ends while the recording is heard
    pg.wait_for_timeout(1500)
    state = chip.evaluate("e => ({ label: e.querySelector('button').getAttribute('aria-label'), paused: e.querySelector('audio').paused })")
    if (state["label"] == "Pause") == state["paused"]:
        raise Failure(f"the voice chip says {state['label']!r} while the sound is {'paused' if state['paused'] else 'playing'}")
    r.healthy(pg)


def j_community(r: Run) -> None:
    """Settings -> Community: three tabs, a listing shows what it would do, and installs only once that was read."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings/community")
    pg.locator('[data-testid="community-disclaimer"]').wait_for()   # who is responsible is said before any install
    box = pg.locator('[data-testid="community-list"]')
    box.get_by_text("Shopify stats").wait_for()
    if box.get_by_text("Neon sunset").count():
        raise Failure("a theme is listed under Extensions")
    box.get_by_role("button").first.click()
    rep = pg.locator('[data-testid="community-report"]')
    rep.get_by_text("starts a process on the server").wait_for()
    go = pg.locator('[data-testid="community-install"]')
    if go.is_enabled():
        raise Failure("a package with points in red can be installed before they are read")
    rep.locator('input[type="checkbox"]').check()
    go.click()
    rep.wait_for(state="detached")
    box.get_by_role("button").first.wait_for(state="detached")     # installed: no button any more
    pg.get_by_role("radio").nth(1).click()
    box.get_by_text("Neon sunset").wait_for()
    r.healthy(pg)


def j_turn_details(r: Run) -> None:
    """The line under an answer opens "Turn details": the steps of the turn, in English, with its failed tool."""
    r.mock.scenario("ready")
    pg = r.page()
    got = r.mock.call("GET", "/api/sessions")
    idle = next(x for x in (got["sessions"] if isinstance(got, dict) else got) if x.get("state") == "idle" and x.get("turns"))
    r.go(pg, f"/sessions?path={idle['path']}&session={idle['id']}")
    menu = pg.locator('[data-testid="result-line-menu"]').last
    menu.scroll_into_view_if_needed()
    menu.click()
    pg.locator('[data-testid="turn-details-open"]').click()
    box = pg.locator('[data-testid="turn-details"]')
    box.locator('[data-testid="turn-steps"] li').first.wait_for()
    text = box.inner_text()
    if box.locator('[data-testid="turn-steps"] li').count() < 3 or "failed" not in text:
        raise Failure(f"the steps of the turn are not shown: {' '.join(text.split())[:160]!r}")
    if "trace." in text:
        raise Failure("the window shows text keys instead of its texts")
    r.healthy(pg)


def j_push_feed(r: Run) -> None:
    """Settings -> Notifications -> Mobile notifications: what of the feed rings on the phones is saved."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings/alerts")
    box = pg.get_by_role("combobox", name="From the Notifications feed")
    box.wait_for()
    box.click()
    pg.get_by_role("option", name="Requests only").click()
    pg.wait_for_timeout(500)
    r.go(pg, "/settings/alerts")
    box = pg.get_by_role("combobox", name="From the Notifications feed")
    box.wait_for()
    if "Requests only" not in box.inner_text():
        raise Failure("the choice went back to its old value after a reload")
    r.healthy(pg)


def j_share(r: Run) -> None:
    """Another app shares a text and a link to the installed app (phone): a new session opens with them typed in."""
    r.mock.scenario("ready")
    pg = r.page(PHONE)
    pg.add_init_script("Object.defineProperty(navigator, 'standalone', { get: () => true })")   # the installed app
    r.go(pg, "/sessions")
    pg.evaluate("navigator.serviceWorker.ready")
    r.go(pg, "/sessions")                       # the service worker now answers the requests of the page
    pg.evaluate("""() => { const f = document.createElement('form'); f.method = 'post'; f.action = '/share'
        f.enctype = 'multipart/form-data'
        f.innerHTML = '<input name="text" value="Look at this before the call"><input name="url" value="https://example.com/pricing">'
        document.body.appendChild(f); f.submit() }""")
    pg.wait_for_url("**/sessions?*new=1*")
    r.settle(pg)
    box = pg.locator("main textarea").first
    box.wait_for()
    pg.wait_for_function("() => (document.querySelector('main textarea')?.value || '').includes('example.com/pricing')")
    if "Look at this before the call" not in box.input_value():
        raise Failure("the shared text is not in the message box")
    r.healthy(pg, phone=True)


def j_task_start(r: Run) -> None:
    """A task is started from its sheet: a new session opens with the task typed in, and once the message is sent the
    task shows the pull request of that session."""
    r.mock.scenario("ready")
    title = "Fix the login page"
    r.mock.call("PUT", "/api/settings", {"code_mode": True})
    task = r.mock.call("POST", "/api/tasks", {"title": title, "notes": "The form loses the e-mail on an error.",
                                              "topic_path": "projects/acme/topics/blog"})
    pg = r.page()
    r.go(pg, f"/tasks?project=all&task={task['id']}")
    pg.get_by_test_id("task-start").click()
    pg.wait_for_url("**/sessions?*new=1*")
    box = pg.locator("main textarea").first
    box.wait_for()
    pg.wait_for_function("(t) => (document.querySelector('main textarea')?.value || '').includes(t)", arg=title)
    if "loses the e-mail" not in box.input_value():
        raise Failure("the notes of the task are not in the message box")
    box.press("Enter")
    pg.locator("main").get_by_text(title).first.wait_for()
    r.go(pg, f"/tasks?project=all&task={task['id']}")
    line = pg.get_by_test_id("task-work-line")
    line.wait_for()
    if "#12" not in line.inner_text() or "checks failed" not in line.inner_text():
        raise Failure(f"the task does not show its pull request and checks: {line.inner_text()!r}")
    pg.get_by_test_id("task-session").wait_for()
    r.healthy(pg)
    # its pull request opens here on the failed checks: the log of the job is read, then Claude is asked to fix them
    pg.get_by_test_id("task-pr").click()
    pg.get_by_test_id("pr-check-log").first.click()
    log = pg.get_by_test_id("pr-check-log-text")
    log.get_by_text("FAIL: status.txt says broken").wait_for()
    if pg.get_by_test_id("pr-check-rerun").count() != 1 or "The preview could not be built" not in pg.get_by_test_id("pr-checks").inner_text():
        raise Failure("the failed checks do not show their re-run button and what they say")
    pg.get_by_test_id("pr-fix-checks").click()
    pg.wait_for_url("**/sessions/**")
    pg.locator("main").get_by_text("Checks failed on aaaaaaaaa").first.wait_for()
    r.healthy(pg)


def j_verify(r: Run) -> None:
    """The verification command of a repository, in the Changes view: proposed, kept, run before a push; a failure
    warns and goes to Claude, a pass lets the push through."""
    r.mock.scenario("ready")
    r.mock.call("PUT", "/api/settings", {"code_mode": True})
    pg = r.page()
    r.go(pg, "/sessions")
    pg.get_by_role("button", name="blog", exact=False).first.click()
    pg.get_by_text("Editorial calendar for November").first.click()      # a session that is not running
    pg.wait_for_url("**session=**")
    box = pg.locator("main textarea").first
    box.fill("ui-check: fix the login page")
    box.press("Enter")
    pg.get_by_test_id("changes-chip").first.click()
    pg.get_by_test_id("verify-set").click()
    field = pg.get_by_test_id("verify-form").locator("input")
    if field.input_value() != "npm test":
        raise Failure(f"the command the repository declares is not proposed: {field.input_value()!r}")
    field.press("Enter")
    pg.get_by_test_id("verify-run").wait_for()
    pg.get_by_test_id("push").click()                     # the command runs first
    pg.get_by_test_id("verify-wait").wait_for()
    pg.get_by_test_id("verify-failed").wait_for()
    if r.mock.call("GET", "/api/code/status")["ahead"] != 1:
        raise Failure("the push went out although the verification failed")
    pg.get_by_test_id("verify-output-btn").click()
    pg.get_by_test_id("verify-output").get_by_text("FAIL login.test.js").wait_for()
    pg.get_by_test_id("verify-fix").click()
    pg.get_by_test_id("verify-run").click()
    pg.locator("[data-testid=verify-state][data-state=passed]").wait_for()
    pg.get_by_test_id("push").click()
    pg.get_by_test_id("push").wait_for(state="detached")
    if r.mock.call("GET", "/api/code/status")["ahead"] != 0:
        raise Failure("the push did not go out after a passed verification")
    r.healthy(pg)


def j_webhook_secret(r: Run) -> None:
    """A new generic webhook comes with a signing secret; "cannot sign" sends none; an older open one is warned about."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/settings/webhooks")
    pg.locator('[data-hook-id="w_old1"] button').first.click()
    pg.get_by_text("No signing secret: anyone who has its URL can call it").wait_for()
    for name, unsigned in (("Signed form", False), ("Uptime", True)):
        pg.locator('[data-testid="hook-new"]').click()
        ed = pg.locator('[data-testid="hook-editor"]')
        ed.locator('[data-testid="hook-name"]').fill(name)
        if unsigned:
            ed.locator('[data-testid="hook-unsigned"]').click()
            if ed.locator('[data-testid="hook-secret"]').count():
                raise Failure("the secret field stays when the service cannot sign")
        ed.locator('[data-testid="hook-command"]').fill("/bin/true")
        ed.locator('[data-testid="hook-save"]').click()
        ed.locator('[data-testid="hook-url"]').wait_for()
        shown = ed.locator('[data-testid="hook-new-secret"]').count()
        if shown != (0 if unsigned else 1):
            raise Failure(f"{name}: the secret made for it is {'shown' if shown else 'not shown'} with its URL")
        ed.get_by_role("button", name="Done").click()
        ed.wait_for(state="hidden")
    got = {h["name"]: h for h in r.mock.call("GET", "/api/webhooks")["hooks"]}
    if not got["Signed form"]["has_secret"] or got["Uptime"]["has_secret"] or not got["Uptime"]["trigger"].get("unsigned"):
        raise Failure(f"signed / unsigned not as chosen: {got['Signed form']['has_secret']}, {got['Uptime']['trigger']}")
    r.healthy(pg)


def j_merge_gate(r: Run) -> None:
    """A repository that holds its merges: in the PR view the merge is "Merge anyway" until the verification passed
    and another model accepted the commit; then it is the plain merge."""
    r.mock.scenario("ready")
    r.mock.call("PUT", "/api/settings", {"code_mode": True})
    r.mock.call("PUT", "/api/code/verify", {"repo": "/srv/app", "command": "npm test", "gate": True})
    task = r.mock.call("POST", "/api/tasks", {"title": "Fix the login page", "topic_path": "projects/acme/topics/blog"})
    r.mock.call("POST", f"/api/tasks/{task['id']}/session", {"session": "x"})
    pg = r.page()
    r.go(pg, f"/tasks?project=all&task={task['id']}")
    pg.get_by_test_id("task-pr").click()
    gate = pg.get_by_test_id("gate")
    gate.wait_for()
    merge = pg.get_by_test_id("pr-merge")
    if gate.get_attribute("data-open") != "false" or "Merge anyway" not in merge.inner_text():
        raise Failure(f"a held merge is not shown as held: {merge.inner_text()!r}")
    pg.get_by_test_id("gate-verify").click()
    pg.get_by_test_id("gate-review").click()
    pg.locator("[data-testid=gate][data-open=true]").wait_for()
    pg.get_by_test_id("gate-summary").get_by_text("The form keeps the e-mail").wait_for()
    if "Merge anyway" in merge.inner_text():
        raise Failure("the merge is still held after the verification and the review")
    merge.click()
    pg.get_by_role("alertdialog").get_by_role("button").last.click()
    pg.get_by_role("alertdialog").wait_for(state="detached")
    for _ in range(50):
        if r.mock.call("GET", "/api/git/pull/merged-how")["merged"]:
            break
        time.sleep(0.1)
    if r.mock.call("GET", "/api/git/pull/merged-how")["merged"] != "open":
        raise Failure("the merge did not go through the open gate")
    r.healthy(pg)


def _rename_row(r: Run, pg, kind: str, name: str):
    """Opens Rename in place on the project or topic row `name` (its menu by a right click): the field, focused."""
    row = pg.get_by_test_id(f"tree-{kind}").filter(has_text=name).first
    row.click(button="right")
    pg.get_by_test_id(f"{kind}-rename").click()
    field = pg.get_by_test_id("inline-rename").locator("input")
    field.wait_for()
    pg.wait_for_function("() => document.activeElement && document.activeElement.closest('[data-testid=inline-rename]')")
    return field


def j_rename_menu(r: Run) -> None:
    """Rename in the list: a right click in the field saves nothing and opens no row menu."""
    r.mock.scenario("ready")
    pg = r.page()
    sent: list[str] = []
    pg.on("request", lambda q: q.method == "PATCH" and "/api/workspace/projects/" in q.url and sent.append(q.url))
    r.go(pg, "/sessions")
    field = _rename_row(r, pg, "topic", "blog")
    field.fill("blo")
    field.click(button="right")
    pg.wait_for_timeout(500)
    if sent:
        raise Failure(f"a right click in the field saved the half-typed name ({len(sent)} request)")
    if pg.get_by_role("menu").count():
        raise Failure("a right click in the field opened the row's menu")
    pg.keyboard.press("Escape")
    r.healthy(pg)


def j_rename_refused(r: Run) -> None:
    """Rename in the list: a name the server refuses is not sent again by a click elsewhere, which closes the field."""
    r.mock.scenario("ready")
    pg = r.page()
    sent: list[str] = []
    pg.on("request", lambda q: q.method == "PATCH" and "/api/workspace/projects/" in q.url and sent.append(q.url))
    r.go(pg, "/sessions")
    field = _rename_row(r, pg, "topic", "blog")
    field.fill("seo")                                     # taken in this project: refused
    field.press("Enter")
    pg.wait_for_timeout(600)
    pg.locator("main").first.click(position={"x": 5, "y": 5})
    pg.wait_for_timeout(600)
    if len(sent) != 1:
        raise Failure(f"a refused name was sent {len(sent)} times (once expected)")
    if pg.get_by_test_id("inline-rename").count():
        raise Failure("a click elsewhere after a refused name left the field open")
    r.healthy(pg)


def j_rename_long(r: Run) -> None:
    """Rename in the list: with a long name the field takes the row (the folder name it becomes is its tooltip)."""
    r.mock.scenario("ready")
    pg = r.page()
    r.go(pg, "/sessions")
    field = _rename_row(r, pg, "project", "acme")
    field.fill("A Very Long Project Name To See What Happens")
    pg.wait_for_timeout(200)
    box = pg.get_by_test_id("inline-rename").bounding_box()
    width = field.bounding_box()["width"]
    if width < 96 or width < 0.6 * box["width"]:
        raise Failure(f"the rename field is {width:.0f} px wide in a {box['width']:.0f} px row with a long name")
    if field.get_attribute("title") != "a-very-long-project-name-to-see-what-happens":
        raise Failure("the folder name the text becomes is not the tooltip of the rename field")
    pg.keyboard.press("Escape")
    r.healthy(pg)

def _browser_api(pg, exits: list[dict], temporary: list[dict] | None = None) -> None:
    """Answers /api/browser/* of this page from memory (the mock has no Browser): the status, the profile `main`, and the
    change of an exit - a password pasted in a proxy address goes to the vault, so the address comes back without it."""
    profile = {"id": "main", "name": "", "exit": "direct", "on_exit_down": "wait", "project": ""}
    state = {"state": "stopped", "started": None, "last_use": None, "stops_at": None, "profile": "main", "nav": None, "tabs": [],
             "front": None, "page": None, "control": False, "control_by": None, "busy": False, "turns": [], "mem": 0,
             "level": "", "bytes": 0, "blocked": [], "dialog": None, "chooser": None}
    row = {**profile, "state": "stopped", "shown": "stream", "tabs": 0, "awake": 0, "mem": 0, "turns": 0, "control": False,
           "asks": False, "has_data": False, "gone": False, "agents": 0}
    status = {"feature": True, "navigators": [], "available": {"ok": True, "missing": []}, "vnc": {"ok": True, "missing": []},
              "tools": {"tailscale": True, "wireguard": True}, "setup": {"running": False, "log": [], "error": None},
              "profiles": [row], "exits": exits, "direct": {"test": None}, "asks": [], "waiting": [],
              "settings": {"ask": True, "wait_min": 30, "downloads": False, "idle_min": 30, "tab_sleep_min": 20, "max_tabs": 8,
                           "max_active_profiles": 2, "exit_wait_s": 180, "search": "google"},
              "summary": {"running": [], "mem": 0, "turns": {}, "tabs": {}, "cap": 2, "server_used": 0, "server_total": 1, "level": "ok"}}
    view = {"profile": profile, "browser": state, "gone": False, "agents": [], "person": [], "temporary": temporary or [],
            "actions": [], "asks": []}

    def handle(route) -> None:
        req = route.request
        path = urlsplit(req.url).path[len("/api/browser"):]
        if req.method == "GET" and path == "":
            return route.fulfill(json=status)
        if req.method == "GET" and path == "/profiles/main":
            return route.fulfill(json=view)
        if req.method == "GET" and path == "/asks":
            return route.fulfill(json={"asks": []})
        if req.method == "PUT" and path.startswith("/exits/"):
            exit_ = next((e for e in exits if e["id"] == path.split("/")[2]), None)
            body = req.post_data_json or {}
            m = re.match(r"^(\w+)://(?:([^:@/]*)(?::([^@/]*))?@)?(.*)$", body.get("url", ""))
            if exit_ and m:
                exit_.update(url=f"{m[1]}://{m[4]}", user=m[2] or body.get("user", ""), secret=bool(m[3] or body.get("secret")))
            return route.fulfill(json=exit_ or {})
        route.fulfill(status=404, json={"error": "not_found", "message": "not in this check"})

    pg.route(re.compile(r"/api/browser(/|\?|$)"), handle)


def j_browser_proxy(r: Run) -> None:
    """Settings -> Browser -> a proxy: an address pasted with its password is saved, and the form then shows what the
    server kept (the address without the password, the user)."""
    r.mock.scenario("ready")
    r.mock.call("PUT", "/api/settings", {"browser_feature": True})
    pg = r.page()
    _browser_api(pg, [{"id": "px1", "name": "Proxy", "type": "proxy", "url": "socks5://h.example.net:1080", "user": "", "state": "up",
                       "since": None, "error": "", "latency_ms": None, "test": None, "secret": False}])
    r.go(pg, "/settings/browser?exit=px1")
    form = pg.get_by_test_id("browser-proxy-form")
    form.wait_for()
    form.locator("#px-url").fill("socks5://moi:MotDePasse@h.example.net:1080")
    with pg.expect_response(lambda x: x.request.method == "PUT" and "/exits/px1" in x.url):
        form.get_by_role("button", name="Save", exact=True).click()
    pg.wait_for_timeout(600)                              # the status is read again
    url, user = form.locator("#px-url").input_value(), form.locator("#px-user").input_value()
    if "MotDePasse" in url:
        raise Failure(f"the password pasted in the address stays readable in the form after Save: {url!r}")
    if user != "moi":
        raise Failure(f"the user the server kept is not shown after Save: {user!r}")
    if form.get_by_role("button", name="Save", exact=True).is_enabled():
        raise Failure("Save stays active after the exit was saved")


def j_browser_profile_phone(r: Run) -> None:
    """Settings -> Browser -> a profile, on a small phone: the Watch button of a running session is on the screen, 40 px high."""
    r.mock.scenario("ready")
    r.mock.call("PUT", "/api/settings", {"browser_feature": True})
    pg = r.page(SMALL_PHONE)
    now = int(time.time())
    _browser_api(pg, [], [{"session": "s1", "title": "Research the competitors", "path": "projects/acme/topics/blog", "first": now - 600,
                           "last": now - 60, "actions": 5, "sites": ["example.com", "example.org"], "open": True, "turns": 0}])
    r.go(pg, "/settings/browser?profile=main")
    watch = pg.get_by_test_id("browser-temporary").get_by_role("button", name="Watch")
    watch.first.wait_for()
    box = watch.first.bounding_box()
    width = pg.evaluate("window.innerWidth")
    if box["x"] + box["width"] > width + 1:
        raise Failure(f"the Watch button of a running session ends at {box['x'] + box['width']:.0f} px on a {width} px screen")
    if box["height"] < 39:
        raise Failure(f"the Watch button is {box['height']:.0f} px high on a phone (40 at least)")


def j_pager_two_fingers(r: Run) -> None:
    """Phone, Zones: a second finger put down during the slide to the next session brings the pages back in place."""
    r.mock.scenario("ready")
    ids = [x["id"] for x in r.mock.call("GET", "/api/sessions")][:3]
    r.mock.call("POST", "/api/sessions/open", {"open": ids, "tabs": False, "front": ids[0]})
    pg = r.page(PHONE)
    pg.add_init_script("if (!localStorage.getItem('mx-sessions')) localStorage.setItem('mx-sessions', JSON.stringify({ state: { tabs: false }, version: 2 }))")
    r.go(pg, f"/sessions?session={ids[0]}")
    pg.get_by_test_id("pager").wait_for()
    pg.wait_for_function("() => document.querySelectorAll('[data-testid=pager] > [data-page]').length >= 2", timeout=8000)
    # the start screen fades out over the page: a finger would land on it
    pg.wait_for_function("() => document.elementFromPoint(250, 400)?.closest('[data-testid=pager]')", timeout=8000)
    cdp = pg.context.new_cdp_session(pg)

    def touch(kind: str, *points: tuple[int, int]) -> None:
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y, "id": i} for i, (x, y) in enumerate(points)]})

    page = pg.locator("[data-testid=pager] > [data-page='0']")
    touch("touchStart", (250, 400))
    for dx in range(10, 110, 10):
        touch("touchMove", (250 - dx, 400))
        pg.wait_for_timeout(30)
    pg.wait_for_timeout(100)
    if page.evaluate("e => e.getBoundingClientRect().left") > -50:
        raise Failure("the drag did not move the session (the check could not set the gesture up)")
    touch("touchStart", (150, 400), (60, 500))            # the second finger
    touch("touchEnd")
    pg.wait_for_timeout(1000)
    left = page.evaluate("e => e.getBoundingClientRect().left")
    if abs(left) > 2:
        raise Failure(f"the session stays {left:.0f} px off its place after a second finger ended the drag")


def j_mcp_race(r: Run) -> None:
    """Settings -> MCP: the end of a connection closed meanwhile (it fails, or it works) does nothing to the window opened
    for another server."""
    r.mock.scenario("ready")
    for first, outcome in (("alpha", "refused"), ("gamma", "connected")):
        pg = r.page()
        r.go(pg, "/settings/mcp")
        dialog = pg.get_by_role("dialog")

        def connect(name: str) -> None:
            pg.locator("main li").filter(has_text=name).get_by_role("button", name="Connect", exact=True).click()
            dialog.get_by_role("link", name="Open the sign-in page").wait_for()

        connect(first)
        dialog.locator("input").fill("http://localhost:45454/callback?code=abc&state=x")
        dialog.get_by_role("button", name="Finish").click()   # the answer takes 2.5 s
        pg.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        connect("beta")
        pg.wait_for_timeout(3000)
        if not dialog.count():
            raise Failure(f"the window of beta closed when the connection of {first} ended ({outcome})")
        if dialog.get_by_text("the code was refused").count():
            raise Failure(f"the error of {first} is shown in the window of beta")
        if not dialog.get_by_role("link", name="Open the sign-in page").count():
            raise Failure(f"beta lost its sign-in link when the connection of {first} ended ({outcome})")


def j_terminal_password(r: Run) -> None:
    """Settings -> Features -> Code mode: the password typed is gone once the window is closed (Cancel or Escape)."""
    r.mock.scenario("ready")
    r.mock.call("PUT", "/api/settings", {"code_mode": False})
    pg = r.page()
    r.go(pg, "/settings/features")
    dialog = pg.get_by_role("dialog")
    box = dialog.locator("input[type=password]")
    for how in ("Cancel", "Escape"):
        pg.locator("#ft-terminal").click()
        box.wait_for()
        box.fill("not-my-password")
        if how == "Cancel":
            dialog.get_by_role("button", name="Cancel").click()
        else:
            pg.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        pg.locator("#ft-terminal").click()
        box.wait_for()
        if box.input_value():
            raise Failure(f"the password typed before {how} is still in the window when it opens again")
        if dialog.get_by_role("button", name="Turn on").is_enabled():
            raise Failure(f"Turn on is usable without a password after {how}")
        pg.keyboard.press("Escape")
        dialog.wait_for(state="hidden")

def _style_panel(r: Run, pg, keyboard: bool = False):
    """Opens Style in the ⋯ menu of the project `acme` (by the mouse, or the keyboard: Down to Style, Right); returns the
    list of color PATCH bodies the page sends."""
    sent: list[str] = []
    pg.on("request", lambda q: q.method == "PATCH" and "/api/workspace/projects/acme" in q.url and sent.append(q.post_data or ""))
    r.go(pg, "/sessions")
    pg.get_by_test_id("tree-project").filter(has_text="acme").first.click(button="right")
    trigger = pg.get_by_test_id("project-style")
    trigger.wait_for()
    if keyboard:
        pg.wait_for_function("() => document.activeElement?.getAttribute('role') === 'menu' || document.activeElement?.closest('[role=menu]')")
        for _ in range(12):
            if pg.evaluate("() => document.activeElement?.dataset.testid") == "project-style":
                break
            pg.keyboard.press("ArrowDown")
            pg.wait_for_timeout(50)
        pg.keyboard.press("ArrowRight")
    else:
        trigger.click()
    pg.get_by_test_id("project-style-panel").wait_for()
    return sent


def j_project_style(r: Run) -> None:
    """Style of a project: the sliders follow a color picked in the palette, and the panel works with the keyboard."""
    r.mock.scenario("ready")
    pg = r.page()
    sent = _style_panel(r, pg)
    pg.get_by_label("Rose").click()
    pg.get_by_test_id("project-style-custom").click()
    hue, chroma = pg.get_by_role("slider").nth(0), pg.get_by_role("slider").nth(1)
    if (hue.input_value(), chroma.input_value()) != ("30", "0.2"):
        raise Failure(f"after Rose the sliders read {hue.input_value()} / {chroma.input_value()} (30 / 0.2 expected)")
    chroma.press("ArrowLeft")                              # one step of the slider keeps the picked hue
    pg.wait_for_timeout(500)
    if not sent or json.loads(sent[-1]).get("color") != "30/0.195":
        raise Failure(f"one step of the chroma slider after Rose saved {sent[-1:]!r} (color 30/0.195 expected)")
    pg.keyboard.press("Escape")
    pg.keyboard.press("Escape")
    # the keyboard: Tab goes into the panel, Enter picks, an arrow on a slider reaches the slider, Escape closes the menu
    r.mock.scenario("ready")
    pg = r.page()
    sent = _style_panel(r, pg, keyboard=True)
    inside = "() => !!document.activeElement?.closest('[data-testid=project-style-panel]') && document.activeElement.tagName"
    pg.keyboard.press("Tab")
    if pg.evaluate(inside) != "BUTTON":
        raise Failure("Tab in the Style panel does not reach a button of the panel")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(400)
    if not sent:
        raise Failure("Enter on the first emoji of the Style panel saved nothing")
    for _ in range(40):                                    # Tab goes on through the panel up to the Customize button
        if pg.evaluate("() => document.activeElement?.dataset.testid") == "project-style-custom":
            break
        pg.keyboard.press("Tab")
    if not pg.get_by_role("slider").count():               # (already shown once a color of the sliders is saved)
        pg.keyboard.press("Enter")
    pg.keyboard.press("Tab")
    before = pg.get_by_role("slider").nth(0).input_value()
    pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(300)
    if not pg.get_by_test_id("project-style-panel").count() or pg.get_by_role("slider").nth(0).input_value() == before:
        raise Failure("an arrow key on the hue slider did not reach the slider")
    pg.keyboard.press("Shift+Tab")
    if pg.evaluate("() => document.activeElement?.dataset.testid") != "project-style-custom":
        raise Failure("Shift+Tab does not go back to the previous element of the panel")
    pg.keyboard.press("Escape")
    try:
        pg.get_by_test_id("project-style-panel").wait_for(state="hidden", timeout=3000)
    except Exception:  # noqa: BLE001
        raise Failure("Escape no longer closes the Style panel") from None
    r.healthy(pg)


def j_task_long_title(r: Run) -> None:
    """A task whose title is a long web address stays inside its card on the board, at 360 and 1280 px."""
    r.mock.scenario("ready")
    url = "https://example.com/" + "a" * 80                  # one word of 100 characters
    r.mock.call("POST", "/api/tasks", {"title": url, "topic_path": "projects/acme/topics/blog"})
    for size in (SMALL_PHONE, DESKTOP):
        pg = r.page(size)
        pg.add_init_script("localStorage.setItem('mx-tasks', JSON.stringify({view: 'board'}))")   # a phone opens on the list
        r.go(pg, "/tasks?project=all")
        card = pg.locator("[data-task-id]").filter(has_text="aaaaaaaa").first
        card.wait_for()
        wide = card.evaluate("(c) => c.scrollWidth - c.clientWidth")
        row = card.evaluate("(c) => Math.max(...[...c.children].map((x) => x.getBoundingClientRect().right)) - c.getBoundingClientRect().right")
        if wide > 0 or row > 1:
            raise Failure(f"a long address in a task title overflows its card at {size['width']} px ({wide} / {row:.0f} px)")


JOURNEYS = {
    "guide": j_guide, "pages": j_pages, "pages-phone": j_pages_phone, "pages-fr": j_pages_fr,
    "pages-fr-phone": j_pages_fr_phone, "pages-translated": j_pages_translated,
    "pages-translated-phone": j_pages_translated_phone, "not-found": j_not_found, "docs-links": j_docs_links, "setup": j_setup, "login": j_login,
    "onboarding": j_onboarding, "session": j_session, "session-reload": j_session_reload,
    "new-session": j_new_session, "session-phone": j_session_phone, "queue-bounded": j_queue_bounded, "agent-phone": j_agent_phone, "palette": j_palette, "theme": j_theme,
    "setting-saved": j_setting_saved, "settings-nav": j_settings_nav, "files": j_files, "team": j_team, "nav": j_nav,
    "usage-filters": j_usage_filters, "usage-agents": j_usage_agents, "memory-review": j_memory_review, "webhook-secret": j_webhook_secret, "logs-search": j_logs_search, "turn-details": j_turn_details, "community": j_community, "guide-tools": j_guide_tools,
    "push-feed": j_push_feed, "share": j_share, "task-start": j_task_start, "verify": j_verify, "merge-gate": j_merge_gate, "rename-menu": j_rename_menu, "rename-refused": j_rename_refused, "rename-long": j_rename_long, "sign-out": j_sign_out, "project-style": j_project_style, "task-long-title": j_task_long_title,
    "usage-filters": j_usage_filters, "usage-agents": j_usage_agents, "memory-review": j_memory_review, "webhook-secret": j_webhook_secret, "logs-search": j_logs_search, "wake-word": j_wake_word, "turn-details": j_turn_details, "community": j_community, "guide-tools": j_guide_tools,
    "usage-filters": j_usage_filters, "usage-agents": j_usage_agents, "memory-review": j_memory_review, "webhook-secret": j_webhook_secret, "logs-search": j_logs_search, "voice-chip": j_voice_chip, "wake-word": j_wake_word, "turn-details": j_turn_details, "community": j_community, "guide-tools": j_guide_tools,
    "push-feed": j_push_feed, "share": j_share, "task-start": j_task_start, "verify": j_verify, "merge-gate": j_merge_gate, "rename-menu": j_rename_menu, "rename-refused": j_rename_refused, "rename-long": j_rename_long, "sign-out": j_sign_out,
    "browser-proxy": j_browser_proxy, "browser-profile-phone": j_browser_profile_phone, "pager-two-fingers": j_pager_two_fingers, "mcp-race": j_mcp_race, "terminal-password": j_terminal_password,
}


def shot(r: Run, pg, name: str) -> None:
    if r.shots:
        try:
            r.shots.mkdir(parents=True, exist_ok=True)
            pg.screenshot(path=str(r.shots / f"{name}.png"))
        except Exception:  # noqa: BLE001 - a screenshot never hides the failure
            pass


def main() -> int:
    ap = argparse.ArgumentParser(description="Click through the built interface on the mock backend.")
    ap.add_argument("--only", help="journeys to run, comma separated")
    ap.add_argument("--list", action="store_true", help="list the journeys")
    ap.add_argument("--shots", type=Path, help="folder for a screenshot of each failure")
    a = ap.parse_args()
    if a.list:
        for name, fn in JOURNEYS.items():
            print(f"{name:16} {(fn.__doc__ or '').strip()}")
        return 0
    names = [n.strip() for n in a.only.split(",")] if a.only else list(JOURNEYS)
    unknown = [n for n in names if n not in JOURNEYS]
    if unknown:
        print(f"unknown journey: {', '.join(unknown)} (see --list)", file=sys.stderr)
        return 2
    dist = Path(os.environ.get("MAXXING_E2E_DIST") or WEB / "dist")
    if not (dist / "index.html").exists():
        print(f"no built interface in {dist} (npm run build)", file=sys.stderr)
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is missing: run scripts/ui-check.sh, which brings it", file=sys.stderr)
        return 2
    NOT_FOUND.extend(not_found_titles())
    if not NOT_FOUND:
        print("the title of the not-found screen was not found in src/i18n (key error.notFound)", file=sys.stderr)
        return 2
    mock = Mock()
    failed = []
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(executable_path=chrome(), args=["--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"])
            except Exception as e:  # noqa: BLE001
                print(f"no browser to drive ({str(e).splitlines()[0][:160]}): set MAXXING_E2E_CHROME", file=sys.stderr)
                return 2
            r, t0 = Run(browser, mock, a.shots), time.time()
            for name in names:
                t, pages_before = time.time(), len(browser.contexts)
                try:
                    JOURNEYS[name](r)
                    print(f"  ok    {name:16} {time.time() - t:5.1f} s", flush=True)
                except Exception as e:  # noqa: BLE001 - a journey that breaks is a result, the others still run
                    msg = str(e) if isinstance(e, Failure) else f"{type(e).__name__}: {str(e).splitlines()[0][:260]}"
                    if r.errors and not isinstance(e, Failure):  # what the page itself reported says more
                        msg += "\n      " + "; ".join(dict.fromkeys(r.errors))
                    failed.append(name)
                    print(f"  FAIL  {name:16} {(JOURNEYS[name].__doc__ or '').strip()}\n      {msg}", flush=True)
                    for ctx in browser.contexts[pages_before:]:
                        for pg in ctx.pages:
                            shot(r, pg, name)
                for ctx in browser.contexts:
                    ctx.close()
            browser.close()
            print(f"{len(names) - len(failed)}/{len(names)} journeys passed in {time.time() - t0:.0f} s"
                  + (f" - failed: {', '.join(failed)}" if failed else ""))
    finally:
        mock.stop()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
