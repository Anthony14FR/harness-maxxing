"""Infra -> E-mail (MailInfra.tsx): the cards must not say "nothing" when a provider or the DNS failed to answer."""
from __future__ import annotations

import re

from test_web_forms import WEB, _node

WEB_SRC = WEB / "src"

HEAD = r"""
let mail = {}, server = {}, asked = 0
const src = read('features/infra/MailInfra.tsx').replace(/^import .*$/gm, '')
const el = (tag, props, ...children) => (typeof tag === 'function' ? tag({ ...props, children }) : { tag, props, children })
const text = (n) => (n == null || n === false ? '' : Array.isArray(n) ? n.map(text).join(' ') : typeof n === 'object' ? text(n.children) : String(n))
const dots = (n, acc = []) => { if (Array.isArray(n)) n.forEach((x) => dots(x, acc)); else if (n && typeof n === 'object') { if (n.tag === 'StatusDot') acc.push(n.props.tone); dots(n.children, acc) } return acc }
const ctx = vm.createContext({
  React: { createElement: el, useState: (v) => [v, () => {}] }, useT: () => (k, v) => (v ? k + JSON.stringify(v) : k), useLang: () => 'en', tDyn: (t, k, d) => k + ':' + d,
  fmtRelative: () => 'now', cn: (...a) => a.filter(Boolean).join(' '), errorMessage: String, toast: {}, useInfraMail: () => { asked++; return mail }, useMailServer: () => server, useLocation: () => ({ pathname: '/infra', search: '' }),
  ...Object.fromEntries('Link Badge Button EmptyState Sensitive Skeleton StatusDot AlertTriangle ArrowRight Check ChevronDown Inbox KeyRound Mail Plus RefreshCw Server Settings2'.split(' ').map((k) => [k, (p) => ({ tag: k, props: p, children: p.children })])),
})
load(ctx, read('features/infra/placeLogic.ts').replace(/^import .*$/gm, ''))
load(ctx, src + '\nthis.Sources = Sources; this.DomainCard = DomainCard; this.Health = Health; this.MailInfra = MailInfra; this.ServerLine = ServerLine; this.splitDomains = splitDomains; this.viewAt = viewAt')
const none = { spf: { record: null, count: 0, lookups: null }, dmarc: { record: null, count: 0, policy: null }, dkim: [], mx: [], problems: [], error: null, checked: null, sources: [], expects: true }
const view = (o = {}) => ({ mail_page: true, mailboxes: [], routes: [], domains: [], cloudflare: { connected: true, zones: [] }, hostinger: { connected: true, orders: [] }, ...o })
"""


def run(tmp_path, body):
    return _node(tmp_path, HEAD + body)


def test_a_hostinger_plan_that_failed_to_read_is_flagged(tmp_path):
    out = run(tmp_path, r"""
const order = (e) => ({ id: '1', domain: 'a.org', plan: 'Starter', status: 'active', mailboxes: [], aliases: [], forwarders: [], catchalls: [], ...e })
const go = (o) => {
  const v = view({ hostinger: { connected: true, orders: [order(o)] }, domains: [{ ...none, domain: 'a.org' }] })
  return { sources: text(ctx.Sources({ v })), dots: dots(ctx.Sources({ v })), card: text(ctx.DomainCard({ domain: 'a.org', v })) }
}
out({ ok: go({}), timeout: go({ error: 'timeout' }), down: go({ error: 'unreachable' }) })
""")
    assert "infra.why." not in out["ok"]["sources"] and "infra.why." not in out["ok"]["card"]
    for k, why in (("timeout", "infra.why.timeout"), ("down", "infra.why.unreachable")):
        assert why in out[k]["sources"], f"{k}: the Hostinger source says nothing about the failed plan"
        assert why in out[k]["card"], f"{k}: the domain card says nothing about the failed plan"
        assert "warn" in out[k]["dots"] or "error" in out[k]["dots"], f"{k}: the Hostinger light stays green"


def test_cloudflare_says_no_rule_only_when_the_rules_were_read(tmp_path):
    out = run(tmp_path, r"""
const go = (zone) => text(ctx.DomainCard({ domain: 'a.org', v: view({ cloudflare: { connected: true, zones: [{ zone: 'z', name: 'a.org', routing: { enabled: true, status: 'ready' }, rules: [], ...zone }] } }) }))
out({ empty: go({}), denied: go({ missing_permission: true }), timeout: go({ error: 'timeout' }),
      off: go({ routing: { enabled: false, status: null } }) })
""")
    assert "infra.mail.noRule" in out["empty"], "a successful empty read must say that there is no rule"
    assert "infra.mail.rulesHidden" in out["denied"] and "infra.mail.noRule" not in out["denied"], "denied read claims no rule"
    assert "infra.why.timeout" in out["timeout"] and "infra.mail.noRule" not in out["timeout"], "failed read claims no rule"
    assert "infra.mail.noRule" not in out["off"]


def test_a_dns_outage_does_not_show_the_records_as_missing(tmp_path):
    out = run(tmp_path, r"""
const go = (h) => { const n = ctx.Health({ h: { ...none, domain: 'a.org', ...h } }); return { text: text(n), dots: dots(n).slice(0, 4) } }
out({ outage: go({ error: 'timeout', problems: [{ level: 'warn', code: 'dns_unreachable', text: 'x', fix: '', params: {} }] }),
      absent: go({}), full: go({ mx: ['mx.a.org'], spf: { record: 'v=spf1 ~all', count: 1, lookups: 0 }, dkim: ['s1'], dmarc: { record: 'r', count: 1, policy: 'none' } }) })
""")
    t = out["outage"]["text"]
    assert t.count("infra.mail.unknown") == 4, f"outage: the four records are not all unknown: {t}"
    assert "infra.mail.none" not in t and "infra.mail.notFound" not in t, "outage: records shown as absent"
    assert out["outage"]["dots"] == ["idle"] * 4
    assert "infra.mail.none" in out["absent"]["text"] and "infra.mail.notFound" in out["absent"]["text"] and "infra.mail.unknown" not in out["absent"]["text"]
    assert out["full"]["dots"] == ["ok"] * 4 and "infra.mail.unknown" not in out["full"]["text"]


def test_a_null_mx_shows_its_value_and_stays_apart_from_a_missing_mx(tmp_path):
    out = run(tmp_path, r"""
const mx = (h) => { const n = ctx.Health({ h: { ...none, domain: 'a.org', ...h } }); return { text: text(n).split('SPF')[0], dot: dots(n)[0], problems: text(n) } }
out({ nul: mx({ mx: [''], problems: [{ level: 'error', code: 'null_mx', text: 't', fix: '', params: {} }] }), empty: mx({}), host: mx({ mx: ['mx.example.org'] }) })
""")
    assert "0 ." in out["nul"]["text"] and "infra.mail.none" not in out["nul"]["text"], f"null MX shows no value: {out['nul']['text']}"
    assert out["nul"]["dot"] == "warn" and "infra.mail.p.null_mx" in out["nul"]["problems"]
    assert "infra.mail.none" in out["empty"]["text"] and "0 ." not in out["empty"]["text"]
    assert "mx.example.org" in out["host"]["text"] and out["host"]["dot"] == "ok"


PLACES = r"""
const route = (domain, via, o) => ({ domain, address: 'me@' + domain, via, kind: 'mailbox', enabled: true, account: null, worker: null, to: [], ...o })
// what the page shows from one place (at) or from everywhere (null)
const page = (v, at) => { mail = { data: view(v) }; const n = ctx.MailInfra({ at, mail }); return text(n) }
"""


def test_a_domain_without_an_address_yet_keeps_its_alerts_in_the_view_of_its_place(tmp_path):
    out = run(tmp_path, PLACES + r"""
const bad = { problems: [{ level: 'error', code: 'no_mx', text: 'x', fix: '', params: {} }] }
const go = (source, at, routed) => page({
  routes: routed ? [route('new.org', source)] : [],
  domains: [{ ...none, ...bad, domain: 'new.org', sources: [source] }, { ...none, ...bad, domain: 'other.org', sources: ['mail_page'] }],
}, at)
const res = {}
for (const [source, at] of [['cloudflare', 'cloudflare'], ['hostinger', 'hostinger'], ['server', 'local']])
  res[at] = { without: go(source, at, false), routed: go(source, at, true), elsewhere: go(source, at === 'local' ? 'cloudflare' : 'local', false), all: go(source, null, false) }
out(res)
""")
    for at, o in out.items():
        assert "new.org" in o["without"] and "infra.mail.p.no_mx" in o["without"], f"{at}: the domain without an address is hidden"
        assert "new.org" in o["routed"] and "new.org" in o["all"] and "other.org" in o["all"]
        assert "other.org" not in o["without"] and "new.org" not in o["elsewhere"], f"{at}: a domain of another place shows"


def test_the_mail_server_is_offered_for_install_only_once_known_to_be_missing(tmp_path):
    out = run(tmp_path, r"""
const go = (s) => { server = { refetch: () => {}, ...s }; return text(ctx.ServerLine({ count: 2 })) }
const up = { installed: true, host: 'mail.a.org', services: { postfix: true } }
out({ loading: go({ isLoading: true }), error: go({ error: 'offline' }), absent: go({ data: { installed: false, host: '', services: {} } }),
      up: go({ data: up }), stopped: go({ data: { ...up, services: { postfix: false } } }), stale: go({ data: up, error: 'offline' }) })
""")
    assert "infra.mail.serverSetup" in out["absent"] and "infra.mail.serverDesc" in out["absent"]
    for k in ("loading", "error"):
        assert "infra.mail.serverSetup" not in out[k] and "infra.mail.serverDesc" not in out[k], f"{k}: the install is offered"
    assert "offline" in out["error"] and "common.retry" in out["error"] and "common.retry" not in out["loading"]
    for k in ("up", "stopped", "stale"):
        assert "infra.mail.serverOpen" in out[k] and "mail.a.org" in out[k] and "infra.mail.serverSetup" not in out[k]


def test_the_empty_view_of_this_server_only_suggests_what_would_fill_it(tmp_path):
    out = run(tmp_path, PLACES + r"""
const hint = (n) => Array.isArray(n) ? n.map(hint).find(Boolean) : n && typeof n === 'object' ? (n.tag === 'EmptyState' ? n.props.description : hint(n.children)) : undefined
const go = (v, at) => { mail = { data: view(v) }; return hint(ctx.MailInfra({ at, mail })) || 'cards' }
const sources = {
  none: {}, imap: { mailboxes: [{ id: 'a1', address: 'me@imap.org', domain: 'imap.org', last_check: null }] },
  cloudflare: { routes: [route('cf.org', 'cloudflare', { kind: 'forward' })] }, hostinger: { routes: [route('hs.org', 'hostinger')] },
  server: { routes: [route('own.org', 'server')] },
}
out(Object.fromEntries(Object.entries(sources).map(([k, v]) => [k, [go(v, 'local'), go(v, null)]])))
""")
    # a mailbox of the E-mail page or of a provider would not show in the view of this server: not suggested there
    local = "infra.mail.emptyHintLocal"
    assert out == {"none": [local, "infra.mail.emptyHint"], "imap": [local, "cards"], "cloudflare": [local, "cards"],
                   "hostinger": [local, "cards"], "server": ["cards", "cards"]}


def test_a_forward_of_this_server_offers_to_add_its_outside_destination(tmp_path):
    out = run(tmp_path, PLACES + r"""
const links = (n) => Array.isArray(n) ? n.flatMap(links) : n && typeof n === 'object' ? [...(n.tag === 'Link' ? [n.props.to] : []), ...links(n.children)] : []
const go = (via, kind, address, account = null) => {
  const v = view({ routes: [route('own.org', via, { kind, address: kind === 'catchall' ? '*@own.org' : 'hello@own.org', to: [{ address, verified: null, account }] })],
                   domains: [{ ...none, domain: 'own.org', sources: ['server'] }, { ...none, domain: 'second.org', sources: ['server'] }] })
  return links(ctx.DomainCard({ domain: 'own.org', v }))
}
const kinds = [['server', 'alias'], ['server', 'catchall'], ['hostinger', 'alias'], ['cloudflare', 'forward']]
out({ outside: kinds.map(([v, k]) => go(v, k, 'me@else.org')), known: kinds.map(([v, k]) => go(v, k, 'me@else.org', 'a1')),
      inside: ['ann@own.org', 'ann@second.org'].flatMap((a) => [go('server', 'alias', a), go('server', 'catchall', a)]) })
""")
    assert out["outside"] == [["/mail?add=me%40else.org"]] * 4, "a forward of this server has no link to add its destination"
    assert out["known"] == [["/mail?account=a1"]] * 4
    assert out["inside"] == [[]] * 4, "an alias to an address of this server is not a mailbox to add"


def test_the_domains_in_use_come_first_and_are_found_without_rescanning_the_routes(tmp_path):
    out = run(tmp_path, r"""
const N = 2000
let reads = 0
const counted = (o) => Object.defineProperty(o, 'domain', { get: () => { reads++; return o.d } })
const names = Array.from({ length: N }, (_, i) => 'd' + String(i).padStart(4, '0') + '.test')
const routes = names.map((d) => counted({ d }))
const v = view({ routes, mailboxes: [{ domain: 'z.test' }], domains: names.map((d) => ({ ...none, domain: d, problems: [] })) })
const all = [...names, 'z.test', 'idle.test', 'quiet.test']
v.domains.push({ ...none, domain: 'quiet.test', problems: [{ code: 'no_mail' }] }, { ...none, domain: 'idle.test', problems: [{ code: 'warn' }] })
const r = ctx.splitDomains(v, all)
const small = view({ routes: [{ domain: 'b.test' }], mailboxes: [{ domain: 'c.test' }], domains: [{ ...none, domain: 'a.test', problems: [{ code: 'no_mail' }] }, { ...none, domain: 'b.test', problems: [{ code: 'no_mail' }] }, { ...none, domain: 'd.test', problems: [{ code: 'no_mail' }] }] })
out({ reads, N, head: r.cards.slice(0, 3), tail: r.cards.slice(-2), quiet: r.quiet, n: r.cards.length, small: ctx.splitDomains(small, ['d.test', 'a.test', 'c.test', 'b.test', 'e.test']) })""")
    assert out["reads"] <= out["N"], out["reads"]           # one pass over the routes, not one per domain and comparison
    assert out["head"] == ["d0000.test", "d0001.test", "d0002.test"] and out["tail"] == ["z.test", "idle.test"] and out["n"] == out["N"] + 2
    assert out["quiet"] == ["quiet.test"]
    assert out["small"] == {"cards": ["b.test", "c.test", "e.test"], "quiet": ["d.test", "a.test"]}


def test_filtering_the_mail_view_by_place_reads_the_routes_once_per_pass(tmp_path):
    out = run(tmp_path, r"""
const reads = (n) => {
  let count = 0
  const routes = Array.from({ length: n }, (_, i) => ({ via: 'server', kind: 'mailbox', domain: `d${i}.org`, address: `a${i}`, get account() { count++; return 'b' + i } }))
  const mailboxes = Array.from({ length: n }, (_, i) => ({ id: 'b' + i, domain: `d${i}.org`, address: `a${i}` }))
  const domains = Array.from({ length: n }, (_, i) => ({ ...none, domain: `d${i}.org`, sources: [] }))
  const w = ctx.viewAt(view({ routes, mailboxes, domains }), 'local')
  return { count, boxes: w.mailboxes.map((b) => b.id).join(), doms: w.domains.length }
}
const a = reads(100), b = reads(200)
out({ a: a.count, b: b.count, same: a.boxes.split(',').length === 100 && a.doms === 100 && b.doms === 200 && b.boxes.startsWith('b0,b1,b2,') })
""")
    assert out["same"], "the filtered view lost mailboxes or domains"
    assert out["b"] <= out["a"] * 2.5, f"reads of r.account grow faster than the data: {out['a']} for 100, {out['b']} for 200"


def test_a_domain_card_finds_the_mailbox_of_each_route_without_scanning_the_list(tmp_path):
    out = run(tmp_path, r"""
const reads = (n) => {
  let count = 0
  const routes = Array.from({ length: n }, (_, i) => ({ via: 'server', kind: 'mailbox', domain: 'a.org', address: `a${i}@a.org`, account: 'b' + i, to: [] }))
  const mailboxes = Array.from({ length: n }, (_, i) => ({ get id() { count++; return 'b' + i }, domain: 'a.org', address: `a${i}@a.org` }))
  const card = ctx.DomainCard({ domain: 'a.org', v: view({ routes, mailboxes, domains: [{ ...none, domain: 'a.org' }] }) })
  const lines = (function n(x) { return Array.isArray(x) ? x.reduce((s, y) => s + n(y), 0) : x && typeof x === 'object' ? (x.tag === 'li' ? 1 : 0) + n(x.children) : 0 })(card)
  return { count, lines }
}
const a = reads(100), b = reads(200)
out({ a: a.count, b: b.count, la: a.lines, lb: b.lines })
""")
    assert (out["la"], out["lb"]) == (100, 200), "one line per mailbox expected"
    assert out["b"] <= out["a"] * 2.5, f"reads of b.id grow faster than the mailboxes: {out['a']} for 100, {out['b']} for 200"


def test_the_mail_tab_uses_the_query_of_the_page_instead_of_asking_again(tmp_path):
    out = run(tmp_path, r"""
asked = 0
const q = { data: view(), isLoading: false, error: null, refetch() {} }
const node = ctx.MailInfra({ at: 'local', mail: q })
out({ asked, shown: text(node).length > 0 })
""")
    assert out["asked"] == 0, "MailInfra follows the mail query itself: opening the tab directly fetches it twice"
    page = (WEB_SRC / "features/infra/InfraPage.tsx").read_text(encoding="utf-8")
    assert "<MailInfra at={at} mail={mail} />" in page, "the page must hand its own mail query down"
