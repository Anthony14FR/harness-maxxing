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


def test_what_is_typed_while_the_job_runs_is_kept(tmp_path):
    out = _node(tmp_path, SETTINGS + r"""
let n = page.flush()
typeIn(n, 1, 'fr')
n = page.flush()
saveBtn(n).props.onClick()
lastSave.onSuccess({ job: 'j1' })
n = page.flush()
typeIn(n, 3, 'dark')
n = page.flush()
n.JobView.props.onDone({ status: 'done' })
env = { ...env, env: [{ key: 'LANGUAGE', value: 'fr' }, { key: 'THEME', value: 'light' }] }; updated = Date.now() + 10
n = page.flush()
out({ values: values(n), disabled: saveBtn(n)?.props.disabled })
""")
    assert out == {"values": ["LANGUAGE", "fr", "THEME", "dark"], "disabled": False}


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


JOBVIEW = HOOKS + r"""
class ApiError extends Error { constructor(status) { super('e' + status); this.name = 'ApiError'; this.status = status } }
const isApiError = (e) => e instanceof ApiError
let job, error, invalidated = [], closed = 0, done = []
const ctx = vm.createContext({
  React, isApiError, useT: () => (x) => x, errorMessage: (e) => e.message, cn: (...a) => a.filter(Boolean).join(' '),
  useQueryClient: () => ({ invalidateQueries: (q) => invalidated.push([q.queryKey, !q.predicate || q.predicate({ queryKey: ['infra', 'job', 'j1'] }), !q.predicate || q.predicate({ queryKey: ['infra', 'hosting'] })]) }),
  useInfraJob: () => ({ data: job, error }),
  Button: 'Button', Spinner: 'Spinner', CheckCircle2: 'CheckCircle2', CircleAlert: 'CircleAlert', X: 'X',
})
const hosting = read('lib/queries/infraHosting.ts')
load(ctx, hosting.match(/export const jobIsGone = .*\n/)[0])
load(ctx, read('features/infra/JobView.tsx').match(/function JobView\([\s\S]*?\n\}\n/)[0])
const view = (els) => mount(ctx.JobView, () => ({ id: 'j1', onClose: () => closed++, onDone: (j) => done.push(j.status) }), els)
"""


def test_a_job_the_server_forgot_ends_the_following_and_can_be_closed(tmp_path):
    out = _node(tmp_path, JOBVIEW + r"""
const show = (n) => ({ status: n['infra-job'].props['data-status'], spinner: !!n.Spinner, text: n.all.filter((x) => x.tag === 'span').map((x) => x.children[0]), close: n.all.find((x) => x.props['aria-label'] === 'common.close')?.props.onClick === undefined ? false : true })
// nothing known yet, then a 404
error = new ApiError(404)
let n = view().flush()
const direct = show(n)
// a running state is cached, then a 404
job = { id: 'j1', status: 'running', title: 'Backup', log: [] }
n = view().flush()
const cached = show(n)
const refreshed = [...invalidated]
// a result already read stays, also once the server dropped the job
job = { ...job, status: 'done' }
n = view().flush()
out({ direct, cached, invalidated: refreshed, ended: show(n).status })
""")
    for k in ("direct", "cached"):
        assert out[k]["spinner"] is False, f"{k}: still shown as running"
        assert out[k]["text"][-1] == "infra.job.gone", f"{k}: no 'result unavailable' text"
        assert out[k]["close"] is True, f"{k}: the panel cannot be closed"
    assert out["ended"] == "done"
    # the lists, never the job itself: asked again, its 404 would start the refresh over without an end
    assert out["invalidated"] == [[["infra"], False, True]] * 2


def test_a_passing_error_keeps_the_job_followed(tmp_path):
    out = _node(tmp_path, JOBVIEW + r"""
job = { id: 'j1', status: 'running', title: 'Backup', log: [] }
const seen = []
for (const e of [new TypeError('Failed to fetch'), new ApiError(502)]) {
  error = e
  const n = view().flush()
  seen.push({ status: n['infra-job'].props['data-status'], spinner: !!n.Spinner })
}
out({ seen, invalidated })
""")
    assert out["seen"] == [{"status": "running", "spinner": True}] * 2
    assert out["invalidated"] == []


def test_the_polling_of_a_job_stops_on_404_only(tmp_path):
    out = _node(tmp_path, HOOKS + r"""
class ApiError extends Error { constructor(status) { super('e' + status); this.name = 'ApiError'; this.status = status } }
const ctx = vm.createContext({ isApiError: (e) => e instanceof ApiError, useQuery: (o) => o, api: {}, seg: (x) => x })
const src = read('lib/queries/infraHosting.ts')
load(ctx, src.match(/export const jobIsGone = .*\n/)[0] + src.match(/export function useInfraJob[\s\S]*?\n\}\n/)[0])
const o = ctx.useInfraJob('j1')
const q = (data, error) => ({ state: { data, error } })
const running = { status: 'running' }
out({
  gone: o.refetchInterval(q(undefined, new ApiError(404))), goneCached: o.refetchInterval(q(running, new ApiError(404))),
  net: o.refetchInterval(q(running, new TypeError('x'))), s5: o.refetchInterval(q(undefined, new ApiError(503))), ok: o.refetchInterval(q(running, null)),
  done: o.refetchInterval(q({ status: 'done' }, null)),
  retry404: o.retry(0, new ApiError(404)), retryNet: o.retry(0, new TypeError('x')),
})
""")
    assert out["gone"] is False and out["goneCached"] is False, "a 404 keeps the polling going"
    assert out["net"] == 1000 and out["s5"] == 1000 and out["ok"] == 1000, "a passing error stops the following"
    assert out["done"] is False
    assert out["retry404"] is False and out["retryNet"] is True


def test_the_log_keeps_its_end_in_view_only_for_a_reader_who_was_at_the_bottom(tmp_path):
    out = _node(tmp_path, JOBVIEW + r"""
// a stand-in <pre>: scrollTop is clamped like in a browser
const pre = { scrollHeight: 4000, clientHeight: 100, _top: 0 }
Object.defineProperty(pre, 'scrollTop', { get() { return this._top }, set(v) { this._top = Math.max(0, Math.min(v, this.scrollHeight - this.clientHeight)) } })
const lines = (from, text) => Array.from({ length: 400 }, (_, i) => text + (from + i))
const page = view({ pre })
const scroll = () => page.flush().all.find((x) => x.tag === 'pre').props.onScroll?.({ currentTarget: pre })
job = { id: 'j1', status: 'running', title: 'Backup', log: lines(0, 'a') }
page.flush(); scroll()
// the same number of lines (400) but longer: the new content is laid out, the reader was at the bottom
pre.scrollHeight = 11000
job = { ...job, log: lines(100, 'a very long message that fills several visual lines ') }
page.flush(); scroll()
const followed = { top: pre.scrollTop, bottom: pre.scrollHeight - pre.clientHeight }
// the reader scrolls up, then more content arrives (one more line, then the same count again)
pre.scrollTop = 500; scroll()
pre.scrollHeight = 12000
job = { ...job, log: [...job.log, 'one more'] }
page.flush()
const afterMore = pre.scrollTop
pre.scrollHeight = 15000
job = { ...job, log: lines(300, 'changed ') }
page.flush()
out({ followed, afterMore, afterSame: pre.scrollTop })
""")
    assert out["followed"]["top"] == out["followed"]["bottom"], "the end of the log left the screen"
    assert out["afterMore"] == 500 and out["afterSame"] == 500, "a reader who scrolled up was pulled back down"
