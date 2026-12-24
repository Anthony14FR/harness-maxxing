"""Settings -> Providers -> Claude sign-in: the copy button of a command (ClaudeSignIn.tsx)."""
from __future__ import annotations

from test_web_forms import _node


def test_the_copied_label_belongs_to_the_text_that_was_copied(tmp_path):
    out = _node(tmp_path, r"""
const full = read('features/claude/ClaudeSignIn.tsx')
const src = full.slice(full.indexOf('function Command'), full.indexOf('const Step')).replace(/^import .*$/gm, '')
let slots = [], idx = 0, timers = []
const el = (tag, props, ...children) => (typeof tag === 'function' ? tag({ ...props, children }) : { tag, props, children })
const text = (n) => (n == null || n === false ? '' : Array.isArray(n) ? n.map(text).join(' ') : typeof n === 'object' ? (n.tag === 'Check' ? 'CHECK' : '') + text(n.children) : String(n))
const find = (n, tag) => (Array.isArray(n) ? n.map((x) => find(x, tag)).find(Boolean) : n && typeof n === 'object' ? (n.tag === tag ? n : find(n.children, tag)) : undefined)
const copies = []
const ctx = vm.createContext({
  React: { createElement: el, useState: (v) => { const i = idx++; if (!(i in slots)) slots[i] = v; return [slots[i], (x) => { slots[i] = typeof x === 'function' ? x(slots[i]) : x }] } },
  useT: () => (k) => k, cn: (...a) => a.filter(Boolean).join(' '), copyText: async (c) => { copies.push(c); return true },
  setTimeout: (f) => timers.push(f), ...Object.fromEntries('Button Check Copy'.split(' ').map((k) => [k, (p) => ({ tag: k, props: p, children: p.children })])),
})
load(ctx, src + '\nthis.Command = Command')
const draw = (code) => { idx = 0; return ctx.Command({ code }) }
const label = (code) => text(find(draw(code), 'Button'))
const click = async (code) => { await find(draw(code), 'Button').props.onClick() }
const log = {}
log.before = label('A')
await click('A'); log.afterA = label('A')
log.switched = label('B')                       // the text changed to B within the 1.5 s
await click('B'); log.afterB = label('B')
timers[0](); log.afterOldTimer = label('B')     // the timer of A must not clear what B just set
timers[1](); log.afterOwnTimer = label('B')
out({ log, copies })
""".replace("const log = {}", "return (async () => {\nconst log = {}").replace("out({ log, copies })", "out({ log, copies })\n})()"))
    log = out["log"]
    assert "csign.copied" not in log["before"] and "csign.copied" in log["afterA"]
    assert "csign.copied" not in log["switched"], "the button says Copied for a text that is not in the clipboard"
    assert out["copies"] == ["A", "B"]
    assert "csign.copied" in log["afterB"] and "csign.copied" in log["afterOldTimer"], "the timer of the old text cleared the new confirmation"
    assert "csign.copied" not in log["afterOwnTimer"]
