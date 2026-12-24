"""The ```infra block of the chat (web/src/features/infra/InfraBlock.tsx), its real source run with stand-in hooks."""
import json
import shutil
from pathlib import Path
import subprocess

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"

HEAD = r"""
const ts = require(%s)
const vm = require('node:vm')
const src = require('node:fs').readFileSync(%s, 'utf8').replace(/^import .*$/gm, '').replaceAll('export default InfraBlock', '').replaceAll('export ', '')
let query = { data: undefined, isLoading: false, isError: false }, settings = { infra_page: true }, refetched = 0
const ctx = vm.createContext({
  Link: 'Link', ArrowUpRight: 'ArrowUpRight', Network: 'Network', Button: 'Button', CodeBlock: 'CodeBlock', Sensitive: 'Sensitive', Skeleton: 'Skeleton', StatusDot: 'StatusDot',
  KIND_ICON: new Proxy({}, { get: () => 'Icon' }), PROVIDER_NAMES: {}, STATUS_TONE: {}, locationLabel: (l) => l, statusText: () => 's', rememberServers: () => {},
  cn: (...a) => a.filter(Boolean).join(' '), useT: () => (k) => k,
  useSettings: () => ({ data: settings }), useInfra: () => ({ ...query, refetch: () => { refetched++ } }),
  React: { createElement: (tag, props, ...children) => ({ tag, props, children }) },
})
vm.runInContext(ts.transformSync('x.tsx', src, { jsx: { runtime: 'classic', pragma: 'React.createElement' } }).code, ctx)
const res = (id, kind, name, urls = [], location = 'local') => ({ id, kind, name, urls, location, status: 'ok', project: '', hidden: false, details: {} })
const texts = (n, acc = []) => { if (typeof n === 'string') acc.push(n); else if (n && n.children) n.children.forEach((c) => texts(c, acc)); else if (Array.isArray(n)) n.forEach((c) => texts(c, acc)); return acc }
const find = (n, pred) => { if (!n || typeof n !== 'object') return null; if (pred(n)) return n; for (const c of n.children || []) { const f = find(c, pred); if (f) return f } return null }
const names = (code, all) => ctx.matchInfra(ctx.parseInfraBlock(code), all).map((r) => r.id)
const out = (v) => console.log(JSON.stringify(v))
"""


def _node(tmp_path, script):
    node = shutil.which("node")
    rolldown = WEB / "node_modules" / "rolldown" / "dist" / "experimental-index.mjs"
    if not node or not rolldown.exists():
        pytest.skip("node or the web dependencies are not installed")
    head = HEAD % (json.dumps(str(rolldown)), json.dumps(str(WEB / "src" / "features" / "infra" / "InfraBlock.tsx")))
    f = tmp_path / "t.cjs"
    f.write_text(head + script, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_a_failed_inventory_read_is_not_shown_as_a_missing_resource(tmp_path):
    out = _node(tmp_path, r"""
const show = (q, s = { infra_page: true }, code = 'project: test') => { query = { data: undefined, isLoading: false, isError: false, ...q }; settings = s; return ctx.InfraBlock({ code }) }
const inv = { resources: [res('site:a', 'site', 'a.test')] }
const failed = show({ isError: true })
const retry = find(failed, (n) => n.tag === 'Button')
retry.props.onClick()
const cached = show({ isError: true, data: { resources: [{ ...res('site:a', 'site', 'a.test'), project: 'test' }] } })
out({
  failed: texts(failed), retried: refetched,
  empty: texts(show({ data: inv })), loading: !!find(show({ isLoading: true }), (n) => n.tag === 'Skeleton'),
  cached: texts(cached), cachedRetry: !!find(cached, (n) => n.tag === 'Button'),
  off: show({ isError: true }, { infra_page: false }).tag, unknown: show({}, { infra_page: true }, 'nothing useful').tag,
})""")
    assert "infra.blockError" in out["failed"] and "infra.blockNone" not in out["failed"], out["failed"]
    assert out["retried"] == 1
    assert out["empty"].count("infra.blockNone") == 1 and "infra.blockError" not in out["empty"]
    assert out["loading"] is True
    assert "a.test" in out["cached"] and "infra.blockError" not in out["cached"] and out["cachedRetry"] is False
    assert out["off"] == "CodeBlock" and out["unknown"] == "CodeBlock"


def test_a_url_path_keeps_its_case_and_an_exact_match_wins(tmp_path):
    out = _node(tmp_path, r"""
const a = [res('site:1', 'site', 'example.test/Shop', ['https://Example.test/Shop']), res('site:2', 'site', 'example.test/shop', ['https://example.test/shop/']), res('site:3', 'site', 'news.example.test')]
const b = [a[1], a[0], a[2]]
out({
  upper: [names('site: example.test/Shop', a), names('site: https://EXAMPLE.test/Shop', b)],
  lower: [names('site: example.test/shop', a), names('site: https://example.test/shop/', b)],
  both: [names('site: example.test/Shop\nsite: example.test/shop', a), names('site: example.test/shop\nsite: example.test/Shop', b)],
  partial: [names('site: news', a), names('site: EXAMPLE.TEST/SHOP', [a[0]]), names('site: example.test/shO', [a[1]])],
})""")
    assert out["upper"] == [["site:1"], ["site:1"]], out
    assert out["lower"] == [["site:2"], ["site:2"]], out
    assert out["both"] == [["site:1", "site:2"], ["site:2", "site:1"]], out
    assert out["partial"] == [["site:3"], ["site:1"], ["site:2"]], out


def test_a_server_block_prefers_the_stable_id_over_the_labels(tmp_path):
    out = _node(tmp_path, r"""
const all = [res('server:paris', 'server', 'VPS principal', [], 'paris'), res('server:paris2', 'server', 'Paris secondaire', [], 'paris2')]
out({
  stable: [names('server: paris', all), names('server: paris2', all)],
  label: [names('server: VPS principal', all), names('server: Paris secondaire', all), names('server: secondaire', all)],
  location: names('location: paris', all), kind: names('kind: server', all),
})""")
    assert out["stable"] == [["server:paris"], ["server:paris2"]], out
    assert out["label"] == [["server:paris"], ["server:paris2"], ["server:paris2"]], out
    assert out["location"] == ["server:paris"] and out["kind"] == ["server:paris", "server:paris2"], out


def test_a_block_stops_looking_once_it_has_twelve_resources(tmp_path):
    out = _node(tmp_path, r"""
let late = 0
const all = Array.from({ length: 5000 }, (_, i) => {
  const r = res('site:' + i, 'site', 's' + i + '.test')
  return i < 12 ? r : Object.defineProperty(r, 'hidden', { get: () => { late++; return false } })
})
const first = names('kind: site', all)
const picks = names(Array.from({ length: 14 }, (_, i) => 'site: s' + (i % 13) + '.test').join('\n'), all.slice(0, 20))
out({ first, late, picks, dup: names('site: s1.test\nsite: s1.test\nkind: site', all.slice(0, 3)) })""")
    assert out["first"] == [f"site:{i}" for i in range(12)]
    assert out["late"] == 0, out["late"]                  # the 13th site and the following ones are never looked at
    assert out["picks"] == [f"site:{i}" for i in range(12)]
    assert out["dup"] == ["site:1", "site:0", "site:2"]
