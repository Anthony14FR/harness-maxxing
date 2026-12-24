"""The Infra hosting panel on the web side: the settings form of a Docker app, the following of a job, the log view.
Real sources of web/src run by node with stand-in hooks (same method as test_web_forms.py)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"


def _node(tmp_path: Path, script: str):
    """Run `script` with `read(file)` (a source of web/src), `load(ctx, source)` and a JSON line printed by `out(value)`."""
    node = shutil.which("node")
    rolldown = WEB / "node_modules" / "rolldown" / "dist" / "experimental-index.mjs"
    if not node or not rolldown.exists():
        pytest.skip("node or the web dependencies are not installed")
    head = f"""
const ts = require({json.dumps(str(rolldown))})
const vm = require('node:vm')
const read = (f) => require('node:fs').readFileSync({json.dumps(str(WEB / "src"))} + '/' + f, 'utf8')
const load = (ctx, source) => vm.runInContext(ts.transformSync('x.tsx', source.replaceAll('export ', ''), {{ jsx: {{ runtime: 'classic' }} }}).code, ctx)
const out = (v) => console.log(JSON.stringify(v))
"""
    f = tmp_path / "t.cjs"
    f.write_text(head + script, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


# A tiny renderer: useState / useRef / useEffect with slots; the effects run after each render until nothing changes.
HOOKS = r"""
let cur
const React = {
  useRef: (c) => (cur.slots[cur.i++] ??= { current: c }),
  useState: (initial) => {
    const n = cur.i++, inst = cur
    inst.slots[n] ??= { v: initial }
    return [inst.slots[n].v, (v) => { if (!Object.is(v, inst.slots[n].v)) { inst.slots[n].v = v; inst.dirty = true } }]
  },
  useEffect: (fn, deps) => {
    const n = cur.i++, old = cur.slots[n]
    if (!old || !deps || deps.some((d, k) => !Object.is(d, old.deps[k]))) { cur.slots[n] = { deps }; cur.effects.push(fn) }
  },
  createElement: (tag, props, ...children) => ({ tag, props: props || {}, children: children.flat(Infinity) }),
}
// `els`: the stand-in DOM element given to every ref, by tag
function mount(component, makeProps, els = {}) {
  const inst = { slots: [], i: 0, effects: [], dirty: false }
  const index = (tree) => {
    const o = { all: [] }
    const walk = (n) => {
      if (!n || typeof n !== 'object' || !n.props) return
      if (n.props.ref && els[n.tag]) n.props.ref.current = els[n.tag]
      o[n.props['data-testid'] ?? n.tag] = n
      o.all.push(n)
      n.children.forEach(walk)
    }
    walk(tree)
    return o
  }
  return {
    flush() {
      let nodes
      for (let k = 0; k < 20; k++) {
        cur = inst; inst.i = 0; inst.dirty = false; inst.effects = []
        nodes = index(component(makeProps()))
        inst.effects.forEach((f) => f())
        if (!inst.dirty) break
      }
      return nodes
    },
  }
}
"""

SETTINGS = HOOKS + r"""
let env = { name: 'blog', env: [{ key: 'LANGUAGE', value: 'en' }, { key: 'THEME', value: 'light' }], secrets: [] }, updated = 1, sent = []
let lastSave
const ctx = vm.createContext({
  React, useT: () => (x) => x, errorMessage: (e) => e.message,
  useAppEnv: () => ({ data: env, error: null, dataUpdatedAt: updated }),
  useAppEnvSave: () => ({ isPending: false, mutate: (b, o) => { sent.push(b.env); lastSave = o } }),
  JobView: 'JobView', Input: 'Input', Button: 'Button', X: 'X',
})
load(ctx, read('features/infra/AppPanel.tsx').match(/function Settings\([\s\S]*?\n\}\n/)[0])
const page = mount(ctx.Settings, () => ({ name: 'blog' }))
const values = (n) => n.all.filter((x) => x.tag === 'Input').map((x) => x.props.value)
const typeIn = (n, k, v) => n.all.filter((x) => x.tag === 'Input')[k].props.onChange({ target: { value: v } })
const saveBtn = (n) => n.all.find((x) => x.tag === 'Button' && x.props.loading !== undefined)
"""


def test_the_settings_draft_survives_the_job_and_is_replaced_by_the_fresh_values(tmp_path):
    out = _node(tmp_path, SETTINGS + r"""
let n = page.flush()
typeIn(n, 1, 'fr') // LANGUAGE -> fr (inputs: key, value, key, value)
n = page.flush()
saveBtn(n).props.onClick()
lastSave.onSuccess({ job: 'j1' })
n = page.flush()
const whileRunning = { values: values(n), disabled: saveBtn(n).props.disabled, job: !!n.JobView }
// the job ends well; the values are not read again yet
n.JobView.props.onDone?.({ status: 'done' })
n = page.flush()
const beforeFresh = { values: values(n), disabled: saveBtn(n).props.disabled }
// the fresh values arrive
env = { ...env, env: [{ key: 'LANGUAGE', value: 'fr' }, { key: 'THEME', value: 'light' }] }; updated = Date.now() + 10
n = page.flush()
const afterFresh = { values: values(n), button: !!saveBtn(n) }
typeIn(n, 3, 'dark')
n = page.flush()
saveBtn(n).props.onClick()
out({ whileRunning, beforeFresh, afterFresh, sent })
""")
    assert out["whileRunning"]["values"] == ["LANGUAGE", "fr", "THEME", "light"], "the draft was replaced by the old values"
    assert out["whileRunning"]["disabled"] is True, "a second save starts while the job runs"
    assert out["beforeFresh"]["values"] == ["LANGUAGE", "fr", "THEME", "light"]
    assert out["beforeFresh"]["disabled"] is True, "a second save starts before the values are up to date"
    assert out["afterFresh"] == {"values": ["LANGUAGE", "fr", "THEME", "light"], "button": False}
    assert out["sent"] == [{"LANGUAGE": "fr", "THEME": "light"}, {"LANGUAGE": "fr", "THEME": "dark"}], "the second save lost the first change"


def test_the_settings_draft_is_kept_when_the_job_fails(tmp_path):
    out = _node(tmp_path, SETTINGS + r"""
let n = page.flush()
typeIn(n, 1, 'fr')
n = page.flush()
saveBtn(n).props.onClick()
lastSave.onSuccess({ job: 'j1' })
n = page.flush()
n.JobView.props.onDone?.({ status: 'failed' })
n = page.flush()
out({ values: values(n), disabled: saveBtn(n).props.disabled, button: !!saveBtn(n) })
""")
    assert out["values"] == ["LANGUAGE", "fr", "THEME", "light"], "the draft is lost after a failure"
    assert out["button"] is True and not out["disabled"], "the user cannot try again"
