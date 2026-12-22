"""Edge cases of browser-side helpers (stored drafts, time zone, translations, sheet gestures), run by Node on their
TypeScript source (skipped without a Node that strips types)."""
from __future__ import annotations

import json
import os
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
