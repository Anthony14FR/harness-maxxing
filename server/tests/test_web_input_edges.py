"""Edge cases of browser-side helpers (stored drafts, time zone, translations, sheet gestures), run by Node on their
TypeScript source (skipped without a Node that strips types)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web" / "src"


def _run(tmp_path: Path, source: Path, script: str, prelude: str = "", env: dict | None = None,
         swap: dict | None = None):
    """Import `source` as `m` after `prelude` (browser globals) and print JSON.stringify of `script`'s value."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    text = source.read_text(encoding="utf-8")
    for old, new in (swap or {}).items():
        assert old in text, old
        text = text.replace(old, new)
    (tmp_path / "mod.ts").write_text(text, encoding="utf-8")
    (tmp_path / "pre.mjs").write_text(prelude, encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        "import './pre.mjs'\nconst m = await import('./mod.ts')\n"
        f"console.log(JSON.stringify(await (async () => {{ {script} }})()))\nprocess.exit(0)\n", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60, env={**os.environ, **(env or {})})
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# ------------------------------------------------------------------ mail: the copy of the message being written

LOCAL_DRAFT = WEB / "features" / "mail" / "localDraft.ts"

# localStorage with a quota, and an IndexedDB keeping its values in a Map (`globalThis.idb`)
BROWSER = """
class LS { constructor() { this.m = new Map(); this.q = 1e9 }
  get length() { return this.m.size } key(i) { return [...this.m.keys()][i] ?? null }
  getItem(k) { return this.m.has(k) ? this.m.get(k) : null } removeItem(k) { this.m.delete(k) }
  setItem(k, v) { if (k.length + String(v).length > this.q) { const e = new Error('full'); e.name = 'QuotaExceededError'; throw e }
    this.m.set(k, String(v)) } }
globalThis.localStorage = new LS()
globalThis.window = { setInterval: () => 0, clearInterval() {}, addEventListener() {}, removeEventListener() {} }
globalThis.document = { addEventListener() {} }
const idb = globalThis.idb = new Map()
const later = (f) => setTimeout(f, 0)
globalThis.indexedDB = { open() { const r = {}; later(() => {
  r.result = { createObjectStore() {}, close() {}, transaction() {
    const tx = {}, done = () => later(() => tx.oncomplete && tx.oncomplete())
    const req = (v) => { const q = {}; later(() => { q.result = v(); q.onsuccess && q.onsuccess(); done() }); return q }
    tx.objectStore = () => ({ put(v, k) { idb.set(k, v); done() }, delete(k) { idb.delete(k); done() },
      get(k) { return req(() => idb.get(k)) }, getAllKeys() { return req(() => [...idb.keys()]) } })
    return tx } }
  r.onsuccess() }); return r } }
"""
BASE = "{ mode: 'new', acc: 'a1', to: ['x@y.z'], cc: [], bcc: [], subject: 's', text: 'hello', showCc: false, kept: [] }"


def test_the_files_of_a_message_whose_copy_is_lost_do_not_stay(tmp_path):
    out = _run(tmp_path, LOCAL_DRAFT, f"""const base = {BASE}, wait = () => new Promise((s) => setTimeout(s, 30))
      await m.saveFiles('s4', [new File(['x'], 'a.txt')]); m.saveCompose('s4', base)
      localStorage.q = 100; m.saveCompose('s4', {{ ...base, text: 'x'.repeat(500) }}); localStorage.q = 1e9
      await wait()
      const afterFull = [localStorage.getItem('mx-mail-compose:s4'), idb.has('compose:s4')]
      idb.set('compose:orphan', [new File(['y'], 'b.txt')])        // left by an older build: no copy, no dialog
      await m.saveFiles('kept', [new File(['z'], 'c.txt')]); m.saveCompose('kept', base)
      m.loadCompose(['a1']); await wait()
      return [...afterFull, [...idb.keys()].sort()]""", prelude=BROWSER)
    assert out == [None, False, ["compose:kept"]]


def test_a_copy_dated_in_the_future_neither_hides_the_newest_one_nor_stays(tmp_path):
    out = _run(tmp_path, LOCAL_DRAFT, f"""const base = {BASE}
      localStorage.setItem('mx-mail-compose:fut', JSON.stringify({{ ...base, text: 'old', at: Date.now() + 3600e3 }}))
      m.saveCompose('new', {{ ...base, text: 'written now' }})
      return [m.loadCompose(['a1'])?.text, localStorage.getItem('mx-mail-compose:fut')]""", prelude=BROWSER)
    assert out == ["written now", None]


# ------------------------------------------------------------------ the browser's time zone


@pytest.mark.parametrize("tz,zone", [("GMT", "UTC"), ("Asia/Calcutta", "Asia/Kolkata"), ("Europe/Paris", "Europe/Paris")])
def test_the_browser_zone_is_always_a_zone_name(tmp_path, tz, zone):
    assert _run(tmp_path, WEB / "lib" / "timezones.ts", "return m.browserTimezone()", env={"TZ": tz}) == zone


# ------------------------------------------------------------------ translations


def test_a_value_inserted_in_a_translation_is_never_replaced_again(tmp_path):
    shutil.copy(WEB / "i18n" / "groups.ts", tmp_path / "groups.ts")
    swap = {
        "import { useCallback, useSyncExternalStore } from 'react'":
            "const useCallback = (f: any) => f, useSyncExternalStore = () => 0",
        "import { loaders } from 'virtual:i18n-loaders'": "const loaders: any = (globalThis as any).loaders",
        "import { useUI } from '@/stores/ui'":
            "const useUI: any = Object.assign(() => 'en', { getState: () => ({ language: 'en' }) })",
        "from './groups'": "from './groups.ts'",
    }
    prelude = """globalThis.loaders = { en: { core: async () => ({ default: {
      'pr.title': 'Review #{n}: {title} on {base}', 'mail.title': '{name} ({count})' } }) } }"""
    out = _run(tmp_path, WEB / "i18n" / "index.ts", """await m.loadLanguage('en')
      return [m.translate('en', 'pr.title', { n: 12, title: 'Harden {base} parser, see {sha}', base: 'beta', sha: 'dead' }),
              m.translate('en', 'mail.title', { name: 'Bot {count}', count: 3 }),
              m.translate('en', 'mail.title', { name: 'toString' })]""", prelude=prelude, swap=swap)
    assert out == ["Review #12: Harden {base} parser, see {sha} on beta", "Bot {count} (3)", "toString ({count})"]


@pytest.mark.parametrize("first,second", [("fr", "en"), ("en", "fr")])
def test_a_third_language_keeps_the_previous_one_while_it_loads_and_english_after_a_failure(tmp_path, first, second):
    # the language on screen stays during the download (not the first one ever loaded); after a failure, English does
    shutil.copy(WEB / "i18n" / "groups.ts", tmp_path / "groups.ts")
    swap = {
        "import { useCallback, useSyncExternalStore } from 'react'":
            "const useCallback = (f: any) => f, useSyncExternalStore = () => 0",
        "import { loaders } from 'virtual:i18n-loaders'": "const loaders: any = (globalThis as any).loaders",
        "import { useUI } from '@/stores/ui'":
            "const useUI: any = Object.assign(() => 'en', { getState: () => ({ language: 'en' }) })",
        "from './groups'": "from './groups.ts'",
    }
    prelude = """const dict = (l, k) => async () => ({ default: { [k]: l } })
    globalThis.release = {}
    globalThis.loaders = { fr: { core: dict('fr', 'core.x'), devices: dict('fr', 'devices.x') },
      en: { core: dict('en', 'core.x'), devices: dict('en', 'devices.x') },
      zh: { core: dict('zh', 'core.x'), devices: () => new Promise((ok, no) => { globalThis.release.fail = no }) } }"""
    out = _run(tmp_path, WEB / "i18n" / "index.ts", f"""const wait = () => new Promise((s) => setTimeout(s, 5))
      for (const l of ['{first}', '{second}']) {{ m.translate(l, 'devices.x'); m.translate(l, 'core.x'); await wait(); m.translate(l, 'devices.x'); m.translate(l, 'core.x') }}
      const during = [m.translate('zh', 'devices.x'), m.translate('zh', 'core.x')]
      await wait(); globalThis.release.fail(new Error('offline')); await wait()
      return [during, m.translate('zh', 'devices.x'), m.translate('zh', 'core.x')]""", prelude=prelude, swap=swap)
    # during the download of zh: the language shown just before; after the failure of its group: English
    assert out == [[second, second], "en", "zh"]


def test_a_screen_look_that_fails_after_the_call_ended_says_nothing(tmp_path):
    swap = {
        "import { useQuery } from '@tanstack/react-query'": "const useQuery: any = () => null",
        "import { api, errorMessage } from '@/lib/api'":
            "const api: any = { post: () => (globalThis as any).next() }, errorMessage = (e: any) => String(e)",
    }
    prelude = "globalThis.window = globalThis"
    out = _run(tmp_path, WEB / "features" / "voice" / "call" / "screen.ts", """const wait = () => new Promise((s) => setTimeout(s, 20))
      const run = async (hangUp) => {
        const said = []; let stop, fail
        const pend = new Promise((_, no) => { fail = no })
        let n = 0
        globalThis.next = () => (++n <= 2 ? Promise.reject(new Error('down')) : pend)
        stop = m.feedScreen('s', 'd', () => {}, (x) => said.push(x))
        // two failures (5 s back-off each) then the third look is out: shorten the wait by firing the timers
        const real = globalThis.setTimeout; globalThis.setTimeout = (f) => real(f, 0)
        while (n < 3) await wait()
        if (hangUp) stop()
        fail(new Error('late')); await wait(); stop(); globalThis.setTimeout = real
        return said.length
      }
      return [await run(true), await run(false)]""", prelude=prelude, swap=swap)
    assert out == [0, 1]   # hung up: no alert of the old call; still on the call: the third failure is said


def test_a_reply_audio_error_is_worded_when_it_happens_not_when_the_call_started(tmp_path):
    # the dictionary of the voice mode may arrive after the call started: the text is read at the error
    swap = {
        "import { callTurn, endCall, type TurnLine } from './api'": "const callTurn: any = null, endCall: any = null\ntype TurnLine = any",
        "import { startCapture, toWav, type Capture } from './capture'": "const startCapture: any = null, toWav: any = null\ntype Capture = any",
        # Node only strips types: the parameter properties of the constructor are written out
        "    private call: string,\n    private language: string,\n    private silenceMs: number,\n    private brain: Brain,\n"
        "    private ev: VoiceEvents,\n    private speechError: () => string,\n":
            "    call: string, language: string, silenceMs: number, brain: Brain, ev: VoiceEvents, speechError: () => string,\n",
        "  ) {\n    this.audio.onended": "  ) {\n    Object.assign(this, { call, language, silenceMs, brain, ev, speechError })\n    this.audio.onended",
    }
    prelude = "globalThis.Audio = class { play() { return Promise.resolve() } pause() {} removeAttribute() {} }"
    out = _run(tmp_path, WEB / "features" / "voice" / "call" / "local.ts", """
      let text = ''; const errors = []
      const ev = { phase() {}, caption() {}, error: (x) => errors.push(x), ended() {}, level() {} }
      const v = new m.LocalVoice('c', 'en', 1800, {}, ev, () => text)
      text = 'speech could not play'         // the dictionary arrived after the start of the call
      v.playing = true; v.audio.src = '/api/voice/reply-audio/1'
      v.audio.onerror()
      return errors""", prelude=prelude, swap=swap)
    assert out == ["speech could not play"]


def test_a_work_microsoft_mailbox_is_not_told_a_password_is_impossible_next_to_the_password_choice(tmp_path):
    out = _run(tmp_path, WEB / "features" / "mail" / "microsoftHints.ts", """
      const h = (personal, editing, again = false, byPassword = false) => m.microsoftHints({ personal, editing, again, byPassword })
      return { newWork: h(false, false), newPersonal: h(true, false), editWork: h(false, true),
               editPersonal: h(true, true), signedAgain: h(true, true, true), workByPassword: h(false, false, false, true) }""")
    assert out == {
        "newWork": {"desc": False, "passwordNote": True},          # the reserve sits with the password choice
        "newPersonal": {"desc": True, "passwordNote": False},      # "no longer accepts a password" is true here
        "editWork": {"desc": False, "passwordNote": False},
        "editPersonal": {"desc": True, "passwordNote": False},
        "signedAgain": {"desc": False, "passwordNote": False},
        "workByPassword": {"desc": False, "passwordNote": False},  # the note of the password form shows instead
    }


# ------------------------------------------------------------------ sheets and drawers closed by a swipe

GESTURE = """
let now = 0
globalThis.performance = { now: () => now }
globalThis.HTMLElement = class {}
globalThis.HTMLInputElement = class {}
globalThis.getComputedStyle = () => ({ overflowY: 'visible' })
globalThis.MutationObserver = class { observe() {} disconnect() {} }
globalThis.document = { activeElement: null }
Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true })
globalThis.setNow = (t) => { now = t }
"""
REACT = "const React: any = { useRef: (v: any) => ({ current: v }), useCallback: (f: any) => f }"


@pytest.mark.parametrize("kind", ["sheet", "drawer"])
def test_a_finger_held_still_before_it_lifts_is_no_flick(tmp_path, kind):
    if kind == "sheet":
        source, swap = WEB / "components" / "ui" / "sheet-drag.ts", {
            "import * as React from 'react'": REACT,
            "import { isCompact } from '@/stores/media'": "const isCompact = () => true"}
        hook, axis, start, step = "m.useSheetDrag(() => (closed = true), () => true)", "y", 100, 25
    else:
        text = (WEB / "components" / "ui" / "drawer.tsx").read_text(encoding="utf-8")
        body = text[text.index("function useSwipeClose("):]
        body = body[:body.index("\n}\n") + 3]
        source = tmp_path / "drawer-swipe.ts"
        source.write_text(f"{REACT}\nconst NO_DRAG = 'input'\ntype Side = 'left' | 'right'\nexport {body}", encoding="utf-8")
        swap = {}
        hook, axis, start, step = "m.useSwipeClose('left', () => (closed = true), { current: null })", "x", 300, -20
    out = _run(tmp_path, source, f"""
      const run = (pause) => {{
        const h = {{}}, target = {{ closest: () => null, parentElement: null }}
        const node = {{ style: {{}}, offsetHeight: 600, offsetWidth: 320, isConnected: true, parentElement: null,
          getAttribute: () => 'open', addEventListener: (k, f) => (h[k] = f), removeEventListener() {{}} }}
        let closed = false
        {hook}(node)
        const ev = (p) => ({{ target, touches: [{{ clientX: '{axis}' === 'x' ? p : 100, clientY: '{axis}' === 'y' ? p : 100 }}],
          preventDefault() {{}} }})
        setNow(0); h.touchstart(ev({start}))
        for (let i = 1; i <= 5; i++) {{ setNow(i * 10); h.touchmove(ev({start} + i * {step})) }}
        setNow(50 + pause); h.touchend({{}})
        return closed
      }}
      return [run(0), run(110)]""", prelude=GESTURE, swap=swap)
    assert out == [True, False]   # a flick closes; the same move then a still finger springs back


# ------------------------------------------------------------------ interface preferences kept in the browser (mx-ui)

UI_SWAP = {
    "import { create } from 'zustand'": "const create: any = () => (s: any) => s",
    "import { persist } from 'zustand/middleware'": "const persist: any = (init: any, opts: any) => ({ init, opts })",
    "import { LANGUAGE_IDS, type Language } from '@/lib/types'":
        "const LANGUAGE_IDS = ['en', 'fr', 'de'] as const\ntype Language = any",
    "import { applyFavicon } from '@/lib/accent'": "const applyFavicon: any = () => {}",
    "from '@/lib/fonts'": "from './fonts.ts'",
    "import { applyThemeCss, isThemeFile, type InstalledTheme, type ThemeLook, themeLook, uiBuild } from '@/lib/themes'":
        "const applyThemeCss: any = () => {}, isThemeFile = (x: any) => typeof x === 'string', themeLook: any = () => null,"
        " uiBuild = () => 'b'\ntype InstalledTheme = any\ntype ThemeLook = any",
}


def test_damaged_interface_preferences_fall_back_to_the_defaults(tmp_path):
    # mx-ui hand-edited, or written by another version: no unknown theme, density, language, font or mode kept as is
    shutil.copy(WEB / "lib" / "fonts.ts", tmp_path / "fonts.ts")
    out = _run(tmp_path, WEB / "stores" / "ui.ts", """const { init, opts } = m.useUI
      const current = init(() => {}, () => ({}))
      const bad = opts.merge({ theme: 'blue', density: 'huge', language: 'xx', font: 'constructor', monoFont: 'toString',
        notifyDone: 'yes', feedPanel: 1, customTheme: { id: 'neon', css: '', mode: 'blue' } }, current)
      const good = opts.merge({ theme: 'light', density: 'compact', language: 'fr', font: 'geist', notifyDone: true }, current)
      return [bad.theme, bad.density, bad.language === current.language, bad.font, bad.monoFont, bad.notifyDone,
              bad.feedPanel === current.feedPanel, bad.customTheme.mode,
              good.theme, good.density, good.language, good.font, good.notifyDone]""",
               swap=UI_SWAP)
    assert out == ["dark", "comfortable", True, "inter", "system", False, True, None,
                   "light", "compact", "fr", "geist", True]


# ------------------------------------------------------------------ pinch zoom: a new pair of fingers, a cancelled drag

def _zoom(tmp_path, body):
    prelude = GESTURE + """
globalThis.cancelAnimationFrame = () => {}
globalThis.requestAnimationFrame = () => 1
"""
    swap = {"import * as React from 'react'":
            "const React: any = { useRef: (v: any) => ({ current: v }), useEffect: (f: any) => f() }"}
    setup = """
      const h = {}
      const el = { setAttribute() {}, removeAttribute() {}, addEventListener: (k, f) => (h[k] = f), removeEventListener() {} }
      const log = { repair: [], panEnd: [] }
      m.useTouchZoom({ current: el }, {
        pinchStart: () => {}, pinch: () => {}, pinchEnd: () => {}, pinchRepair: (mid) => log.repair.push(mid.x),
        pan: () => true, panEnd: (vx, vy) => log.panEnd.push([vx, vy]),
      })
      const t = (id, x) => ({ identifier: id, clientX: x, clientY: 0 })
      const ev = (type, ...touches) => ({ type, touches, cancelable: true, preventDefault() {} })
"""
    return _run(tmp_path, WEB / "lib" / "touch-zoom.ts", setup + body, prelude=prelude, swap=swap)


def test_a_new_pair_of_fingers_is_the_new_anchor_of_the_zoom(tmp_path):
    out = _zoom(tmp_path, """
      h.touchstart(ev('touchstart', t(1, 170)))
      h.touchstart(ev('touchstart', t(1, 170), t(2, 220)))
      h.touchmove(ev('touchmove', t(1, 80), t(2, 310)))
      h.touchstart(ev('touchstart', t(1, 80), t(2, 310), t(3, 30)))
      h.touchend(ev('touchend', t(1, 80), t(3, 30)))
      return log""")
    assert out["repair"] == [55]                          # the midpoint of the pair (80, 30)


def test_a_drag_cancelled_by_the_system_throws_nothing(tmp_path):
    out = _zoom(tmp_path, """
      for (const [at, end] of [[1000, 'touchcancel'], [2000, 'touchend']]) {
        setNow(at); h.touchstart(ev('touchstart', t(4, 200)))
        setNow(at + 10); h.touchmove(ev('touchmove', t(4, 150)))
        setNow(at + 20); h.touchmove(ev('touchmove', t(4, 100)))
        setNow(at + 30); h.touchend(ev(end))
      }
      return log""")
    assert out["panEnd"][0] == [0, 0]                     # cancelled: no launch
    assert out["panEnd"][1][0] < -1                       # released by the finger: still thrown


def test_the_queue_card_of_the_composer_is_a_bounded_scrollable_list():
    text = (WEB / "pages" / "sessions" / "Composer.tsx").read_text(encoding="utf-8")
    ol = re.search(r'<ol className="([^"]*)">\s*\{queuedShown', text)
    assert ol, "queue list not found"
    classes = ol[1]
    assert "overflow-y-auto" in classes and "--vvh" in classes and "max-h-[" in classes   # bounded by the visible screen, scrolls


def test_a_long_pseudo_in_the_profile_preview_shrinks_instead_of_pushing_the_avatar_out():
    text = (WEB / "pages" / "settings" / "sections" / "Profile.tsx").read_text(encoding="utf-8")
    grid = text[text.index("{t('profile.previewText')}") - 400:text.index("<Avatar profile={preview}")]
    assert 'grid min-w-0 justify-items-end' in grid               # the column can shrink below its longest word
    assert grid.count("[overflow-wrap:anywhere]") == 2            # the bubble and the name break inside a 32-letter word
    assert '<span className="shrink-0">' in grid                  # the avatar keeps its size


def test_a_photo_upload_ending_does_not_bring_the_old_pseudo_back():
    text = (WEB / "pages" / "settings" / "sections" / "Profile.tsx").read_text(encoding="utf-8")
    assert "}, [p])" not in text                                  # the whole profile refreshes with the photo
    assert "[savedName])" in text and "[savedEmoji])" in text
