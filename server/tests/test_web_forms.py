"""Components of the interface run with node, their React hooks and API replaced by small stand-ins."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"


def _node(tmp_path: Path, script: str):
    """Run `script` with `read(file)` (a source of web/src), `load(source)` (runs it in the context `ctx`) and a
    JSON line printed by `out(value)`."""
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


IMPORT = r"""
let state = [], i = 0, sent
const ctx = vm.createContext({
  useT: () => (x) => x, useMask: () => (x) => x, useWorkspace: () => ({}), useImportAgent: () => ({ mutate: (o) => (sent = o) }),
  isApiError: () => false, errorMessage: (e) => e.message,
  React: { useRef: (current) => (state[i++] ??= { current }), useState: (initial) => { const n = i++; return [state[n] ??= initial, (v) => (state[n] = v)] },
           createElement: (tag, props, ...children) => ({ tag, props, children }) },
  ...Object.fromEntries('FormField Button FileUp Textarea Select Input ArrowLeft Callout'.split(' ').map((k) => [k, k])),
})
load(ctx, read('lib/slug.ts') + '\n' + read('features/agents/CreateAgent.tsx').match(/function ImportAgentFile\([\s\S]*?\n\}/)[0])
function render() {
  i = 0
  const tree = ctx.ImportAgentFile({ topicPath: 'projects/acme/topics/blog' })
  const nodes = {}
  const index = (n) => { if (!n || !n.tag) return; nodes[n.props?.['data-testid'] ?? n.tag] = n; n.children.forEach(index) }
  index(tree)
  return {
    pick: (name, text) => nodes['agent-import-input'].props.onChange({ target: { files: [{ name, text }] } }),
    type: (v) => nodes.Input.props.onChange({ target: { value: v } }),
    send: () => { const go = nodes['agent-import-go'].props; sent = null; if (!go.disabled) go.onClick(); return { disabled: go.disabled, sent, error: nodes.Callout?.children[0] } },
  }
}
"""


def test_a_file_that_cannot_be_read_never_imports_the_text_of_the_previous_one(tmp_path):
    out = _node(tmp_path, IMPORT + r"""
;(async () => {
  await render().pick('one.md', async () => 'prompt #1')
  const first = render().send()
  await render().pick('two.md', async () => { throw new Error('NotReadableError') }).catch(() => 'uncaught')
  out([first, render().send()])
})()
""")
    assert out[0]["sent"]["markdown"] == "prompt #1"
    assert out[1]["sent"] is None and out[1]["disabled"] is True and out[1]["error"] == "NotReadableError"


def test_a_name_typed_while_the_file_is_read_is_kept(tmp_path):
    out = _node(tmp_path, IMPORT + r"""
;(async () => {
  let resolve
  const task = render().pick('slow.md', () => new Promise((r) => (resolve = r)))
  render().type('my-choice')
  resolve('new prompt')
  await task
  const typed = render().send()
  state = []
  await render().pick('other.md', async () => 'other prompt') // nothing typed: the file's name is offered
  out([typed, render().send()])
})()
""")
    assert out[0]["sent"]["name"] == "my-choice" and out[0]["sent"]["markdown"] == "new prompt"
    assert out[1]["sent"]["name"] == "other"


def test_leaving_the_rename_field_untouched_never_renames_a_valid_name(tmp_path):
    out = _node(tmp_path, r"""
const ctx = vm.createContext({
  cn: (x) => x, useT: () => (x) => x, document: { querySelector: () => null }, performance, requestAnimationFrame: (f) => f(),
  React: { useRef: (current) => ({ current }), useEffect: (f) => f(), useState: (v) => [v, () => {}],
           createElement: (tag, props, ...children) => ({ tag, props, children }) },
})
load(ctx, [read('lib/slug.ts'), read('lib/utils.ts').match(/export const SLUG_RE = .+/)[0],
           read('pages/sessions/Tree.tsx').match(/function InlineRename\([\s\S]*?\n\}/)[0]].join('\n'))
const res = {}
for (const initial of ['client--lyon', 'client-', 'client-lyon', '0--2']) {
  const submitted = []
  const input = ctx.InlineRename({ initial, onSubmit: (s) => { submitted.push(s) }, onDone: () => {} }).children[1]
  input.props.onBlur()
  res[initial] = submitted
}
out(res)
""")
    assert out == {"client--lyon": [], "client-": [], "client-lyon": [], "0--2": []}
