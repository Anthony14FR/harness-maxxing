"""index.html: the entry script of the app fails to load (an update removed it, the network dropped)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

INDEX = Path(__file__).resolve().parents[2] / "web" / "index.html"

HARNESS = r"""
const fs = require('fs'), vm = require('vm')
const html = fs.readFileSync(process.argv[2], 'utf8')
const src = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).find((s) => s.includes('mx-boot-reload'))
function run(lang, store, failing, app) {
  const log = { reloads: 0, removed: [], mounted: [], listeners: [], ready: [], dataBoot: 'load' }
  const el = (tag) => ({ tag, style: {}, children: [], appendChild(c) { this.children.push(c) }, set textContent(v) { this.text = v } })
  const root = el('div')
  const doc = {
    documentElement: { lang, classList: { contains: () => false }, removeAttribute: () => { log.dataBoot = null } },
    readyState: 'complete', addEventListener: (type, fn) => log.ready.push([type, fn]),
    body: root, createElement: el,
    getElementById: (id) => (id === 'root' ? { firstChild: app || null, appendChild: (c) => log.mounted.push(c) } : { remove: () => log.removed.push(id) }),
  }
  const win = {
    document: doc, navigator: { language: 'en-US' }, Date,
    sessionStorage: failing ? { getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') } } : { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v } },
    location: { reload: () => { log.reloads++ } },
    addEventListener: (type, fn, capture) => log.listeners.push({ type, fn, capture }),
  }
  vm.runInNewContext(src, { ...win, window: win })
  const l = log.listeners[0]
  const fire = (target) => l.fn({ target })
  return { log, l, fire, doc }
}
const script = { tagName: 'SCRIPT', type: 'module' }
const out = {}
{ // first failure: one quiet reload, the next within the minute: the message, no more reload
  const store = {}, a = run('en', store)
  out.capture = a.l.type === 'error' && a.l.capture === true
  a.fire({ tagName: 'IMG', type: '' }); a.fire({ tagName: 'SCRIPT', type: '' })
  out.ignored = [a.log.reloads, a.log.mounted.length]
  a.fire(script); out.first = [a.log.reloads, a.log.mounted.length]
  const b = run('fr', store); b.fire(script)
  out.second = [b.log.reloads, b.log.mounted.length, b.log.removed, b.log.dataBoot]
  const box = b.log.mounted[0]
  out.fr = [box.children[0].text, box.children[1].text]
  box.children[1].onclick(); out.retry = b.log.reloads
}
{ // no usable storage: no loop, the message at once
  const c = run('ja', {}, true); c.fire(script); out.nostore = [c.log.reloads, c.log.mounted.length]
}
{ // the app runs: another module script that fails is not the entry
  const e = run('en', {}, false, {}); e.fire(script); out.running = [e.log.reloads, e.log.mounted.length]
}
{ // the page is still being read: the message waits for it
  const f = run('en', { 'mx-boot-reload': String(Date.now()) }); f.doc.readyState = 'loading'; f.fire(script)
  out.loading = [f.log.mounted.length, f.log.ready[0][0]]
  f.log.ready[0][1](); out.loading.push(f.log.mounted.length)
}
out.texts = {}
for (const lang of ['en', 'fr', 'es', 'de', 'zh', 'ja', 'it']) {
  const d = run(lang, { 'mx-boot-reload': String(Date.now()) }); d.fire(script)
  const box = d.log.mounted[0]; out.texts[lang] = [box.children[0].text, box.children[1].text]
}
console.log(JSON.stringify(out))
"""


def test_a_failing_entry_script_reloads_once_then_shows_a_retry_button(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    (tmp_path / "h.cjs").write_text(HARNESS, encoding="utf-8")
    r = subprocess.run([node, "h.cjs", str(INDEX)], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["capture"] is True  # a script's load error does not bubble: only the capture phase sees it
    assert out["ignored"] == [0, 0]
    assert out["first"] == [1, 0]
    assert out["second"] == [0, 1, ["mxl", "mxb"], None]
    assert out["fr"][1] == "Réessayer" and out["retry"] == 1
    assert out["nostore"] == [0, 1]
    assert out["running"] == [0, 0]
    assert out["loading"] == [0, "DOMContentLoaded", 1]
    t = out["texts"]
    assert len({tuple(v) for v in t.values()}) == 6 and t["it"] == t["en"]  # six languages, English for the rest
    assert t["zh"][1] == "重试" and t["ja"][1] == "再試行" and t["de"][1] == "Erneut versuchen" and t["es"][1] == "Reintentar"


def test_the_failure_script_is_read_before_the_entry_script():
    html = INDEX.read_text(encoding="utf-8")
    assert html.index("mx-boot-reload") < html.index("</head>")  # the build moves the entry script to the end of the head


def test_the_failure_script_is_allowed_by_the_page_policy():
    import base64
    import hashlib

    from maxxing import app

    script = next(s for s in app._INLINE_SCRIPT.findall(INDEX.read_bytes()) if b"mx-boot-reload" in s)
    assert f"'sha256-{base64.b64encode(hashlib.sha256(script).digest()).decode()}'" in app._app_csp(INDEX)
