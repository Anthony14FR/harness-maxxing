"""Pure helpers of the interface, run by Node on their TypeScript source (skipped without a Node that strips types)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web" / "src"


def _run_ts(tmp_path: Path, source: Path, script: str):
    """Import `source` (only type imports allowed) as `m` and print JSON.stringify of `script`'s value."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    (tmp_path / "mod.ts").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        f"import * as m from './mod.ts'\nconsole.log(JSON.stringify(await (async () => {{ {script} }})()))\n",
        encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


SCHEDULE = WEB / "features" / "crons" / "schedule.ts"


def test_a_cron_step_that_does_not_divide_the_hour_or_the_day_is_custom(tmp_path):
    kinds = _run_ts(tmp_path, SCHEDULE, """return ['*/45 * * * *', '*/7 * * * *', '0 */7 * * *', '0 */5 * * *',
        '*/15 * * * *', '*/20 * * * *', '30 */6 * * *', '0 */12 * * *'].map((e) => m.toPreset(e).kind)""")
    assert kinds == ["custom"] * 4 + ["minutes", "minutes", "hours", "hours"]


def test_the_default_one_time_date_is_a_whole_hour_in_the_configured_zone(tmp_path):
    out = _run_ts(tmp_path, SCHEDULE, """const t = Date.UTC(2026, 10, 14, 10, 0) / 1000
        return ['Asia/Kolkata', 'Asia/Kathmandu', 'Australia/Adelaide', 'UTC', 'Europe/Paris']
          .map((z) => [m.defaultOnceAt(z, t), m.defaultOnceAt(z, t + 1)])""")
    assert out == [["2026-11-14T16:00", "2026-11-14T17:00"], ["2026-11-14T17:00", "2026-11-14T17:00"],
                   ["2026-11-14T21:00", "2026-11-14T22:00"], ["2026-11-14T11:00", "2026-11-14T11:00"],
                   ["2026-11-14T12:00", "2026-11-14T12:00"]]


def test_a_zone_the_browser_refuses_falls_back_instead_of_throwing(tmp_path):
    t = 1794816000                                         # 2026-11-16T08:00:00Z
    out = _run_ts(tmp_path, SCHEDULE, f"return [m.inputInZone({t}, 'Factory'), m.defaultOnceAt('Factory', {t})]")
    assert out == ["2026-11-16T08:00", "2026-11-16T09:00"]
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", f"return [m.fmtDate({t}, 'en', 'Factory', {{timeZone: 'Factory'}}) !== '',"
                  f" m.fmtDate({t}, 'en', 'UTC', {{dateStyle: 'short', timeStyle: 'short'}})]")
    assert out == [True, "11/16/26, 8:00 AM"]


def test_a_legacy_zone_of_the_browser_is_listed_under_the_name_the_server_accepts(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "timezones.ts", """const zones = m.timezoneOptions().map((o) => o.value)
        return [m.canonicalTimezone('Asia/Calcutta'), m.canonicalTimezone('Europe/Paris'), zones.includes('Asia/Calcutta'),
                zones.includes('Asia/Kolkata'), zones.length === new Set(zones).size]""")
    assert out == ["Asia/Kolkata", "Europe/Paris", False, True, True]

def test_a_task_whose_project_is_gone_is_listed_where_it_is_counted(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", """
        const task = (id, project_id) => ({ id, title: id, notes: '', status: 'todo', priority: 0, project_id, labels: [], due: null })
        const projects = [{ id: 'p_a', name: 'A' }]
        const tasks = m.withKnownProjects([task('t1', 'p_gone'), task('t2', 'p_a'), task('t3', null)], projects)
        const none = { ...m.EMPTY_FILTERS, project: 'none' }
        return [m.projectStats(tasks, projects, '2026-11-14').get('')?.total,
                tasks.filter((x) => m.matches(x, none, '2026-11-14')).map((x) => x.id), tasks[1].project_id]""")
    assert out == [2, ["t1", "t3"], "p_a"]


def test_the_quick_add_of_a_board_column_keeps_the_focus_while_it_adds():
    src = (WEB / "features" / "tasks" / "Board.tsx").read_text(encoding="utf-8")
    end = src.index("placeholder={t('tasks.quickAddPlaceholder')}")
    field = src[src.rindex("<Input", 0, end):end]
    assert "readOnly={busy}" in field and "disabled=" not in field


def test_the_palette_search_spinner_stops_when_the_query_is_cleared_or_the_palette_closed():
    # the cleanup aborts the running search, which then never sets loading back to false: "Searching..." stayed
    src = (WEB / "components" / "shell" / "CommandPalette.tsx").read_text(encoding="utf-8")
    short = re.search(r"if \(!open \|\| dq\.length < 2\) \{(.*?)\n    \}\n    const ctrl = new AbortController\(\)\n"
                      r"    setLoading\(true\)", src, re.S)
    assert short and "setLoading(false)" in short[1]


def test_a_rename_field_left_without_the_focus_does_not_hold_the_list_over_the_page():
    # a name refused after a click elsewhere leaves the field mounted: counted as busy, the list never left (nor Esc)
    src = (WEB / "components" / "shell" / "PageList.tsx").read_text(encoding="utf-8")
    sel = re.search(r"const busy = \(\) =>.*?querySelector\('([^']*)'\)", src, re.S)
    assert sel, "busy() not found"
    holds = [p.strip() for p in sel[1].split(",") if "data-holds-list" in p]
    assert holds and all(p in ("[data-holds-list]:focus-within", "[data-holds-list] :disabled") for p in holds), holds


def test_the_agents_layout_never_reads_a_project_name_from_the_prototype():
    # a project named "constructor" (a valid slug) with 2 agents: lay.agents[p] was Object, and the page crashed
    src = (WEB / "features" / "agents" / "layout.tsx").read_text(encoding="utf-8")
    order = (WEB / "features" / "agents" / "order.ts").read_text(encoding="utf-8")
    assert not re.search(r"lay\.(?:agents|colors)\[", src + order)
    assert "Array.isArray(list)" in order


def test_a_group_limit_keeps_what_is_typed_until_the_field_is_left():
    # Bounding on every key turned an emptied field into 1, then typing 5 gave 15 (or 6).
    src = (WEB / "features" / "agents" / "GroupForm.tsx").read_text()
    assert "value={String(f.limits[k])}" not in src
    field = re.search(r"function LimitInput\(.*?\n}\n", src, re.S)
    assert field and "value={text}" in field[0] and "onBlur={() => setText(String(value))}" in field[0]


def test_save_a_copy_never_picks_the_name_of_a_hidden_file():
    """The copy is written without a mtime check: its name must avoid hidden files too, not only the shown ones."""
    view = (WEB / "pages" / "files" / "FileView.tsx").read_text(encoding="utf-8")
    page = (WEB / "pages" / "files" / "index.tsx").read_text(encoding="utf-8")
    assert "const taken = new Set((folder ?? siblings).map((s) => s.name))" in view
    assert re.search(r"<FileView [^>]*folder=\{list\?\.entries\}", page)


NAV_PICTURE = WEB / "features" / "browser" / "useNavPicture.ts"


def _nav_picture(tmp_path: Path, script: str):
    """Run useNavPicture with a stubbed React (one effect at a time), fetch and blob URLs; `script` returns the value."""
    src = NAV_PICTURE.read_text(encoding="utf-8")
    src = src.replace("import * as React from 'react'", "const React = (globalThis as any).R")
    src = src.replace("import { seg } from '@/lib/api'", "const seg = encodeURIComponent")
    (tmp_path / "hook.ts").write_text(src, encoding="utf-8")
    stubs = """
let cleanup
const sets = [], created = [], revoked = []
let n = 0
globalThis.R = { useState: (v) => [v, (x) => sets.push(x)], useEffect: (f) => { cleanup = f() } }
globalThis.document = { visibilityState: 'visible' }
URL.createObjectURL = () => { const u = 'blob:' + ++n; created.push(u); return u }
URL.revokeObjectURL = (u) => revoked.push(u)
const wait = () => new Promise((r) => setTimeout(r, 10))
const { useNavPicture } = await import('./hook.ts')
"""
    return _run_main(tmp_path, stubs + script)


def _run_main(tmp_path: Path, body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    (tmp_path / "main.mjs").write_text(f"{body}\nconsole.log(JSON.stringify(out))\nprocess.exit(0)\n", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_nav_picture_closed_while_it_downloads_leaves_no_blob_url(tmp_path):
    out = _nav_picture(tmp_path, """
let release
globalThis.fetch = async () => ({ status: 200, blob: () => new Promise((r) => (release = () => r(new Blob(['x'])))) })
useNavPicture('p1', 'me', true)
await wait()
cleanup()            // the panel is closed while the picture is still downloading
release()
await wait()
const out = { leaked: created.filter((u) => !revoked.includes(u)), shown: sets.filter(Boolean) }
""")
    assert out == {"leaked": [], "shown": []}


def test_a_nav_picture_never_shows_the_revoked_picture_of_the_previous_profile(tmp_path):
    out = _nav_picture(tmp_path, """
globalThis.fetch = async (u) => u.includes('/p1/') ? { status: 200, blob: async () => new Blob(['x']) } : { status: 503 }
useNavPicture('p1', 'me', true)
await wait()
cleanup()
useNavPicture('p2', 'me', true)      // p2 is still starting: no picture yet
await wait()
cleanup()
const last = sets[sets.length - 1]
const out = { last, revoked: revoked.includes(last) }
""")
    assert out == {"last": None, "revoked": False}


def test_a_long_code_block_is_shown_without_colours_and_markdown_sooner(tmp_path):
    out = _run_ts(tmp_path, WEB / "components" / "ui" / "highlightLimit.ts", """return [
        m.canHighlight('markdown', 20000), m.canHighlight('MD', 3001), m.canHighlight('md', 3000),
        m.canHighlight('java', 20001), m.canHighlight('java', 20000), m.canHighlight('python', 500)]""")
    assert out == [False, False, True, False, True, True]
    src = (WEB / "components" / "ui" / "markdown.tsx").read_text(encoding="utf-8")
    assert re.search(r"if \(!canHighlight\(lang, text\.length\)\) continue\s+code\.children = ll\.highlight\(lang, text\)", src)


def _html_to_text(tmp_path: Path, tree: str, body: str):
    """Run htmlToText (plainText.ts imports remark: only its HTML part is taken) on a small fake DOM built by `tree`
    (node has no DOMParser), then `body` (`run()` gives the text)."""
    src = (WEB / "features" / "files" / "plainText.ts").read_text(encoding="utf-8")
    part = src[src.index("// Trims written as loops"):src.index("export function markdownToText(")] + \
        src[src.index("const HTML_SKIP"):src.index("/** Cells separated by tabs")]
    dom = """
class T { constructor(v) { this.nodeType = 3; this.nodeValue = v; this.childNodes = [] } }
class E {
  constructor(tag, attrs, kids) {
    this.nodeType = 1; this.tagName = tag.toUpperCase(); this.attrs = attrs; this.childNodes = []; this.parentElement = null
    for (const k of kids) this.add(typeof k === 'string' ? new T(k) : k)
  }
  add(k) { if (k.nodeType === 1) { k.parentElement = this; k.previousElementSibling = this.last ?? null; this.last = k } this.childNodes.push(k) }
  getAttribute(a) { return this.attrs[a] ?? null }
  closest(sel) { for (let e = this; e; e = e.parentElement) if (e.tagName === sel.toUpperCase()) return e; return null }
}
const h = (tag, attrs, ...kids) => new E(tag, attrs, kids)
let BODY
globalThis.DOMParser = class { parseFromString() { return { body: BODY } } }
"""
    (tmp_path / "main.ts").write_text(dom + part + f"\nBODY = (() => {{ {tree} }})()\nconst run = () => htmlToText('')\n"
                                      f"console.log(JSON.stringify((() => {{ {body} }})()))\n", encoding="utf-8")
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.ts"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=120)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_html_to_text_keeps_its_layout(tmp_path):
    tree = """return h('body', {}, h('h1', {}, 'Title '), h('p', {}, 'one  ', h('b', {}, 'two'), h('br', {}), 'three'),
      h('ul', {}, h('li', {}, 'a'), h('li', {}, 'b', h('ol', { start: '3' }, h('li', {}, 'x'), h('li', {}, 'y')))),
      h('table', {}, h('tr', {}, h('td', {}, 'c1'), h('td', {}, 'c2')), h('tr', {}, h('td', {}, 'd1'), h('td', {}, 'd2'))),
      h('pre', {}, '  code\\n  more'), h('div', {}, h('img', { alt: 'pic' }), ' end'))"""
    assert _html_to_text(tmp_path, tree, "return run()") == (
        "Title\n\none two\nthree\n\n- a\n- b\n  3. x\n  4. y\n\nc1\tc2\nd1\td2\n\n  code\n  more\n\npic end")


def test_html_to_text_of_a_long_page_takes_linear_time(tmp_path):
    """40 000 paragraphs (870 KB of HTML), 40 000 list items, a table of 40 000 cells: each took 10 to 90 s before
    (regexes and replaces over the whole text at each block, list numbers counted from the first item each time)."""
    tree = """const ps = []; for (let i = 0; i < 40000; i++) ps.push(h('p', {}, `paragraph ${i}`))
      const lis = []; for (let i = 0; i < 40000; i++) lis.push(h('li', {}, `item ${i}`))
      const trs = []; for (let i = 0; i < 4000; i++) { const tds = []; for (let j = 0; j < 10; j++) tds.push(h('td', {}, `v${i}-${j}`)); trs.push(h('tr', {}, ...tds)) }
      return h('body', {}, ...ps, h('ol', {}, ...lis), h('table', {}, ...trs))"""
    out = _html_to_text(tmp_path, tree, """const t0 = performance.now(); const s = run()
      return [Math.round(performance.now() - t0), s.split('\\n').length, s.endsWith('v3999-8\\tv3999-9'), s.includes('\\n40000. item 39999\\n')]""")
    assert out[1:] == [40000 * 2 + 1 + 40000 + 1 + 4000 - 1, True, True]
    assert out[0] < 10_000, out


def test_the_context_window_and_the_draft_attachments_read_stored_data_with_their_types():
    util = (WEB / "pages" / "sessions" / "util.ts").read_text(encoding="utf-8")
    body = util[util.index("export function windowOf"):util.index("export function modelLabel")]
    assert "Object.hasOwn(windows" in body and not re.search(r"windows\[(chosen|real)\]", body)   # `constructor` is not a window
    store = (WEB / "pages" / "sessions" / "store.ts").read_text(encoding="utf-8")
    atts = store[store.index("export function loadAtts"):store.index("export function saveAtts")]
    assert "typeof a.name === 'string'" in atts and "Number.isFinite(a.size)" in atts


def test_the_project_filter_puts_stacked_sessions_and_widths_back(tmp_path):
    store = (WEB / "pages" / "sessions" / "store.ts").read_text(encoding="utf-8")   # (runtime imports: cut out the strip helpers)
    mod = tmp_path / "strip.ts"
    mod.write_text("type Col = any\n" + store[store.index("export const MAX_STACK"):store.index("export const ROW_SPLIT_MIN")],
                   encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const proj = {a: 'A', b: 'A', c: 'B', d: 'B', e: 'A', f: 'A'}
        const inA = (c) => proj[c.key] === 'A'
        const S = (cols, widths = {}) => ({cols, widths, hidden: [], hiddenOrder: [], hiddenLayout: {above: {}, widths: {}}, focused: null})
        const round = (s) => m.filterCols(m.filterCols(s, inA), null)
        const fmt = (s) => [s.cols.map((c) => c.key + (c.below ? '^' : '')).join(' '), s.widths, s.hidden.length]
        return [fmt(round(S([{key: 'a'}, {key: 'b', below: true}, {key: 'c'}], {a: 400, c: 300}))),
                fmt(round(S([{key: 'd'}, {key: 'e', below: true}, {key: 'f'}]))),
                m.filterCols(S([{key: 'a'}]), null)]""")
    assert out == [["a b^ c", {"a": 400, "c": 300}, 0], ["d e^ f", {}, 0], None]


def test_a_stored_sessions_layout_keeps_only_the_columns_and_maps_it_can_read(tmp_path):
    store = (WEB / "pages" / "sessions" / "store.ts").read_text(encoding="utf-8")   # (runtime imports: cut out the strip helpers)
    mod = tmp_path / "strip.ts"
    mod.write_text("type Col = any\n" + store[store.index("export const MAX_STACK"):store.index("export const ROW_SPLIT_MIN")],
                   encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const ok = (v) => typeof v === 'boolean'
        return [m.validCols([{kind: 'session', id: 'x'}, 'x', 5, null, {key: 'a', kind: 'session'}, {key: 'b', kind: 'new'},
                             {key: 'c', kind: 'session', id: 's'}, {key: 'c', kind: 'session', id: 't'},
                             {key: 'n', kind: 'new', path: 'p/q', wide: true}, {key: 'z', kind: 'other'}]).map((c) => c.key),
                m.validCols(null), m.validCols({}),
                m.onlyValues(null, ok), m.onlyValues('x', ok), m.onlyValues([true], ok), m.onlyValues({a: true, b: 'no', c: null, d: false}, ok),
                m.onlyValues({a: 300, b: NaN, c: '5', d: Infinity}, (v) => typeof v === 'number' && Number.isFinite(v))]""")
    assert out == [["c", "n"], [], [], {}, {}, {"0": True}, {"a": True, "d": False}, {"a": 300}]
    body = store[store.index("merge: (persisted, current)"):store.index("return p\n      },")]
    assert "validCols(p.cols)" in body and "onlyValues<boolean>(p.expanded" in body and "onlyValues<number>(p.widths" in body and "p.focused = null" in body


PLACES = WEB / "features" / "infra" / "placeLogic.ts"


def test_a_domain_is_found_at_the_host_of_its_www_too(tmp_path):
    out = _run_ts(tmp_path, PLACES, """const d = (hosted_by, www_hosted_by) => m.placesOf({ kind: 'domain', location: 'other', provider: 'other', links: [], details: { registrar: 'gandi', dns: null, hosted_by, www_hosted_by } }, new Map())
        return [d('netlify', 'vercel'), d('vercel', 'netlify'), d('vercel', 'vercel'), d('vercel', null), d('server', 'server')]""")
    assert out == [["other", "gandi", "netlify", "vercel"], ["other", "gandi", "vercel", "netlify"], ["other", "gandi", "vercel"],
                   ["other", "gandi", "vercel"], ["other", "gandi"]]


def test_a_server_named_like_a_provider_or_a_category_keeps_its_own_place(tmp_path):
    out = _run_ts(tmp_path, PLACES, """return ['prod', 'cloudflare', 'other', 'none', 'server', 'local'].map((name) => {
          const site = { kind: 'site', location: name, provider: 'server', links: [], details: {} }
          const worker = { kind: 'worker', location: 'cloudflare', provider: 'cloudflare', links: [], details: {} }
          const domain = { kind: 'domain', location: 'other', provider: 'other', links: ['s'], details: {} }
          const key = m.serverKey(name)
          return [key, m.serverOf(key), m.placesOf(site, new Map()), m.placesOf(domain, new Map([['s', site]])), m.placesOf(worker, new Map()).includes(key), m.isOn(site, name), m.isOn(worker, name)]
        })""")
    assert out == [[f"server:{n}", n, [f"server:{n}"], ["other", f"server:{n}"], False, True, False]
                   for n in ("prod", "cloudflare", "other", "none", "server")] + [["local", None, ["local"], ["other", "local"], False, True, False]]
    # the places of the page and the counts of a server are made with these keys, never with a bare name
    infra = WEB / "features" / "infra"
    src = "".join((infra / f).read_text(encoding="utf-8") for f in ("places.ts", "ResourceDetail.tsx", "Servers.tsx"))
    assert "...serverNames(v).map(serverKey)" in src and "x.location === loc" not in src and "items.map((r) => r.location)" not in src


def test_a_hidden_address_of_an_app_is_neither_its_link_nor_its_state(tmp_path):
    infra = WEB / "features" / "infra"
    src = (infra / "ResourceList.tsx").read_text(encoding="utf-8")   # (runtime imports: cut out the rows)
    rows = src[src.index("const ORDER"):src.index("const BAD_SHOWN")] + src[src.index("/** The sites in front of an app"):src.index("function Line(")].replace("function toRows", "export function toRows")
    (tmp_path / "rows.ts").write_text("type InfraResource = any\nconst isProblem = (r: any) => r.status === 'down' || r.status === 'warn'\n" + rows, encoding="utf-8")
    out = _run_ts(tmp_path, tmp_path / "rows.ts", """const site = (id, status, hidden) => ({ id, kind: 'site', location: 'local', status, hidden, urls: [`https://${id}/`], links: ['app'] })
        const app = { id: 'app', kind: 'app', location: 'local', status: 'ok', urls: [], links: ['old', 'new'] }
        const all = [app, site('old', 'down', true), site('new', 'ok', false)]
        return [all.filter((r) => !r.hidden), all].map((list) => {
          const shown = new Map(list.map((r) => [r.id, r]))
          return [m.problemsOf(list, shown).n, m.linesOf(list, shown), m.toRows(list, shown)[0].url]
        })""")
    assert out == [[0, 1, "https://new/"], [1, 1, "https://old/"]]
    page = (infra / "InfraPage.tsx").read_text(encoding="utf-8")
    assert "const shown = new Map(visible.map((r) => [r.id, r]))" in page
    assert not re.search(r"(problemsOf|linesOf)\(.*byId\)", page) and "shown={shown}" in page
    assert "toRows(\n    items.filter((r) => !project || r.project === project),\n    shown,\n  )" in src


def test_a_project_filter_of_infra_stays_visible_while_it_hides_something(tmp_path):
    out = _run_ts(tmp_path, PLACES, "return [[['alpha', 'beta'], '_all'], [['alpha', 'beta'], 'alpha'], [['alpha'], 'alpha'], [['alpha'], '_all'], [['beta'], 'alpha'], [[], 'alpha']].map((x) => m.projectFilter(...x))")
    assert [(x["project"], x["field"]) for x in out] == [(None, True), ("alpha", True), ("alpha", True), (None, False), (None, False), (None, False)]
    src = (WEB / "features" / "infra" / "ResourceList.tsx").read_text(encoding="utf-8")
    assert "projectFilter(projects, filter.project)" in src and "{field && (" in src and "(search || field) && (" in src
    # "Nothing down, nothing to check" speaks of the whole place; on a phone the field shows once a project is picked
    assert "!bad.length && !needle && !project && (" in src and "!project && 'max-sm:hidden'" in src


def test_an_expired_domain_or_certificate_shows_no_days_left(tmp_path):
    src = (WEB / "features" / "infra" / "shared.tsx").read_text(encoding="utf-8")   # (runtime imports: cut out one helper)
    mod = tmp_path / "days.ts"
    mod.write_text(src[src.index("export function daysLeftShown"):src.index("export function subtitle")], encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, "return [m.daysLeftShown(-12), m.daysLeftShown(-1), m.daysLeftShown(0), m.daysLeftShown(25), m.daysLeftShown(null), m.daysLeftShown(undefined)]")
    assert out == [None, None, 0, 25, None, None]
    assert "daysLeftShown(d.days_left)" in src
    assert "daysLeftShown(d.cert.days_left)" in (WEB / "features" / "infra" / "ResourceDetail.tsx").read_text(encoding="utf-8")


HOSTING = WEB / "features" / "infra" / "hostingLogic.ts"


def test_a_backup_destination_test_result_belongs_to_the_destination_tested(tmp_path):
    # A succeeds late, after B was tested and failed: each name keeps its own result, B never shows A's green message.
    out = _run_ts(tmp_path, HOSTING, """let t = {}
        t = m.recordTest(t, 'A', null)
        t = m.recordTest(t, 'B', null)
        t = m.recordTest(t, 'B', { error: 'denied' })
        t = m.recordTest(t, 'A', { key: 'bk/.check' })
        const again = m.recordTest(t, 'A', null)
        return [t.A, t.B, t.C ?? null, again.A ?? null, again.B]""")
    assert out == [{"key": "bk/.check"}, {"error": "denied"}, None, None, {"error": "denied"}]
    src = (WEB / "features" / "infra" / "HostingPanels.tsx").read_text(encoding="utf-8")
    assert "tests[pick]" in src and "test.data" not in src and "test.error" not in src


def test_a_configured_backup_destination_with_no_keys_left_can_be_switched_off(tmp_path):
    out = _run_ts(tmp_path, HOSTING, "return [m.remoteGone('S3_A', []), m.remoteGone('S3_A', ['S3_B']), m.remoteGone('S3_A', ['S3_A']), m.remoteGone('', []), m.remoteGone(null, ['S3_A'])]")
    assert out == [True, True, False, False, False]
    src = (WEB / "features" / "infra" / "HostingPanels.tsx").read_text(encoding="utf-8")
    # outside the list of destinations, so it shows with no other one to pick; the button sends the empty name
    gone = src[src.index("{gone && ("):src.index("{h.remote && !gone")]
    assert "set.mutate({ name: '' })" in gone and "infra.bk.remoteGone" in gone


def test_a_failed_or_interrupted_job_of_the_infra_panels_can_be_closed_to_try_again():
    jv = (WEB / "features" / "infra" / "JobView.tsx").read_text(encoding="utf-8")
    assert "onClose && !running" in jv     # the close button shows once the job is no longer running
    for f in (WEB / "features" / "infra").glob("*.tsx"):
        for tag in re.findall(r"<JobView\b.*?/>", f.read_text(encoding="utf-8")):
            assert "onClose=" in tag, f"{f.name}: {tag}"     # else the id of a failed job keeps the button of its action disabled
    panels = (WEB / "features" / "infra" / "HostingPanels.tsx").read_text(encoding="utf-8")
    assert "disabled={!!job}" in panels[panels.index("infra-remove") - 300:panels.index("infra-remove")]   # still blocked while it runs


def test_a_double_click_on_a_creation_starts_one_job_and_keeps_following_it(tmp_path):
    out = _run_ts(tmp_path, HOSTING, """const gate = { current: false }, started = []
        let release
        const first = m.startOnce(gate, (r) => { started.push(1); release = r })
        const second = m.startOnce(gate, () => started.push(2))    // the second Enter, before any render
        release()                                                   // the first request failed: one more try is allowed
        const third = m.startOnce(gate, () => started.push(3))
        return [first, second, third, started]""")
    assert out == [True, False, True, [1, 3]]
    new_res = (WEB / "features" / "infra" / "NewResource.tsx").read_text(encoding="utf-8")
    assert "startOnce(gate, (release) => create.mutate(" in new_res and new_res.count("busy={create.isPending}") == 4
    panels = (WEB / "features" / "infra" / "HostingPanels.tsx").read_text(encoding="utf-8")
    assert panels.count("startOnce(gate, (release) =>") == 4   # deploy, back up now, restore, remove


def test_the_ssh_port_of_a_new_server_is_22_only_when_the_field_is_empty(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "infra" / "port.ts", """
        return ['', '  ', '22', '2200', '0', '00', '65535', '65536', '99999', '123456', 'abc', '1e3', '0x16', '-1', '22.5'].map((v) => m.sshPort(v))""")
    assert out == [22, 22, 22, 2200, None, None, 65535, None, None, None, None, None, None, None, None]
    src = (WEB / "features" / "infra" / "ServerConnect.tsx").read_text(encoding="utf-8")
    assert "Number(f.port) || 22" not in src and "sshPort(f.port)" in src
    assert "if (port === null) return setBadPort(true)" in src       # nothing is sent for a refused port


def test_renaming_a_server_sends_once_keeps_what_is_typed_since_and_can_retry_a_failure(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "infra" / "rename.ts", """
        return [m.labelToSend(' Paris III ', 'Paris II', null), m.labelToSend('Paris III', 'Paris II', 'Paris III'),
                m.labelToSend('Paris II', 'Paris II', null), m.labelToSend('   ', 'Paris II', null), m.labelToSend('Paris III', 'Paris II', null),
                m.labelAfterAnswer('Paris IV', 'Paris III', 'Paris III'), m.labelAfterAnswer('Paris III ', 'Paris III', 'Paris III'),
                m.labelAfterAnswer('Paris IV', 'Paris III', null), m.labelAfterAnswer('Paris IV', 'Paris III', 'Paris IV')]""")
    assert out == ["Paris III", None, None, None, "Paris III", "Paris IV", "Paris III", "Paris III", "Paris IV"]   # last: the late answer to an older send
    src = (WEB / "features" / "infra" / "ServerConnect.tsx").read_text(encoding="utf-8")
    body = src[src.index("export function ServerSettings"):src.index("/** Page action")]
    assert "labelToSend(label, r.name, sent.current)" in body and "labelAfterAnswer(typed.current" in body
    assert "onError: () => { if (sent.current === v) sent.current = null }" in body    # a failure can be sent again


def test_a_diagram_over_the_text_size_of_mermaid_is_refused_before_it_is_parsed(tmp_path):
    src = (WEB / "components" / "ui" / "diagram.tsx").read_text(encoding="utf-8")   # (runtime imports: cut out the check)
    mod = tmp_path / "size.ts"
    mod.write_text(src[src.index("export const MAX_TEXT"):src.index("async function render(")], encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const t = (n) => { try { m.refuseTooLong('x'.repeat(n)); return true } catch { return false } }
        return [t(0), t(50000), t(50001), m.MAX_TEXT]""")
    assert out == [True, True, False, 50000]
    assert src.index("refuseTooLong(code)", src.index("async function render(")) < src.index("refuseImages(mermaid, code)", src.index("async function render("))
    assert "refuseTooLong(code)" in src[src.index("async function exportSvg("):src.index("refuseImages(mermaid, code)", src.index("async function exportSvg("))]


def test_a_diagram_is_analyzed_once_before_it_is_drawn(tmp_path):
    """getDiagramFromText (in refuseImages) already throws on code that does not parse: mermaid.parse() only reads the
    config of a code that has a directive or a frontmatter, and a config that would load something refuses the diagram."""
    src = (WEB / "components" / "ui" / "diagram.tsx").read_text(encoding="utf-8")   # (runtime imports: cut out the check)
    assert src.count("mermaid.parse(") == 1
    assert "'fontFamily', 'altFontFamily'" in src
    mod = tmp_path / "images.ts"
    mod.write_text("type Mermaid = any\n" + src[src.index("const unescapeCss"):src.index("/** The CSS without")]
                   + src[src.index("async function refuseImages"):src.index("/** Second net")]
                   + "\nexport { refuseImages }", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """let calls = 0, parses = 0
        const fake = (nodes, config = {}) => ({ parse: async () => { parses++; return { config } }, mermaidAPI: { getDiagramFromText: async (c) => {
          calls++; if (c === 'bad') throw new Error('Parse error'); return { db: { getData: () => ({ nodes }) } } } } })
        const t = async (code, nodes, config) => { try { await m.refuseImages(fake(nodes, config), code); return 'ok' } catch (e) { return e.message } }
        const deep = (v, n) => n ? { a: deep(v, n - 1) } : v
        const r = [await t('graph TD', [{}]), await t('bad', []), await t('graph TD', [{ img: 'x' }]), calls, parses,
          await t('graph LR\\n A --- B', []), parses]
        const d = '%%{init: {}}%%\\ngraph TD'
        r.push(await t(d, [], { theme: 'forest', themeVariables: { primaryColor: '#ff0000' }, sequence: { actorFontFamily: 'Arial' } }))
        for (const v of ['x;background:url(http://a/b)', 'x;background:\\\\75rl(http://a/b)', '@import "x"', 'image-set(x)', '-webkit-image-set(x)'])
          r.push(await t(d, [], { sequence: { messageFontFamily: v } }), await t('---\\nconfig: {}\\n---\\ngraph TD', [], { themeVariables: { fontFamily: v } }))
        r.push(await t(d, [], deep('x', 12)))
        return r""")
    assert out[:7] == ["ok", "Parse error", "image shape", 3, 0, "ok", 0]
    assert out[7] == "ok" and out[8:18] == ["remote config"] * 10 and out[18] == "remote config"


def test_own_text_starting_with_a_quote_mark_is_not_read_back_as_one_more_quote(tmp_path):
    util = (WEB / "pages" / "sessions" / "util.ts").read_text(encoding="utf-8")   # (runtime imports: cut out the quote helpers)
    mod = tmp_path / "quotes.ts"
    mod.write_text(util[util.index("export type QuoteNotes"):util.index("/* ---------------------------------------------------------------- Line diff")],
                   encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const sent = m.quotesMarkdown(['hello']) + '\\n\\n' + m.ownText('> mine\\nmore')
        const r = m.splitQuotes(sent)
        return [r.quotes, r.rest.replace('\\u200b', ''), m.ownText('plain'), m.splitQuotes(m.quotesMarkdown(['a', 'b'])).quotes]""")
    assert out == [["hello"], "> mine\nmore", "plain", ["a", "b"]]


def test_durations_and_tokens_are_rounded_before_they_are_split(tmp_path):
    util = (WEB / "pages" / "sessions" / "util.ts").read_text(encoding="utf-8")   # (it has runtime imports: cut out two helpers)
    pick = lambda a, b: util[util.index(a):util.index(b)]  # noqa: E731
    mod = tmp_path / "fmt.ts"
    mod.write_text(pick("export function fmtTokens", "export function fmtCost")
                   + pick("export function fmtMs", "export function fmtElapsed"), encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, "return [m.fmtMs(119600), m.fmtMs(59600), m.fmtMs(65000), m.fmtTokens(999999), m.fmtTokens(999400)]")
    assert out == ["2 min 0 s", "1 min 0 s", "1 min 5 s", "1.0M", "999k"]


def test_a_claude_artifact_is_embedded_whatever_its_name_and_only_inside_the_files_root(tmp_path):
    util = (WEB / "pages" / "sessions" / "util.ts").read_text(encoding="utf-8")   # (runtime imports: cut out the helpers)
    mod = tmp_path / "artifact.ts"
    mod.write_text(util[util.index("const HTML = "):util.index("function pathsOf")], encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const t = '/root/maxxing/projects/p/topics/t'
        return ['rapport (v2).html', "l'offre.html", './my report.html', '/root/out/a b.html', 'sub/../x.html',
                '~/x.html', '../../../../../../etc/x.html', '../../../../../../../../x.html', '/etc/x.html', 'x.txt'].map((f) => m.claudeArtifactFile('Artifact', { file_path: f }, t, '/root'))""")
    assert out == ["/root/maxxing/projects/p/topics/t/rapport (v2).html", "/root/maxxing/projects/p/topics/t/l'offre.html",
                   "/root/maxxing/projects/p/topics/t/my report.html", "/root/out/a b.html", "/root/maxxing/projects/p/topics/t/x.html",
                   None, None, None, None, None]
    items = (WEB / "pages" / "sessions" / "Items.tsx").read_text(encoding="utf-8")
    body = items[items.index("function ClaudeArtifact("):items.index("export function MessageMedia")]
    assert "artifactPaths(" not in body   # the path is not parsed again (a space or a parenthesis cut it)


def test_a_name_glued_to_a_word_is_not_a_mention():
    src = (WEB / "pages" / "sessions" / "mentions.tsx").read_text(encoding="utf-8")
    assert "(?<!\\\\S)@${label" in src                    # an "@Name" glued to a word (bob@Lea.fr) is no mention


def test_the_initials_of_a_sender_starting_with_an_emoji_are_not_cut_in_half(tmp_path):
    src = (WEB / "features" / "mail" / "shared.tsx").read_text(encoding="utf-8")
    mod = tmp_path / "initials.ts"
    mod.write_text(src[src.index("export function initials"):src.index("const HUES")].replace(
        "a: MailAddress | undefined", "a: any"), encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, "return [m.initials({ name: '😀 Bob' }), m.initials({ name: 'Ann Lee' })]")
    assert out == ["😀B", "AL"]


def test_a_project_colour_named_like_an_object_property_falls_back_to_zinc(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts",
                  "return ['constructor', '__proto__', 'toString', 'blue'].map((c) => m.projectColor(c))")
    zinc, blue = "oklch(0.6 0.01 286)", "oklch(0.62 0.185 258)"
    assert out == [zinc, zinc, zinc, blue]


def test_the_navigation_list_keeps_its_identity_between_renders():
    """useNav() is a dependency of the palette's lists: a new array on each render rebuilds them on each key typed."""
    src = (WEB / "components" / "shell" / "nav.ts").read_text(encoding="utf-8")
    pages = src[src.index("function usePages()"):src[src.index("function usePages()"):].index("\n}\n") + src.index("function usePages()")]
    assert "React.useMemo(() => {" in pages and pages.rstrip().endswith("}, [s])")
    nav = src[src.index("export function useNav()"):src.index("export function useNavEntries()")]
    assert "React.useMemo(() => orderNav(pages, order), [pages, order])" in nav


def test_a_voice_call_only_renders_for_the_audio_level_while_its_meter_is_shown():
    """The component is not run here: its level callback must go through the flag set by the meter's own condition."""
    src = (WEB / "features" / "voice" / "VoiceCall.tsx").read_text(encoding="utf-8")
    assert "level: (l: number) => setLevel(l)" not in src
    assert "level: (l: number) => meterOn.current && setLevel(l)" in src
    assert "meterOn.current = useMediaQuery('(min-width: 640px)') && (phase === 'listening' || phase === 'hearing')" in src
    assert "<LevelMeter level={level} className=\"h-4 max-sm:hidden\" />" in src      # sm and up: the media query above


def test_a_voice_call_failure_reads_the_message_the_server_sends(tmp_path):
    src = (WEB / "features" / "voice" / "call" / "api.ts").read_text(encoding="utf-8")
    mod = tmp_path / "failure.ts"
    mod.write_text(src[src.index("async function failure"):src.index("/** One exchange")].replace(
        "async function failure", "export async function failure"), encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """
        const res = (status, body) => new Response(JSON.stringify(body), { status })
        return [await m.failure(res(413, { error: 'too_large', message: 'audio too long' })),
                await m.failure(res(422, { detail: { message: 'old shape' } })),
                await m.failure(new Response('<html>', { status: 502 }))]""")
    assert out == ["audio too long", "old shape", "HTTP 502"]


def test_a_remote_picture_without_slashes_still_waits_for_a_click(tmp_path):
    """`http:evil.com/p.png` is absolute for a browser on an https page: remote, like `https://…` and `//…`."""
    src = (WEB / "components" / "ui" / "markdown.tsx").read_text(encoding="utf-8")
    rx = re.search(r"^const EXTERNAL = (/.+/i)$", src, re.M)[1]
    mod = tmp_path / "ext.ts"
    mod.write_text(f"export const EXTERNAL = {rx}\n", encoding="utf-8")
    out = _run_ts(tmp_path, mod, """return ['http:evil.com/?d=1', 'HTTPS:evil.com', 'https://evil.com', '//evil.com',
        '/\\\\evil.com', '/sessions', '/api/files/raw?p=a.png', 'img/a.png', '#top'].map((u) => m.EXTERNAL.test(u))""")
    assert out == [True, True, True, True, True, False, False, False, False]


def test_only_the_widget_itself_speaks_to_the_page_that_frames_it(tmp_path):
    """A link in widget.html can load another site INTO the frame (same window, origin 'null'): without the key of
    the mount from the fragment, its messages are ignored and it gets no data."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "widgetKey.ts", """const a = m.frameKey(), b = m.frameKey()
        const s = m.newFrame(), seen = []
        m.frameLoaded(s); seen.push(m.ours(s)); m.frameHello(s); seen.push(m.ours(s))      // load, then the ping's hello
        m.frameBye(s); seen.push(m.ours(s)); m.frameLoaded(s); seen.push(m.ours(s))         // a link: a foreign page
        m.frameHello(s); m.frameLoaded(s); seen.push(m.ours(s)); m.frameHello(s); seen.push(m.ours(s))   // Back
        return [/^[0-9a-f]{32}$/.test(a), a !== b, seen]""")
    assert out == [True, True, [False, True, False, False, False, True]]
    src = (WEB / "pages" / "dashboard" / "HtmlWidget.tsx").read_text(encoding="utf-8")
    assert "if (m.key !== key) return" in src and "vars: themeVars(), key }" in src
    assert src.count("ours(seen.current) &&") == 2                 # data and theme
    assert "postMessage({ mx: 'ping' }, '*')" in src and src.count("win.postMessage(") == 2   # replies only via mayReply
    from maxxing.api.extensions import WIDGET_BRIDGE
    assert "K=String(init.key||'')" in WIDGET_BRIDGE and "post({mx:'hello'})" in WIDGET_BRIDGE
    assert "if(m.mx==='ping')post({mx:'hello'})" in WIDGET_BRIDGE and "post({mx:'bye'})" in WIDGET_BRIDGE
    assert "parent.postMessage(m,'*')" in WIDGET_BRIDGE and WIDGET_BRIDGE.count("parent.postMessage") == 1


def test_a_widget_answer_never_reaches_a_page_that_replaced_the_widget(tmp_path):
    """An api / app answer comes back after an await: only the document that asked gets it."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "widgetKey.ts", """const r = []
        let s = m.newFrame(); m.frameLoaded(s); m.frameHello(s)
        const asked = s.gen; m.frameBye(s); r.push(m.mayReply(s, asked)); m.frameLoaded(s); r.push(m.mayReply(s, asked))
        m.frameHello(s); m.frameLoaded(s); m.frameHello(s); r.push(m.mayReply(s, asked))     // Back: a new widget document
        s = m.newFrame(); m.frameHello(s); const early = s.gen          // the widget asks before its own load event
        m.frameLoaded(s); r.push(m.mayReply(s, early)); m.frameHello(s); r.push(m.mayReply(s, early))
        return r""")
    assert out == [False, False, False, False, True]


def test_a_link_to_a_chat_that_is_gone_keeps_the_team_header():
    """?chat=<gone> (a group left, an old notification): the chat cannot load, the page still has its header (title,
    New chat, and on a phone the button to the list and the menu)."""
    src = (WEB / "features" / "team" / "TeamPage.tsx").read_text(encoding="utf-8")
    assert "const known = !chatId || !team || team.chats.some((c) => c.id === chatId)" in src
    assert "{(!chatId || !known || (isError && !team)) && <PageHeader" in src


def test_a_dictation_cancelled_then_started_again_while_asking_leaves_no_mic_on(tmp_path):
    """start(); cancel(); start(); then the permission comes: one recorder only, the first stream is given back."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = (WEB / "features" / "voice" / "recorder.ts").read_text(encoding="utf-8")
    (tmp_path / "rec.ts").write_text(src.replace("from 'react'", "from './react.mjs'").replace("from './mic'", "from './mic.mjs'"))
    (tmp_path / "react.mjs").write_text(
        "export const useState = (v) => [v, () => {}]\nexport const useRef = (v) => ({ current: v })\n"
        "export const useCallback = (f) => f\nexport const useEffect = () => {}\n")
    (tmp_path / "mic.mjs").write_text(
        "export const asks = []\nexport const openMic = () => new Promise((res) => asks.push(res))\n")
    (tmp_path / "main.mjs").write_text("""
import { useRecorder } from './rec.ts'
import { asks } from './mic.mjs'
const recorders = []
globalThis.window = { isSecureContext: true, setInterval: () => 1, clearInterval() {} }
Object.defineProperty(globalThis, 'navigator', { value: { mediaDevices: { getUserMedia() {} } }, configurable: true })
globalThis.MediaRecorder = class { constructor(s) { this.state = 'inactive'; this.stream = s; recorders.push(this) }
  start() { this.state = 'recording' } stop() { this.state = 'inactive'; this.onstop?.() } requestData() {} }
globalThis.requestAnimationFrame = () => 0
globalThis.cancelAnimationFrame = () => {}
const stream = () => { const s = { on: true, getTracks: () => [{ stop: () => { s.on = false } }] }; return s }
const r = useRecorder()
const first = r.start(); r.cancel(); const second = r.start()
const a = stream(), b = stream()
asks[0](a); asks[1](b)
await first; await second
console.log(JSON.stringify({ recorders: recorders.length, firstOn: a.on, secondOn: b.on, records: recorders[0]?.stream === b }))
""")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"recorders": 1, "firstOn": False, "secondOn": True, "records": True}


def test_both_sidebars_dragged_wide_still_leave_the_page_its_room(tmp_path):
    """Sidebars dragged to 440 + 520 px: on a 1024 px window the page kept 48 px. Now it keeps MAIN_MIN (480)."""
    out = _run_ts(tmp_path, WEB / "components" / "shell" / "barWidths.ts", """
        const S = {min: 220, max: 440}, T = {min: 220, max: 520}
        return [1024, 1100, 1280, 1920, 700].map((vw) => {
          const side = Math.min(440, m.sideMax(vw, S, T)), second = Math.min(520, m.secondMax(vw, side, T))
          return [side, second, vw - side - second]
        })""")
    assert out == [[324, 220, 480], [400, 220, 480], [440, 360, 480], [440, 520, 960], [220, 220, 260]]
    for f, call in (("Sidebar.tsx", "sideMax(useViewportWidth(), SIDEBAR_W, SECOND_W)"),
                    ("PageList.tsx", "secondMax(useViewportWidth(), left, SECOND_W)")):
        src = (WEB / "components" / "shell" / f).read_text(encoding="utf-8")
        assert call in src and "max={maxW}" in src, f


def test_a_relative_date_that_is_not_a_number_is_empty_not_a_crash(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", """return [undefined, NaN, 'x', null, Infinity].map((v) => m.fmtRelative(v, 'en', 1000))
        .concat([m.fmtRelative(1000 - 7200, 'en', 1000)])""")
    assert out == ["", "", "", "", "", "2 hr. ago"]


def test_a_member_stopped_in_a_group_message_is_not_shown_as_a_recipient(tmp_path):
    src = (WEB / "features" / "agents" / "mentions.tsx").read_text(encoding="utf-8")
    mod = tmp_path / "named.ts"
    mod.write_text(src[src.index("const ALL_WORDS"):src.index("/** A member (null = @all) as a chip")]
                   .replace("export function useMentionMap", "function useMentionMap_")
                   .replace("export type MentionMap = Map<string, AgentGroupMember | null>", "type MentionMap = Map<string, any>")
                   .replace("AgentGroupMember", "any"), encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const bob = { handle: 'bob' }, ann = { handle: 'ann' }
        const map = new Map([['all', null], ['bob', bob], ['ann', ann]])
        return ['stop @Bob', 'stop @bob and @ann, go', '@bob please', 'nonstop @bob',
          '@all stop @bob', '@bob stop @bob', 'stop @all', '@all stop @all', '@bob @ann stop @all'].map((t) => m.namedIn(t, map, [bob, ann]).map((x) => x.handle))""")
    assert out == [[], ["ann"], ["bob"], ["bob"], ["ann"], [], [], [], []]


def test_the_domain_bar_is_only_offered_for_hosts_the_server_accepts_as_a_site(tmp_path):
    src = (WEB / "features" / "browser" / "DomainBar.tsx").read_text(encoding="utf-8")
    mod = tmp_path / "host.ts"
    mod.write_text(src[src.index("function hostOf"):src.index("export function DomainBar")].replace("function hostOf", "export function hostOf"),
                   encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    urls = ["http://127.0.0.1:8080/", "http://10.0.0.5/", "http://[::1]/", "http://localhost/", "https://com/", "http://127.1/", "http://nas.local/", "http://box.home.arpa/",
            "https://" + "a" * 60 + "." + "b" * 60 + "." + "c" * 60 + "." + "d" * 60 + "." + "e" * 20 + ".com/",
            "https://Shop.Example.com./x", "file:///etc/passwd"]
    out = _run_ts(run, mod, f"return {json.dumps(urls)}.map((u) => m.hostOf(u))")
    assert out == [""] * 9 + ["shop.example.com", ""]


def test_the_browser_status_is_read_again_while_its_setup_runs(tmp_path):
    src = (WEB / "lib" / "queries" / "browser.ts").read_text(encoding="utf-8")
    hook = src[src.index("export function useBrowserStatus"):]
    hook = hook[:hook.index("\n}\n")]
    m = re.search(r"refetchInterval: (\(q\) => [^\n]*?) \}\)", hook)
    assert m, hook                                         # the interval looks at the status it holds
    mod = tmp_path / "poll.ts"
    mod.write_text(f"export const interval = (every?: number): any => {m.group(1)}\n", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const q = (running) => ({ state: { data: running === null ? undefined : { setup: { running } } } })
        return [m.interval()(q(true)), m.interval()(q(false)), m.interval()(q(null)), m.interval(5000)(q(false))]""")
    assert out == [2000, False, False, 5000]


def test_a_connection_wait_that_is_not_whole_minutes_is_shown_in_seconds(tmp_path):
    src = (WEB / "features" / "browser" / "BrowserFeature.tsx").read_text(encoding="utf-8")
    m = re.search(r"pick\('exit_wait_s', (\(n\) => [^\n]*?)\)\}\n", src)
    assert m
    fmt = (WEB / "lib" / "format.ts").read_text(encoding="utf-8")
    mod = tmp_path / "wait.ts"
    mod.write_text(fmt[fmt.index("export function fmtDuration"):fmt.index("// Intl formatters")]
                   + f"const minutes = (n: number) => n + ' min'\nexport const label = {m.group(1)}\n", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, "return [0, 20, 60, 150, 180, 200, 900].map((n) => m.label(n))")
    assert out == ["0 min", "20s", "1 min", "2m 30s", "3 min", "3m 20s", "15 min"]


def test_the_cron_editor_accepts_the_budgets_the_server_accepts(tmp_path):
    src = (WEB / "features" / "crons" / "CronEditor.tsx").read_text(encoding="utf-8")
    m = re.search(r"f\.budget\.trim\(\) && !\((Number\(f\.budget\) >= [\d.]+ && Number\(f\.budget\) <= \d+)\)", src)
    assert m
    mod = tmp_path / "budget.ts"
    mod.write_text(f"export const ok = (b: string) => !(!({m.group(1).replace('f.budget', 'b')}))\n", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, "return ['0.001', '0.005', '0.01', '10000', '0.0005', '10001', 'x'].map((b) => m.ok(b))")
    assert out == [True, True, True, True, False, False, False]     # crons.py: 0.001 <= budget <= 10000 (or none)
    assert "min={0.001}" in src                            # the field's own bound agrees


def test_a_quick_add_made_only_of_tokens_is_refused_before_the_server(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", "return m.parseQuickAdd('#bug ^fri', [], '2026-11-25').title")
    assert out.strip() == ""                               # nothing left for a title
    page = (WEB / "pages" / "tasks" / "index.tsx").read_text(encoding="utf-8")
    add = page[page.index("const addParsed"):page.index("const endOf")]
    assert add.index("if (!p.title.trim())") < add.index("create.mutateAsync") and "tasks.titleRequired" in add
    for form in ("Board.tsx", "Calendar.tsx"):              # a refused add keeps the text, no unhandled rejection
        src = (WEB / "features" / "tasks" / form).read_text(encoding="utf-8")
        assert "await onAdd(text)\n" in src and "} catch {" in src[src.index("await onAdd(text)"):][:200]


def test_the_source_headings_are_the_ones_the_preview_draws(tmp_path):
    src = (WEB / "features" / "files" / "readPos.ts").read_text(encoding="utf-8")
    mod = tmp_path / "headings.ts"
    mod.write_text(src[src.index("export function sourceHeadings"):src.index("/** Heading index + progress")], encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    cases = ["# A\ntext\n\nTitle\n=====\n\n## B",                 # setext headings count
             "Para\nmore\n---\n\n# C",                            # ... on the first line of their paragraph
             "````\n```\n# no\n````\n# yes",                      # a shorter fence does not close a longer one
             "```js\n# no\n```js\n# still no\n```\n# yes",        # nor one with an info text
             "~~~\n# no\n```\n~~~\n# yes",                        # nor one of the other character
             "- a\nb\n---\n# H",                                  # a list's line underlined: a rule
             "***\n---\nP\n==="]                                  # rules are no paragraph
    out = _run_ts(run, mod, f"return {json.dumps(cases)}.map((c) => m.sourceHeadings(c))")
    assert out == [[1, 4, 7], [1, 5], [5], [6], [5], [4], [3]]


def _read_pos_module(tmp_path: Path, name: str) -> None:
    src = (WEB / "features" / "files" / "readPos.ts").read_text(encoding="utf-8")
    body = src[src.index("const KEY = "):src.index("/** 1-based line numbers")]
    head = "type ReadPos = { view: 'src' | 'md'; frac: number; line?: number; block?: { i: number; r: number }; h?: { i: number; within: number } }\n"
    (tmp_path / f"{name}.ts").write_text(head + body, encoding="utf-8")


def test_a_tab_reopening_a_file_gets_the_position_another_tab_saved_since(tmp_path):
    for name in ("a", "b"):                                   # two tabs: two copies of the module, one localStorage
        _read_pos_module(tmp_path, name)
    out = _run_main(tmp_path, """
const store = {}
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => void (store[k] = v) }
const wait = (ms) => new Promise((r) => setTimeout(r, ms))
const A = await import('./a.ts')
const B = await import('./b.ts')
const out = {}
A.setReadPos('/x', { view: 'md', frac: 0.1 })
await wait(500)
out.loaded = A.getReadPos('/x').frac          // tab A has loaded its table
await wait(5)
B.getReadPos('/x')
B.setReadPos('/x', { view: 'md', frac: 0.9 })  // tab B reads further
await wait(500)
out.afterB = A.getReadPos('/x').frac           // tab A reopens the file
await wait(5)
A.setReadPos('/x', { view: 'md', frac: 0.95 }) // a position of A not saved yet (400 ms): newer, it wins
out.pending = A.getReadPos('/x').frac
await wait(500)
out.saved = JSON.parse(store['mx-read-pos'])['/x'].frac
out.none = A.getReadPos('/nothing')
""")
    assert out == {"loaded": 0.1, "afterB": 0.9, "pending": 0.95, "saved": 0.95, "none": None}


def test_ordered_choices_are_sent_one_at_a_time_and_the_last_one_stays_shown(tmp_path):
    # Settings -> System "Seen" then undo, and the profile name then colour: a late answer or an old failure
    # used to put an older state back in the cache (and the next edit saved it again)
    qcore = WEB.parent / "node_modules" / "@tanstack" / "query-core" / "build" / "modern" / "index.js"
    if not qcore.exists():
        pytest.skip("web dependencies not installed")
    shutil.copy(WEB / "lib" / "queries" / "ordered.ts", tmp_path / "ordered.ts")
    out = _run_main(tmp_path, f"""
const {{ QueryClient, MutationObserver }} = await import({json.dumps(qcore.as_uri())})
const {{ orderedOptions }} = await import('./ordered.ts')
const wait = (ms = 5) => new Promise((r) => setTimeout(r, ms))
async function run(failFirst) {{
  const qc = new QueryClient()
  let server = {{ seen: false }}
  const sent = [], gates = []
  qc.setQueryData(['h'], {{ seen: false }})
  qc.setQueryDefaults(['h'], {{ queryFn: async () => ({{ ...server }}), staleTime: Infinity }})
  const o = orderedOptions(qc, 'h-seen', ['h'], (seen) => () => ({{ seen }}))
  const send = (seen) => new Promise((res, rej) => {{ const i = sent.push(seen); gates.push(() => (failFirst && i === 1 ? rej(new Error('x')) : ((server = {{ seen }}), res({{ seen }})))) }})
  const obs = () => new MutationObserver(qc, {{ ...o, mutationFn: send }})
  const seenNow = () => qc.getQueryData(['h']).seen
  qc.getQueryCache().build(qc, {{ queryKey: ['h'] }})
  obs().mutate(true).catch(() => {{}}); await wait()
  obs().mutate(false).catch(() => {{}}); await wait()
  const mid = {{ sent: [...sent], shown: seenNow() }}
  gates[0](); await wait()                       // the first answer arrives late, after the second choice
  const afterFirst = {{ sent: [...sent], shown: seenNow() }}
  gates[1](); await wait(30)
  return {{ mid, afterFirst, final: seenNow(), server: server.seen }}
}}
const out = {{ ok: await run(false), failed: await run(true) }}
""")
    for k in ("ok", "failed"):
        assert out[k]["mid"] == {"sent": [True], "shown": False}                 # one request at a time, the choice shows
        assert out[k]["afterFirst"]["sent"] == [True, False] and out[k]["afterFirst"]["shown"] is False
        assert out[k]["final"] is False and out[k]["server"] is False
    assert "orderedOptions" in (WEB / "lib" / "queries" / "system.ts").read_text(encoding="utf-8")


def test_the_profile_is_saved_one_request_at_a_time_and_read_again_at_the_end():
    src = (WEB / "lib" / "queries" / "settings.ts").read_text(encoding="utf-8")
    body = src[src.index("export function useSaveProfile()"):][:600]
    assert "orderedOptions<Profile, Profile>(qc, 'profile-save', qk.profile" in body and "setQueryData(qk.profile, p)" not in body


def test_the_reading_position_is_saved_when_the_page_is_hidden_or_left_within_400_ms(tmp_path):
    _read_pos_module(tmp_path, "a")
    out = _run_main(tmp_path, """
const store = {}
const on = {}
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => void (store[k] = v) }
globalThis.window = { addEventListener: (n, f) => (on[n] = f) }
globalThis.document = { visibilityState: 'visible', addEventListener: (n, f) => (on[n] = f) }
const A = await import('./a.ts')
const out = {}
A.setReadPos('/x', { view: 'md', frac: 0.4 })
on.visibilitychange()                                  // still visible: nothing yet
out.visible = store['mx-read-pos'] ?? null
document.visibilityState = 'hidden'
on.visibilitychange()
out.hidden = JSON.parse(store['mx-read-pos'])['/x'].frac
A.setReadPos('/y', { view: 'md', frac: 0.7 })
on.pagehide()                                          // a reload right after the scroll
out.left = JSON.parse(store['mx-read-pos'])['/y'].frac
""")
    assert out == {"visible": None, "hidden": 0.4, "left": 0.7}


def test_the_reading_position_waits_for_a_slow_page_whatever_the_screen_rate(tmp_path):
    src = (WEB / "features" / "files" / "readPos.ts").read_text(encoding="utf-8")
    (tmp_path / "w.ts").write_text(src[src.index("export function whenRendered"):], encoding="utf-8")
    out = _run_main(tmp_path, """
const { whenRendered } = await import('./w.ts')
// a screen of `hz` frames a second, a page that shows up `at` ms after the start (state(t) -> what is in the page)
function run(hz, state, stopAt = 30000) {
  let t = 0, queue = null, done = null, id = 0
  const env = { raf: (f) => ((queue = f), ++id), cancel: () => (queue = null), now: () => t }
  const cancel = whenRendered(() => state(t), () => (done ??= t), env)
  while (queue && t < stopAt && done === null) { const f = queue; queue = null; t += 1000 / hz; f() }
  return done === null ? null : Math.round(done)
}
const out = {
  slow120: run(120, (t) => (t >= 1500 ? 'rendered' : 'none')),
  slow60: run(60, (t) => (t >= 1500 ? 'rendered' : 'none')),
  veryLate: run(120, (t) => (t >= 12000 ? 'rendered' : 'none')),
  empty: run(120, () => 'empty'),
  emptyThenText: run(120, (t) => (t >= 1500 ? 'rendered' : 'empty')),
  never: run(60, () => 'none', 20000),
}
""")
    assert 1500 <= out["slow120"] < 1520 and 1500 <= out["slow60"] < 1520 and out["emptyThenText"] == out["slow120"]
    assert 12000 <= out["veryLate"] < 12600                    # past the patience it still looks, a little less often
    assert 10000 <= out["empty"] < 10020                       # a document with nothing in it: restored after the patience
    assert out["never"] is None                                # nothing was drawn: never "restored", never saved over


def test_the_team_chat_name_keeps_its_room_next_to_the_header_buttons():
    chat = (WEB / "features" / "team" / "Chat.tsx").read_text(encoding="utf-8")
    head = chat[chat.index("function ChatHeader"):]
    assert head.count("min-w-24 flex-1") == 2                 # a dm and a group: never squashed to 0 px
    page = (WEB / "features" / "team" / "TeamPage.tsx").read_text(encoding="utf-8")
    assert "newChat('max-xl:sr-only')" in page and "max-xl:sr-only\">{t('team.toBubble')}" in page


REACT_STUB = """const slot = (init) => { const R = globalThis.__R, k = R.i++; if (!(k in R.s)) R.s[k] = init(); return [R, k] }
export function useRef(v) { if (!globalThis.__R) return { current: v }; const [R, k] = slot(() => ({ current: v })); return R.s[k] }
export function useState(v) {                      // a real slot per call when a test sets globalThis.__R
  if (!globalThis.__R) return [typeof v === 'function' ? v() : v, () => {}]
  const [R, k] = slot(() => (typeof v === 'function' ? v() : v))
  return [R.s[k], (n) => { R.s[k] = typeof n === 'function' ? n(R.s[k]) : n }]
}
export function useEffect(f) { f() }
export function useLayoutEffect(f) { f() }
export function createContext(v) { return { value: v } }
export function useContext(c) { return c.value }
"""


def _run_ts_stubbed(tmp_path: Path, source: Path, script: str, prelude: str = "", swap: dict | None = None):
    """_run_ts for a module that imports React (a stub running effects at once) or an `@/` module (`swap`: its
    import line -> a replacement); `prelude` runs before the import (globals such as window, localStorage)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    text = source.read_text(encoding="utf-8")
    for old, new in (swap or {}).items():
        assert old in text, old
        text = text.replace(old, new)
    (tmp_path / "node_modules/react").mkdir(parents=True, exist_ok=True)
    (tmp_path / "node_modules/react/package.json").write_text('{"name": "react", "type": "module", "main": "index.js"}')
    (tmp_path / "node_modules/react/index.js").write_text(REACT_STUB)
    (tmp_path / "mod.ts").write_text(text, encoding="utf-8")
    (tmp_path / "pre.mjs").write_text(prelude, encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        "import './pre.mjs'\nconst load = (q = '') => import('./mod.ts' + q)\nconst m = await load()\n"
        f"console.log(JSON.stringify(await (async () => {{ {script} }})()))\n", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_toggle_shortcut_held_down_runs_once(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "commands/shortcuts.ts", """
      const ev = (o) => ({ key: 'p', shiftKey: true, ctrlKey: false, metaKey: false, altKey: false, isComposing: false,
        defaultPrevented: false, repeat: false, target: { tagName: 'BODY', closest: () => null }, preventDefault() {}, ...o })
      let toggled = 0, zoom = 0
      m.useHotkey('shift+p', () => toggled++, { repeat: false })
      m.useHotkey('+', () => zoom++)
      const fire = (e) => globalThis.L.forEach((f) => f(e))
      fire(ev({})); for (let i = 0; i < 7; i++) fire(ev({ repeat: true }))
      fire(ev({ key: '+' })); fire(ev({ key: '+', repeat: true }))
      return [toggled, zoom]""", prelude="globalThis.L = []\nglobalThis.window = { addEventListener: (_, f) => L.push(f), "
                                         "removeEventListener() {} }\n",
      swap={"import { hotkeySeq } from './hotkeyMatch'\n": (WEB / "commands/hotkeyMatch.ts").read_text(encoding="utf-8")})
    assert out == [1, 2]                                  # zoom keys still repeat


def test_a_row_back_before_its_exit_ends_is_shown_again(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "lib/presence.ts", """
      let cancelled = false
      const el = { inert: false, offsetLeft: 1, offsetTop: 2, offsetWidth: 3, offsetHeight: 4,
        style: { pointerEvents: '', position: 'relative', left: '', top: '', width: '', height: '', margin: '', zIndex: '' },
        animate: () => ({ cancel: () => { cancelled = true } }) }
      m.animateOut(el, 'y')
      const out = { inert: el.inert, position: el.style.position }
      m.animateBack(el)
      return [out, el.inert, el.style.position, el.style.pointerEvents, el.style.width, cancelled]""",
                          prelude="globalThis.window = { matchMedia: () => ({ matches: false }) }\n")
    assert out == [{"inert": True, "position": "absolute"}, False, "relative", "", "", True]


def test_rows_that_left_a_list_without_an_exit_animation_are_forgotten(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "lib/presence.ts", """
      const R = globalThis.__R = { i: 0, s: {} }
      const show = (items, ms) => { let o; for (let n = 0; n < 2; n++) { R.i = 0; o = m.usePresence(items, (x) => x, ms) } return o }
      show(['a'], 0)
      for (let i = 0; i < 2000; i++) show(['row' + i], 0)       // a filter replacing the row at each key
      const hidden = show([], 0), back = show(['row1999'], 0)
      const remembered = Object.values(R.s).map((v) => v.current).find((v) => v instanceof Map)       // the first Map ref: the keys shown once
      return [remembered.size, hidden.length, back.map((r) => r.appear)]""",
                          prelude="globalThis.window = { matchMedia: () => ({ matches: false }) }\n")
    assert out == [1, 0, [False]]                         # one key kept, nothing animated


def test_unreadable_local_preferences_do_not_drop_the_auth_answer_of_the_first_page(tmp_path):
    """index.html starts /api/auth/state; a storage that throws or a truncated mx-ui must not turn the answer into null
    (the bundle would ask again, and "Server unreachable" if the network dropped meanwhile)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    html = (WEB.parent / "index.html").read_text(encoding="utf-8")
    code = html[html.index("window.__mxAuth = fetch("):html.index("return null; });", html.index("window.__mxAuth = fetch(")) + len("return null; });")]
    (tmp_path / "main.mjs").write_text("""
const answer = { authenticated: true, look: { theme: 'dark', accent: 'blue', tint: 'x' } }
const out = {}
for (const mode of ['ok', 'refused', 'truncated']) {
  const root = { classList: { toggle() {} }, dataset: {} }
  globalThis.window = {}
  globalThis.document = { documentElement: root }
  globalThis.matchMedia = () => ({ matches: false })
  globalThis.fetch = async () => ({ ok: true, json: async () => answer })
  globalThis.localStorage = { getItem: () => { if (mode === 'refused') throw new Error('denied'); return mode === 'truncated' ? '{"state":{"th' : '{}' } }
  new Function(%s)()
  out[mode] = [(await window.__mxAuth) === answer, root.dataset.accent ?? null]
}
console.log(JSON.stringify(out))
""" % json.dumps(code), encoding="utf-8")
    r = subprocess.run([node, "main.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"ok": [True, "blue"], "refused": [True, None], "truncated": [True, None]}


def test_the_router_prefetches_a_page_only_once_the_session_is_confirmed(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "lib/boot.ts", """
      const calls = []
      globalThis.calls = calls
      const qc = (auth) => ({ getQueryData: (k) => (k.join() === 'auth,state' ? auth : undefined) })
      const run = (auth) => { calls.length = 0; m.prefetchWhenSignedIn(qc(auth), '/sessions', '?session=a'); return calls.length }
      return [run(undefined), run({ authenticated: false }), run({ authenticated: true, setup_required: true, onboarding_completed: true }),
              run({ authenticated: true, onboarding_completed: false }), run({ authenticated: true, onboarding_completed: true })]""",
                          swap={"import { prefetchPageData, prefetchShell } from '@/pages/pageData'": "const prefetchPageData = () => globalThis.calls.push(1), prefetchShell = () => {}",
                                "import { qk } from '@/lib/queries/keys'": "const qk = { authState: ['auth', 'state'] }"})
    assert out == [0, 0, 0, 0, 1]                         # unknown / expired / setup / onboarding: nothing; signed in: it preloads
    routes = (WEB / "routes.tsx").read_text(encoding="utf-8")
    assert "prefetchWhenSignedIn(client," in routes and "prefetchPageData" not in routes


def test_media_positions_of_two_tabs_are_merged_not_erased(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "features/files/mediaMemory.ts", """
      const b = await load('?tab-b')
      m.resumePos('x', 100); b.resumePos('y', 100)            // each tab reads the (empty) key once
      m.setMediaPos('a', 40); await new Promise((r) => setTimeout(r, 1100))
      b.setMediaPos('b', 50); await new Promise((r) => setTimeout(r, 1100))
      m.clearMediaPos('a'); await new Promise((r) => setTimeout(r, 1100))
      return Object.entries(JSON.parse(globalThis.S.get('mx-media-pos'))).filter(([, v]) => v.t >= 0).map(([k]) => k)""",
                          prelude="const s = new Map()\nglobalThis.S = { get: (k) => s.get(k) ?? null, "
                                  "set: (k, v) => s.set(k, v) }\n",
                          swap={"import { store } from '@/lib/utils'": "const store = globalThis.S"})
    assert out == ["b"]                                   # b's position kept, the one cleared in a stays cleared


def test_a_media_position_cleared_in_one_tab_is_not_brought_back_by_another(tmp_path):
    # tab B still held the position cleared in A (the video watched to its end): B's next write stored it again
    out = _run_ts_stubbed(tmp_path, WEB / "features/files/mediaMemory.ts", """
      const flush = () => globalThis.window.dispatchEvent(new Event('pagehide'))
      const b = await load('?tab-b')
      m.setMediaPos('v', 120); flush()
      const before = b.resumePos('v', 600)                    // B opens the video: reads the key
      await new Promise((r) => setTimeout(r, 5))
      m.clearMediaPos('v'); flush()                           // watched to the end in A
      await new Promise((r) => setTimeout(r, 5))
      b.setMediaPos('other', 50); flush()                     // B saves another file
      const c = await load('?tab-c')                          // a tab opened afterwards
      return [before, c.resumePos('v', 600), b.resumePos('v', 600)]""",
                          prelude="const s = new Map()\nglobalThis.S = { get: (k) => s.get(k) ?? null, "
                                  "set: (k, v) => s.set(k, v) }\nglobalThis.window = new EventTarget()\n",
                          swap={"import { store } from '@/lib/utils'": "const store = globalThis.S"})
    assert out == [120, None, None]


def test_a_tab_already_open_resumes_where_another_tab_left_the_file(tmp_path):
    # tab A read the key once at load: a position B saved afterwards was unknown to A until A wrote something
    out = _run_ts_stubbed(tmp_path, WEB / "features/files/mediaMemory.ts", """
      const flush = () => globalThis.window.dispatchEvent(new Event('pagehide'))
      const b = await load('?tab-b')
      const before = m.resumePos('x', 600)                    // A already loaded
      b.setMediaPos('x', 300); flush()                        // watched up to 300 s in B
      return [before, m.resumePos('x', 600)]""",
                          prelude="const s = new Map()\nglobalThis.S = { get: (k) => s.get(k) ?? null, "
                                  "set: (k, v) => s.set(k, v) }\nglobalThis.window = new EventTarget()\n",
                          swap={"import { store } from '@/lib/utils'": "const store = globalThis.S"})
    assert out == [None, 300]


def test_a_long_pasted_quick_add_normalizes_each_project_name_once(tmp_path):
    """The quick add is parsed at every key: the project names are normalized once per parse, not per @word."""
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", """let reads = 0
        const projects = Array.from({ length: 30 }, (_, i) => {
          const p = { id: 'p' + i }
          Object.defineProperty(p, 'name', { get: () => { reads++; return 'Project ' + i } })
          return p
        })
        const r = m.parseQuickAdd('@ab '.repeat(25000) + '@project-7 x', projects, '2026-11-25')
        return [reads, r.project_id, r.title.length]""")
    assert out[0] <= 60 and out[1] == "p7" and out[2] == len("@ab " * 25000 + "x")


def test_the_spreadsheet_filter_follows_a_deferred_query_on_precomputed_rows():
    """The Filter field of a sheet: rows lowered once per sheet, the table filtered on a deferred value (not at each key)."""
    src = (WEB / "features" / "files" / "docs.tsx").read_text(encoding="utf-8")
    view = src[src.index("function SheetsView"):src.index("const open = (i: number)")]
    assert "React.useDeferredValue(q)" in view and "[rows, query])" in view
    assert "lows.current?.rows !== rows" in view and "c.toLowerCase()" not in view


def test_plain_text_trims_stay_linear_on_long_runs_of_blanks(tmp_path):
    """« Copy as plain text » on a file with a long run of spaces or empty lines that is not at its end: no freeze."""
    out = _html_to_text(tmp_path, "return h('body', {}, h('pre', {}, ' '.repeat(100000)), h('p', {}, 'end'))", """
        const t0 = Date.now()
        const blanks = ' '.repeat(100000), lines = '\\n'.repeat(100000)
        const r = [edges('a' + blanks + 'b  '), oneLine('a' + blanks + 'b\\n  \\n c'), cutEnd('x' + blanks + 'y' + blanks, (c) => c === ' '),
                   endBreaks('a' + lines + 'b' + lines).toString(), run()]
        return [r[0].length, r[1].slice(-5), r[2].length, r[3], r[4].trim(), Date.now() - t0 < 3000]""")
    assert out == [100002, "  b c"[-5:], 100002, "100000", "end", True]


def _md_light(tmp_path: Path, body: str):
    src = (WEB / "features" / "files" / "plainText.ts").read_text(encoding="utf-8")
    part = src[src.index("// Trims written as loops"):src.index("/** Above this size")] + \
        src[src.index("/** A longer line"):src.index("const mdBlocks")]
    (tmp_path / "main.ts").write_text(part + f"\nconsole.log(JSON.stringify((() => {{ {body} }})()))\n", encoding="utf-8")
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.ts"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=120)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_big_markdown_is_made_plain_without_the_parser(tmp_path):
    """Over MD_PARSE_MAX characters, « Copy as plain text » takes the marks off line by line: 2 MB in well under a second."""
    src = (WEB / "features" / "files" / "plainText.ts").read_text(encoding="utf-8")
    fn = src[src.index("export function markdownToText("):src.index("/** A longer line")]
    assert "if (md.length > MD_PARSE_MAX) return markdownToTextLight(md)" in fn
    out = _md_light(tmp_path, """
        const small = markdownToTextLight('# Title\\r\\n\\n> **bold** and *it* `code` ~~gone~~\\n* item [x](https://a.b) [y](y) ![pic](p.png)\\n```\\n# kept\\n```\\n---\\n')
        const t0 = Date.now()
        const big = markdownToTextLight('Hello **world** [x](https://a.b) é\\r\\n\\r\\n'.repeat(50000))
        return [small, big.split('\\n')[0], Date.now() - t0 < 1500]""")
    assert out == ["Title\n\nbold and it code gone\n- item x (https://a.b) y pic\n# kept", "Hello world x (https://a.b) é", True]


def test_a_live_batch_of_text_does_not_copy_the_tool_index_nor_the_hidden_messages():
    """fold() runs for every live batch: the tool index and the hidden messages are copied only by a batch that
    changes them (once), not by each batch (its cost grew with the whole history loaded)."""
    src = (WEB / "pages" / "sessions" / "log.ts").read_text(encoding="utf-8")
    fold = src[src.index("function fold("):src.index("return { ...st, items, toolIdx")]
    assert "{ ...st.toolIdx }" not in fold and "hidden = { ...hidden, [" not in fold
    assert fold.count("if (!ownIdx) {") == 1 and fold.count("if (!ownHidden) {") == 1
    use = fold[fold.index("case 'tool_use':"):fold.index("case 'tool_result':")]
    assert use.index("toolIdx = { ...toolIdx }") < use.index("toolIdx[ev.id] = items.length")


def test_a_stopped_harness_turn_leaves_the_turn_before_it_clean(tmp_path):
    """Stop during a compaction summary (a request, source system): the result of the user's turn before it, ended
    cleanly, was marked stopped (red). A turn stopped after its own result line still is."""
    stub = "const noop = () => {}\n"
    swap = {
        "import { useQueryClient, type QueryClient } from '@tanstack/react-query'": "type QueryClient = unknown",
        "import { fetchBefore, fetchTail, liveStreams, qk, setLogProbe, takeEarlyTail, TAIL_EVENTS, useSetSessionCache } "
        "from '@/lib/queries'": stub + "const setLogProbe = noop",
        "import { refreshFileStamps } from '@/lib/queries/files'": "",
        "import { errorMessage } from '@/lib/api'": "",
        "import { useEventSource } from '@/lib/sse'": "",
        "import { usePending } from './store'": "const usePending = { getState: () => ({ settle: noop }) }",
        "import { turnMs } from './turnTime'": "const turnMs = () => 0",
        "function fold(": "export function fold(",
    }
    out = _run_ts_stubbed(tmp_path, WEB / "pages" / "sessions" / "log.ts", """
      const user = { type: 'user', text: 'hi', source: 'web', at: 1 }
      const res = { type: 'result', ok: true, at: 2 }
      const stop = { type: 'note', text: 'Stopped.', level: 'warn', stopped: true, at: 5 }
      const marks = (evs) => m.fold(m.getLog('x'), evs, evs.length, 'x', 'e', false).items
        .filter((it) => it.kind === 'result').map((it) => !!it.stopped)
      return [marks([user, res, { type: 'user', text: 'sum', source: 'system', at: 4 }, stop]),
              marks([user, res, stop])]""", swap=swap)
    assert out == [[False], [True]]


def _log_ts(tmp_path, script, swap=None):
    """Run `script` against web/src/pages/sessions/log.ts with its imports stubbed; `fold` and `foldBefore` exported."""
    stub = "const noop = () => {}\n"
    base = {
        "import { useQueryClient, type QueryClient } from '@tanstack/react-query'": "type QueryClient = unknown",
        "import { fetchBefore, fetchTail, liveStreams, qk, setLogProbe, takeEarlyTail, TAIL_EVENTS, useSetSessionCache } "
        "from '@/lib/queries'": stub + "const setLogProbe = noop\nconst takeEarlyTail = () => null\nconst TAIL_EVENTS = 100\n"
        "const fetchTail = (...a) => globalThis.fetchTail(...a)",
        "import { refreshFileStamps } from '@/lib/queries/files'": "",
        "import { errorMessage } from '@/lib/api'": "const errorMessage = String",
        "import { useEventSource } from '@/lib/sse'": "",
        "import { usePending } from './store'": "const usePending = { getState: () => ({ settle: noop }) }",
        "import { turnMs } from './turnTime'": "const turnMs = () => 0",
        "function fold(": "export function fold(",
        "function foldBefore(": "export function foldBefore(",
    }
    return _run_ts_stubbed(tmp_path, WEB / "pages" / "sessions" / "log.ts", script, swap={**base, **(swap or {})})


def test_revert_is_offered_on_the_message_that_started_the_turn_not_on_one_added_to_it(tmp_path):
    """The runner takes its snapshot before the turn: a message added to it (injected) cannot be reverted to, in
    one page or across two."""
    out = _log_ts(tmp_path, """
      const a = { type: 'user', text: 'A', source: 'web', at: 1 }
      const b = { type: 'user', text: 'B', source: 'web', at: 2, injected: true }
      const end = [{ type: 'result', ok: true, at: 3 }, { type: 'changes', n: 4, repos: [], at: 4 }]
      const marks = (st) => st.items.filter((it) => it.kind === 'user').map((it) => [it.ev.text, it.changed ?? null])
      const ready = { ...m.getLog('x'), status: 'ready' }
      const one = m.fold(ready, [a, b, ...end], 4, 'x', 'e', false)
      const newer = m.fold(ready, end, 4, 'x', 'e', false)
      return [marks(one), marks(m.foldBefore(newer, [a, b], 0, false, 'x'))]""")
    assert out == [[["A", 4], ["B", None]], [["A", 4], ["B", None]]]


def test_a_voice_message_on_an_older_page_gets_its_transcript(tmp_path):
    out = _log_ts(tmp_path, """
      const ready = { ...m.getLog('x'), status: 'ready' }
      const newer = m.fold(ready, [{ type: 'voice_text', text: 'hello there', error: null, at: 2 }], 1, 'x', 'e', false)
      const st = m.foldBefore(newer, [{ type: 'user', text: '', source: 'web', at: 1, voice: ['/a.webm'] }], 0, false, 'x')
      return st.items.map((it) => it.heard?.text ?? null)""")
    assert out == ["hello there"]


def test_waiting_for_a_log_still_loading_waits_for_its_events(tmp_path):
    out = _log_ts(tmp_path, """
      let release
      globalThis.fetchTail = () => new Promise((r) => (release = r))
      m.loadLog('x')
      let early = null
      const p = m.loadLog('x').then(() => (early ??= m.getLog('x').status))
      await new Promise((r) => setTimeout(r, 10))
      const before = early
      release({ events: [], next: 0, start: 0, more_before: false })
      await p
      return [before, early]""")
    assert out == [None, "ready"]


def test_only_a_summary_turn_folds_its_answer_into_its_request(tmp_path):
    """A message of Harness that asks for real work (a failed check to fix, a review) shows its answer; a compaction
    or a handoff folds its summary under « Summary requested »."""
    out = _log_ts(tmp_path, """
      const ready = { ...m.getLog('x'), status: 'ready' }
      const turn = (kind) => m.fold(ready, [{ type: 'user', text: 'do it', source: 'system', at: 1, ...(kind ? { kind } : {}) },
        { type: 'assistant', text: 'done', at: 2 }], 2, 'x', 'e', false).items.map((it) => [it.kind, it.summary ?? null])
      return [turn(undefined), turn('compact'), turn('handoff')]""")
    assert out == [[["request", None], ["assistant", None]], [["request", "done"]], [["request", "done"]]]


def test_the_space_office_pauses_what_cannot_be_seen():
    """Each desk runs about ten endless animations: a bay far from the screen pauses them, and past CALM_ABOVE agents
    only the desks of agents at work or waiting keep theirs."""
    src = (WEB / "features" / "agents" / "OfficeFuture.tsx").read_text(encoding="utf-8")
    bay = src[src.index("function Bay("):src.index("<DropBar side={dnd.side} vertical={false} />")]
    assert "const away = useAway(ref)" in bay and "ref={ref}" in bay and "away && 'mx-wait'" in bay
    desk = src[src.index("function Console("):src.index('data-testid="office-desk"')]
    assert "calm && !working && st.id !== 'waiting' && 'mx-wait'" in desk
    assert "> CALM_ABOVE" in src and "calm={calm}" in src
    css = (WEB / "styles" / "globals.css").read_text(encoding="utf-8")
    assert ".mx-wait, .mx-wait * { animation-play-state: paused !important; }" in css
def test_a_long_project_name_never_widens_its_space_bay():
    """The bay is w-fit: a wall sized by its sign made a long project name widen the bay (half of it empty, one bay a
    row) and the sign's max-w-[60%] never cut the name. The wall takes the floor's width instead."""
    src = (WEB / "features" / "agents" / "OfficeFuture.tsx").read_text(encoding="utf-8")
    bay = src[src.index("function Bay("):]
    assert "'relative w-fit max-w-full border-2'" in bay
    wall = bay[bay.index("<Wall"):bay.index("sign={")]
    assert re.search(r"className=\{cn\('w-0 min-w-full'", wall)


def test_the_demo_server_knows_the_phone_notifications(tmp_path):
    """The demo server (screenshots, UI checks): a phone registered, `push` kept at creation and by PATCH (with
    favorite and effort), so the per-session switch shows as on the real server."""
    import socket
    import time
    import urllib.request
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    env = {**os.environ, "MOCK_PORT": str(port), "MOCK_DIST": str(tmp_path)}
    proc = subprocess.Popen([node, str(WEB.parent / "mock" / "server.mjs")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def call(method, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-Maxxing": "1"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    try:
        for _ in range(100):
            try:
                devices = call("GET", "/api/push/devices")
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the demo server did not start")
        assert len(devices) == 1
        topic = call("GET", "/api/sessions")[0]["path"]
        s = call("POST", "/api/sessions", {"path": topic, "push": False})
        assert s["push"] is False
        s = call("PATCH", f"/api/sessions/{s['id']}", {"push": True, "favorite": True, "effort": "high"})
        assert s["push"] is True and s["favorite"] is True and s["effort"] == "high"
    finally:
        proc.terminate()
        proc.wait(5)


def test_theme_cards_are_drawn_in_the_mode_they_get_once_picked():
    # With a dark-only theme in use and Mode = light, Solid and Glass were drawn dark although picking them gives light.
    src = (WEB / "pages" / "settings" / "sections" / "Appearance.tsx").read_text(encoding="utf-8")
    picker = re.search(r"function ThemePicker\(\).*?\n}\n", src, re.S)
    assert picker and "shownMode(" not in picker[0] and "resolveTheme(useUI((s) => s.theme))" in picker[0]


def test_a_resize_handle_removed_mid_drag_gives_back_the_cursor_and_text_selection():
    # The sidebar closed during a drag: no pointerup reached the handle, body kept col-resize and user-select: none.
    src = (WEB / "components" / "shell" / "ResizeEdge.tsx").read_text(encoding="utf-8")
    assert "addEventListener('lostpointercapture', onUp)" in src
    assert "removeEventListener('lostpointercapture', onUp)" in src


def test_a_tooltip_switched_off_while_open_does_not_reopen_by_itself():
    # Radix never asks to close a tooltip whose controlled value is already false: `open` stayed true while off.
    src = (WEB / "components" / "ui" / "tooltip.tsx").read_text(encoding="utf-8")
    body = src[src.index("export function Tooltip("):]
    assert re.search(r"React\.useEffect\(\(\) => \{\s*if \(off\) setOpen\(false\)\s*\}, \[off\]\)", body)
    assert body.index("setOpen(false)") < body.index("if (off && !keep) return")      # a hook before the early return


def test_the_cpu_panel_hides_unit_names_in_presentation_mode():
    src = (WEB / "components" / "shell" / "HealthIndicator.tsx").read_text(encoding="utf-8")
    panel = src[src.index("function CpuPanel("):]
    panel = panel[:panel.index("\n}\n")]
    assert "const present = useUI((u) => u.presentation)" in panel
    assert "title={u.unit}" not in panel and "title={present ? undefined : u.unit}" in panel


def test_every_health_issue_has_an_open_button():
    health = (WEB.parents[1] / "server" / "maxxing" / "health.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'_issue\("[^,]*, "([a-z_]+)"', health))
    src = (WEB / "components" / "shell" / "HealthIndicator.tsx").read_text(encoding="utf-8")
    table = src[src.index("const ISSUE_TO"):]
    keys = set(re.findall(r"^\s+([a-z_]+): '/", table[:table.index("\n}\n")], re.M))
    assert "claude_login_ends" in codes and "disk_full" in codes
    assert codes <= keys, codes - keys


def test_pages_shown_while_the_settings_load_are_the_ones_a_new_install_has_on():
    core = (WEB.parents[1] / "server" / "maxxing" / "cmd_core.py").read_text(encoding="utf-8")
    new_on = set(re.findall(r'\("(\w+_page)", not older\)', core))
    nav = (WEB / "components" / "shell" / "nav.ts").read_text(encoding="utf-8")
    shown = set(re.findall(r"setting: '(\w+_page)', defaultOn: true", nav))
    assert new_on == {"agents_page"} and shown == new_on
    warm = (WEB / "lib" / "prefetchIdle.ts").read_text(encoding="utf-8")
    assert "s.tasks_page !== false" not in warm and "if (!s || s.agents_page !== false) tops.push('agents')" in warm


def test_the_extensions_folder_is_marked_on_an_extension_page_typed_in_capitals():
    src = (WEB / "components" / "shell" / "Sidebar.tsx").read_text(encoding="utf-8")
    assert "const onExt = useLocation().pathname.toLowerCase().startsWith('/x/')" in src


def test_a_cpu_the_server_could_not_read_is_shown_as_a_dash_not_zero():
    # health.cpu_pct() is None when /proc/stat cannot be read: Math.round(null) showed "0 %".
    types = (WEB / "lib" / "types.ts").read_text(encoding="utf-8")
    assert re.search(r"\n  cpu_pct: number \| null\n", types)
    src = (WEB / "components" / "shell" / "HealthIndicator.tsx").read_text(encoding="utf-8")
    assert "value={h.cpu_pct == null ? '–' :" in src and "pct: h.cpu_pct ?? null" in src
    assert "(n: number | null) => (n == null ? '–' :" in src
    assert "Math.round(h.cpu_pct ?? 0)" in (WEB / "components" / "shell" / "mood.ts").read_text(encoding="utf-8")


def test_the_sidebar_mark_glides_from_where_the_old_row_is_when_it_leaves():
    # Measured only when mounted: a row moved since (page switched on above it, reordered, shorter rows) made the
    # next glide start from a stale place.
    src = (WEB / "components" / "shell" / "ActiveMark.tsx").read_text(encoding="utf-8")
    effect = src[src.index("React.useLayoutEffect("):src.index("}, [collapsed])")]
    leave = re.search(r"const leave = \(\) => \{(.*?)\n    \}", effect, re.S)
    assert leave and "getBoundingClientRect()" in leave[1] and "last = {" in leave[1]
    returns = re.findall(r"\breturn\b[^\n]*", effect)
    assert returns and all(r.strip() == "return leave" for r in returns[1:]), returns


def test_many_quick_add_labels_are_deduplicated_in_linear_time(tmp_path):
    """Each #label checked against the ones already taken through a Set: a long pasted list of tags stays fast."""
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", """
        const text = Array.from({ length: 20000 }, (_, i) => '#l' + i).join(' ') + ' #l1 x'
        const t0 = performance.now()
        const r = m.parseQuickAdd(text, [], '2026-11-25')
        return [performance.now() - t0, r.labels.length, r.labels[1], r.title]""")
    assert out[1:] == [20000, "l1", "x"] and out[0] < 100


def test_a_quick_add_at_token_with_no_letters_names_no_project(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", """
        const ps = [{ id: 'p1', name: 'Alpha' }, { id: 'p2', name: 'harness-maxxing' }]
        return ['Buy milk @-', 'Buy milk @_', 'Buy milk @--', 'Buy milk @\\u0301', 'Buy milk @alp'].map((t) => {
          const r = m.parseQuickAdd(t, ps, '2026-11-25')
          return [r.project_id ?? null, r.title]
        })""")
    assert out == [[None, "Buy milk @-"], [None, "Buy milk @_"], [None, "Buy milk @--"], [None, "Buy milk @́"],
                   ["p1", "Buy milk"]]


def test_a_value_just_under_zero_keeps_the_chart_scale_at_zero(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts",
                  "return [[-0.001, 50], [-1e-17, 3], [-10, 50], [-3, -1], [0, 8]].map((v) => m.chartScale(v).ticks)")
    assert out == [[0, 25, 50], [0, 2.5, 5], [-10, 0, 50], [-5, -2.5, 0], [0, 5, 10]]


def test_a_mail_port_corrected_after_a_known_one_keeps_its_security(tmp_path):
    """465/ssl -> 587 (starttls) -> 58 -> 588: the user stopped on 587, the security stays starttls; typing on through
    a known port ("25" on the way to "2525") gives the earlier one back."""
    out = _run_ts(tmp_path, WEB / "features" / "mail" / "portTls.ts", """
        const known = { '25': 'none', '465': 'ssl', '587': 'starttls', '143': 'starttls', '993': 'ssl' }
        const walk = (start, ports) => {
          let tls = start, kept
          for (const p of ports) ({ tls, kept } = m.portTls(p, tls, kept, known))
          return tls
        }
        return [walk('ssl', ['465', '46', '5', '58', '587', '58', '588']), walk('ssl', ['587', '58', '2525']),
                walk('starttls', ['143', '14', '1', '19', '199', '1993']), walk('ssl', ['2', '25', '252', '2525']),
                walk('ssl', ['587']), walk('ssl', ['constructor']),
                walk('ssl', ['465', '587', '25', '2525']), walk('ssl', ['587', '2', '25', '252', '2525'])]""")
    assert out == ["starttls", "starttls", "starttls", "ssl", "starttls", "ssl", "starttls", "starttls"]


def test_quick_add_labels_that_look_the_same_are_one_and_count_characters(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", """
        const a = m.parseQuickAdd('x #caf\\u00e9 #cafe\\u0301', [], '2026-11-25')
        const b = m.parseQuickAdd('y #' + '\\u{1F642}'.repeat(21), [], '2026-11-25')
        return [a.labels, a.title, b.labels.length, b.title]""")
    assert out == [["café"], "x", 1, "y"]


def test_a_late_answer_to_a_widget_that_reloaded_never_reaches_the_new_document(tmp_path):
    """A reload (or a link then Back) is a new widget document whose seq starts again at 1: it may greet before its
    load event, at the same generation as the one that asked."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "widgetKey.ts", """const r = []
        const s = m.newFrame(); m.frameLoaded(s); m.frameHello(s)
        const asked = s.gen, doc = s.doc
        m.frameBye(s); m.frameHello(s); r.push(m.mayReply(s, asked, doc), m.mayReply(s, s.gen, s.doc))
        m.frameLoaded(s); m.frameHello(s); r.push(m.mayReply(s, asked, doc))
        m.frameHello(s); r.push(m.mayReply(s, s.gen, s.doc))                          // a ping's hello: the same one
        return r""")
    assert out == [False, True, False, True]
    src = (WEB / "pages" / "dashboard" / "HtmlWidget.tsx").read_text(encoding="utf-8")
    assert "mayReply(seen.current, asked, doc)" in src and "mayReply(seen.current, r.asked, r.doc)" in src


def test_chart_ticks_are_never_stacked_on_the_zero_line_and_small_numbers_keep_their_digits(tmp_path):
    """All-negative values got a top of 1 (a tick 0.2 px from 0); 0.004 was labelled "0", 0.005 "0.01", -0.003 "-0"."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts", """
        const H = 116
        const px = (v) => { const s = m.chartScale(v, H); return [s, s.ticks.map((t) => (s.max - t) / (s.max - s.min) * H)] }
        const gaps = (v) => { const [, ys] = px(v); return ys.slice(1).map((y, i) => Math.abs(y - ys[i])) }
        return [px([-500, -20, -3])[0], px([0.001, 0.004, 0.002])[0], px([-0.6, 50])[0], px([-3, -1])[0],
                [[-500, -20, -3], [0.001, 0.004, 0.002], [-0.6, 50], [-3, -1], [2, 400, -10]].map((v) => Math.min(...gaps(v))),
                [0.004, 0.005, -0.003, 0, 0.5, 1.234, 12.34, -7, 25000].map((v) => m.compact(v, 'en'))]""")
    assert out[0] == {"min": -500, "max": 0, "ticks": [-500, -250, 0]}
    assert out[1] == {"min": 0, "max": 0.005, "ticks": [0, 0.0025, 0.005]}
    assert out[2]["ticks"] == [0, 50]                                  # -1 would sit 2 px from 0
    assert out[3] == {"min": -5, "max": 0, "ticks": [-5, -2.5, 0]}
    assert all(g >= 12 for g in out[4]), out[4]
    assert out[5] == ["0.004", "0.005", "-0.003", "0", "0.5", "1.23", "12.3", "-7", "25K"]


def test_a_chart_is_as_wide_as_its_longest_series(tmp_path):
    """The abscissas came from the first series: a longer second one was drawn past the chart, out of the tooltip."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts", """
        const pts = (n) => Array.from({ length: n }, (_, i) => [i, i])
        return [m.chartAxis([{ points: pts(3) }, { points: pts(10) }]).length, m.chartAxis([{ points: pts(10) }, { points: pts(3) }]).length,
                m.chartAxis([{ points: [] }, { points: pts(2) }]).length, m.chartAxis([{ points: [] }]).length, m.chartAxis([])]""")
    assert out == [10, 10, 2, 0, []]
    src = (WEB / "pages" / "dashboard" / "charts.tsx").read_text(encoding="utf-8")
    assert "chartAxis(series)" in src


def test_a_chart_value_that_is_not_a_number_leaves_the_scale_of_the_others(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts",
                  "return [[3, undefined], [1, NaN, 3], [8, 'n/a', -2], [null]].map((v) => m.chartScale(v).ticks)")
    assert out == [[0, 2.5, 5], [0, 2.5, 5], [-2, 0, 10], [0, 0.5, 1]]
    src = (WEB / "pages" / "dashboard" / "charts.tsx").read_text(encoding="utf-8")
    assert src.count("Number.isFinite(p[1])") == 2                  # no bar, a gap in the line


def test_the_branch_name_preview_is_the_name_the_server_gives(tmp_path):
    from maxxing import worktrees
    src = (WEB / "features" / "code" / "copyApi.ts").read_text(encoding="utf-8")
    a = src.index("export function branchSlug(")
    (tmp_path / "slug.ts").write_text(src[a:src.index("\n}\n", a) + 3], encoding="utf-8")
    texts = ["Straße reparieren", "Ærø", "Fix the login page!", "Łódź đường", "Crème brûlée, øl og æbler", "İstanbul ﬁx",
             "a" * 30 + " ß " + "b" * 30]
    out = _run_ts(tmp_path, tmp_path / "slug.ts", f"return {json.dumps(texts)}.map((t) => m.branchSlug(t))")
    assert out == [worktrees.slug(t) for t in texts]


def test_a_grouped_alert_repeated_today_is_shown_under_today(tmp_path):
    src = (WEB / "pages" / "feed" / "index.tsx").read_text(encoding="utf-8")
    a = src.index("function byDay(")
    # the days are those of the workspace zone (lib/workspaceTime.ts dayKey), inlined with byDay
    (tmp_path / "days.ts").write_text((WEB / "lib" / "workspaceTime.ts").read_text(encoding="utf-8")
                                      + "\ntype FeedEvent = { id: number; at: number }\nexport "
                                      + src[a:src.index("\n}\n", a) + 3], encoding="utf-8")
    day = 86400
    # ids newest first, as the server sends them: id 1 is an alert of yesterday repeated now (its date moved)
    events = [{"id": 3, "at": 10 * day + 100}, {"id": 2, "at": 9 * day + 100}, {"id": 1, "at": 10 * day + 200}]
    out = _run_ts(tmp_path, tmp_path / "days.ts",
                  f"return ['UTC', 'Europe/Paris'].map((z) => m.byDay({json.dumps(events)}, z).map((d) => d.events.map((e) => e.id)))")
    assert out == [[[1, 3], [2]], [[1, 3], [2]]]
    late = [{"id": 2, "at": 10 * day - 1800}, {"id": 1, "at": 10 * day - 5400}]       # 23:30 and 22:30 UTC
    out = _run_ts(tmp_path, tmp_path / "days.ts",
                  f"return ['UTC', 'Europe/Paris'].map((z) => m.byDay({json.dumps(late)}, z).map((d) => d.events.map((e) => e.id)))")
    assert out == [[[2, 1]], [[2], [1]]]


def test_an_agent_menu_item_held_down_never_reaches_the_long_press_of_the_card():
    src = (WEB / "features" / "agents" / "AgentMenu.tsx").read_text(encoding="utf-8")
    a = src.index("<DropdownMenuContent align=\"start\"")
    content = src[a:src.index(">", src.index("aria-label=", a))]
    for ev in ("onContextMenu", "onTouchStart", "onTouchMove", "onTouchEnd", "onTouchCancel"):
        assert f"{ev}={{stop}}" in content, ev


def test_the_team_forward_dialog_forgets_the_session_chosen_the_previous_time():
    src = (WEB / "features" / "team" / "Dialogs.tsx").read_text(encoding="utf-8")
    body = src[src.index("export function ForwardDialog("):]
    body = body[:body.index("\n}\n")]
    resets = re.findall(r"React\.useEffect\(\(\) => \{\n    if \(!open\) return\n(.*?)\n  \}, \[open\]\)", body, re.S)
    assert resets and all(f in resets[0] for f in ("setSession('')", "setPath('')", "setMode('existing')"))


def test_an_invitation_asked_before_the_team_dialog_was_reopened_is_not_shown():
    src = (WEB / "features" / "team" / "Friends.tsx").read_text(encoding="utf-8")
    body = src[src.index("export function AddFriendDialog("):]
    assert "opened.current += 1" in body[:body.index("}, [open])")]
    assert re.search(r"const n = opened\.current\s+invite\.mutate\(undefined, \{ onSuccess: \(r\) => n === opened\.current && setCode", body)


def test_the_join_error_goes_once_the_link_is_changed_or_tried_again():
    src = (WEB / "features" / "team" / "Friends.tsx").read_text(encoding="utf-8")
    body = src[src.index("export function AddFriendDialog("):]
    assert re.search(r"const doJoin = \(\) => \{\s+setJoinError\(''\)", body)
    assert re.search(r"onChange=\{\(e\) => \{\s+setPaste\(e\.target\.value\)\s+setJoinError\(''\)", body)


def test_a_chart_value_sent_as_text_is_drawn_like_a_number(tmp_path):
    """An extension in shell / jq often sends "40": the scale counts it; null, "" and "abc" stay points without a value."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts", """
        return [m.chartScale(['40', '7']), m.chartScale([null, '', 'abc', 8]).max,
                [m.chartValue(' 12 '), m.chartValue(null), m.chartValue(''), m.chartValue('abc')].map((v) => Number.isFinite(v) ? v : 'nan')]""")
    assert out == [{"min": 0, "max": 50, "ticks": [0, 25, 50]}, 10, [12, "nan", "nan", "nan"]]
    src = (WEB / "pages" / "dashboard" / "charts.tsx").read_text(encoding="utf-8")
    assert "chartValue(p[1])" in src


def test_a_very_long_chart_series_still_gets_a_scale(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts", """
        const v = Array.from({ length: 200000 }, (_, i) => i % 97 - 10)
        return m.chartScale(v)""")
    assert out == {"min": -10, "max": 100, "ticks": [-10, 0, 100]}


def test_the_chart_tooltip_shows_a_dash_for_a_point_without_a_value(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts", """
        const f = (n) => n + ' €'
        return [null, undefined, NaN, 'abc', 0, '40'].map((v) => m.tipValue(v, f))""")
    assert out == ["–", "–", "–", "–", "0 €", "40 €"]
    src = (WEB / "pages" / "dashboard" / "charts.tsx").read_text(encoding="utf-8")
    assert "tipValue(s.points[hover]?.[1], fmtV)" in src and "?.[1] ?? 0" not in src


def test_dragging_a_card_counts_the_cards_before_each_slot_in_linear_time():
    src = (WEB / "features" / "tasks" / "Board.tsx").read_text(encoding="utf-8")
    body = src[src.index("{list.map((task, i) => {"):][:400]
    assert "const indexAmongOthers = dragAt >= 0 && dragAt < i ? i - 1 : i" in body and ".slice(0, i)" not in body
    assert "const dragAt = drag ? list.findIndex((c) => c.id === drag.id) : -1" in src


def test_the_quick_add_reads_aujourd_hui_with_either_apostrophe(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", """
        return ["Appeler ^aujourd'hui", 'Appeler ^aujourd’hui', 'Appeler ^aujourdhui']
          .map((s) => { const r = m.parseQuickAdd(s, [], '2026-11-29'); return [r.title, r.due] })""")
    assert out == [["Appeler", "2026-11-29"]] * 3


def test_a_card_dropped_between_two_equal_orders_is_not_put_after_the_next_one(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts",
                  "return [m.orderBetween(0, 0), m.orderBetween(3, 3), m.orderBetween(1, 2), m.orderBetween(2, undefined)]")
    assert out == [0, 3, 1.5, 3]


def test_a_team_preview_never_cuts_an_emoji_in_half(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", """const s = m.clip('x'.repeat(159) + '😀' + 'y', 160)
        return [s.length, encodeURIComponent(s).length > 0, m.clip('abc', 2), m.clip('a😀', 3)]""")
    assert out == [159, True, "ab", "a😀"]
    live = (WEB / "features" / "team" / "Live.tsx").read_text(encoding="utf-8")
    assert "const body = who + clip(" in live and ".slice(0, 160)" not in live


TEAM_TEXT = WEB / "features" / "team" / "text.ts"


def test_a_team_link_keeps_the_closing_paren_it_opened_itself(tmp_path):
    out = _run_ts(tmp_path, TEAM_TEXT, """return [m.linkParts('see https://x.io/a_(b) now'), m.linkParts('(see https://x.io/a)'),
        m.linkParts('https://x.io/a_(b))')]""")
    assert out == [["see ", "https://x.io/a_(b)", " now"], ["(see ", "https://x.io/a", ")"], ["", "https://x.io/a_(b)", ")"]]
    chat = (WEB / "features" / "team" / "Chat.tsx").read_text(encoding="utf-8")
    assert "linkParts(text)" in chat and "URL_RE" not in chat


def test_a_team_link_keeps_the_bracket_it_opened(tmp_path):
    out = _run_ts(tmp_path, TEAM_TEXT, """return [m.linkParts('open http://[::1] now'), m.linkParts('[see https://x.io/a]'),
        m.linkParts('https://x.io/items[1]/b_(c)].')]""")
    assert out == [["open ", "http://[::1]", " now"], ["[see ", "https://x.io/a", "]"], ["", "https://x.io/items[1]/b_(c)", "]."]]


def test_a_team_copy_the_browser_refuses_says_so(tmp_path):
    out = _run_ts(tmp_path, TEAM_TEXT, """const seen = []
        let unhandled = 0
        process.on('unhandledRejection', () => { unhandled++ })
        const refuse = { writeText: () => Promise.reject(new Error('NotAllowedError')) }
        const accept = { writeText: () => Promise.resolve() }
        await m.copyText('a', () => seen.push('ok'), () => seen.push('failed'), refuse)
        await m.copyText('b', () => seen.push('ok'), () => seen.push('failed'), accept)
        await new Promise((r) => setTimeout(r, 20))
        return [seen, unhandled]""")
    assert out == [["failed", "ok"], 0]
    for name in ("Chat.tsx", "Friends.tsx"):
        src = (WEB / "features" / "team" / name).read_text(encoding="utf-8")
        assert "navigator.clipboard?.writeText" not in src and "t('team.copyFailed')" in src


def test_a_task_started_in_a_session_survives_an_emoji_at_the_cut(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", r"""const cut = ('a'.repeat(5999) + '😀').slice(0, 6000)
        const ok = (s) => { try { encodeURIComponent(s); return true } catch { return false } }
        return [ok(cut), ok(m.wellFormed(cut)), m.wellFormed('a😀b'), m.wellFormed('\uDE00x').charCodeAt(0),
                ok(m.clip('a'.repeat(5999) + '😀', 6000))]""")
    assert out == [False, True, "a😀b", 0xFFFD, True]
    edit = (WEB / "features" / "agents" / "EditWithClaude.tsx").read_text(encoding="utf-8")
    assert "encodeURIComponent(wellFormed(prompt))" in edit
    sheet = (WEB / "features" / "tasks" / "TaskSheet.tsx").read_text(encoding="utf-8")
    assert "clip(task.notes.trim(), 6000)" in sheet


def test_the_mic_list_unmounted_before_the_permission_answer_leaves_no_listener(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = (WEB / "features" / "voice" / "mic.ts").read_text(encoding="utf-8")
    (tmp_path / "mic.ts").write_text(src.replace("from 'react'", "from './react.mjs'"))
    (tmp_path / "react.mjs").write_text(
        "export const effects = []\nexport const useState = (v) => [v, () => {}]\n"
        "export const useCallback = (f) => f\nexport const useEffect = (f) => { effects.push(f) }\n")
    (tmp_path / "main.mjs").write_text("""
import { useMics } from './mic.ts'
import { effects } from './react.mjs'
const answers = []
let listeners = 0
const status = { addEventListener() { listeners++ }, removeEventListener() { listeners-- } }
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: {
  mediaDevices: { enumerateDevices: async () => [], addEventListener() {}, removeEventListener() {} },
  permissions: { query: () => new Promise((res) => answers.push(res)) } } })
for (let i = 0; i < 5; i++) { useMics(); const cleanup = effects.pop()(); cleanup() }
answers.forEach((res) => res(status))
await new Promise((r) => setTimeout(r, 10))
console.log(JSON.stringify(listeners))
""")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == 0


def test_the_agent_creation_sheet_forgets_how_it_was_opened_once_closed():
    src = (WEB / "features" / "agents" / "AgentsLayout.tsx").read_text(encoding="utf-8")
    assert re.search(r"React\.useEffect\(\(\) => \{\s+if \(!creating\) setStart\(null\)\s+\}, \[creating\]\)", src)
    sheet = (WEB / "features" / "agents" / "CreateAgent.tsx").read_text(encoding="utf-8")
    assert "if (open) {\n      setWhere(start?.topic || topicPath)\n      setImporting(!!start?.importing)" in sheet


def test_an_agent_file_picked_last_is_the_one_imported():
    src = (WEB / "features" / "agents" / "CreateAgent.tsx").read_text(encoding="utf-8")
    pick = src[src.index("  const pick = async (f: File | undefined) => {"):]
    pick = pick[:pick.index("\n  }\n")]
    assert "const n = ++picked.current" in pick
    assert pick.index("await f.text()") < pick.index("if (n !== picked.current) return") < pick.index("setText(body)")
    assert pick.index("if (n !== picked.current) return") < pick.index("setName(")


def test_a_team_popup_being_answered_is_never_pushed_out_by_new_chats(tmp_path):
    src = (WEB / "features" / "team" / "MessagePopup.tsx").read_text(encoding="utf-8")
    keep = src[src.index("function keep(list: Popup[]): Popup[] {"):]
    keep = keep[:keep.index("\n}\n") + 3].replace("(list: Popup[]): Popup[]", "(list)")
    (tmp_path / "keep.ts").write_text("const POPUP_CHATS = 3\nexport const writingChats = new Set()\n"
                                      f"export {keep}", encoding="utf-8")
    out = _run_ts(tmp_path, tmp_path / "keep.ts", """let list = []
        const show = (chat) => { list = m.keep([{ chat }, ...list.filter((p) => p.chat !== chat)]) }
        show('A'); m.writingChats.add('A'); show('B'); show('C'); show('D')
        const one = list.map((p) => p.chat)
        m.writingChats.delete('A'); show('E')
        return [one, list.map((p) => p.chat)]""")
    assert out == [["D", "C", "A"], ["E", "D", "C"]]
    assert "keep([{ chat, open, lines: [line] }, ...list])" in src and "writingChats.add(id)" in src


def test_closed_eyes_behind_glasses_stay_visible(tmp_path):
    (tmp_path / "accent.ts").write_text((WEB / "lib" / "accent.ts").read_text(encoding="utf-8"), encoding="utf-8")
    src = (WEB / "features" / "agents" / "pixels.ts").read_text(encoding="utf-8").replace("'@/lib/accent'", "'./accent.ts'")
    (tmp_path / "pixels.ts").write_text(src, encoding="utf-8")
    out = _run_ts(tmp_path, tmp_path / "pixels.ts", """const bad = []
        for (const hair of m.AVATAR_OPTIONS.hair) for (const face of m.AVATAR_OPTIONS.face) for (const sleep of [false, true]) {
          const p = m.pixelsOf({ ...m.DEFAULT_AVATAR, hair, face, accessory: 'glasses' }, sleep)
          if (!p.eyes.length || (!sleep && face !== 'sleepy' && face !== 'happy' && face !== 'cheeky' && face !== 'calm' && !p.blink.length)) bad.push(`${hair}/${face}/${sleep}`)
        }
        return bad""")
    assert out == []


def test_faces_and_accessories_stay_above_the_neck(tmp_path):
    # The head nods on its own (mx-px-nod): a face or an accessory drawn into the bust would be cut in two.
    (tmp_path / "accent.ts").write_text((WEB / "lib" / "accent.ts").read_text(encoding="utf-8"), encoding="utf-8")
    src = (WEB / "features" / "agents" / "pixels.ts").read_text(encoding="utf-8").replace("'@/lib/accent'", "'./accent.ts'")
    (tmp_path / "pixels.ts").write_text(src, encoding="utf-8")
    out = _run_ts(tmp_path, tmp_path / "pixels.ts", """const bad = []
        const key = (rs) => rs.map((r) => `${r.x},${r.y},${r.w},${r.fill}`).join(' ')
        for (const hair of m.AVATAR_OPTIONS.hair) for (const skin of m.AVATAR_OPTIONS.skin) {
          const ref = key(m.pixelsOf({ ...m.DEFAULT_AVATAR, hair, skin }).bust)
          for (const face of m.AVATAR_OPTIONS.face) for (const accessory of m.AVATAR_OPTIONS.accessory)
            if (key(m.pixelsOf({ ...m.DEFAULT_AVATAR, hair, skin, face, accessory }).bust) !== ref) bad.push(`${hair}/${face}/${accessory}`)
        }
        return bad.slice(0, 5)""")
    assert out == []


def test_older_agent_messages_keep_what_the_live_page_pushed_out_during_the_request():
    src = (WEB / "features" / "agents" / "AgentPage.tsx").read_text(encoding="utf-8")
    load = src[src.index("  const loadOlder = React.useCallback(() => {"):]
    load = load[:load.index("\n  }, [")]
    assert load.index("const shown = msgs") < load.index("fetchAgentThreadBefore(")
    then = load[load.index(".then((r) => {"):]
    assert "const live = new Set(prevLatest.current.map((m) => m.id))" in then
    assert "shown.filter((m) => !live.has(m.id))" in then and "[...r.messages, ...o, ...gone]" in then


def test_the_jarvis_page_off_or_loading_keeps_its_header():
    src = (WEB / "pages" / "jarvis" / "index.tsx").read_text(encoding="utf-8")
    off = src[src.index("  if (isLoading || !st?.on)"):src.index("  const waiting = st.asks")]
    assert '<PageHeader leading={badge} title="Jarvis" />' in off
    assert off.index("<PageHeader") < off.index("<Skeleton") and off.index("<PageHeader") < off.index("<EmptyState")


def test_the_file_toolbar_shows_its_size_whole_and_no_second_name():
    src = (WEB / "pages" / "files" / "FileView.tsx").read_text(encoding="utf-8")
    bar = src[src.index("{/* toolbar */}"):src.index("<TextZoomControl")]
    assert "{name}" not in bar
    meta = bar[bar.index("fmtBytes(size)") - 200:bar.index("fmtRelative(mtime, lang)") + 40]
    assert "shrink-0" in meta and "whitespace-nowrap" in meta and "truncate" not in meta
    assert '<span className="max-sm:hidden">' in meta


def test_the_subscription_cost_title_does_not_claim_a_sign_in_mode():
    # the block also holds the coding plans paid with a key (OpenCode Go, Z.AI Coding Plan): "(OAuth)" was wrong for them
    import re
    for lang in ("en", "fr", "es", "de", "it", "pt", "ja", "zh"):
        src = (WEB / "i18n" / f"{lang}.ts").read_text(encoding="utf-8")
        title = re.search(r"""^\s*['"]stats\.subCost['"]: (.*),$""", src, re.M).group(1)
        assert "OAuth" not in title, lang


def test_the_attachments_total_has_a_singular_in_every_language():
    # "2.0 KB in 1 files": the detail line had a singular, the total did not
    import re
    for lang in ("en", "fr", "es", "de", "it", "pt", "ja", "zh"):
        src = (WEB / "i18n" / f"{lang}.ts").read_text(encoding="utf-8")
        one = re.search(r"""^\s*['"]attach\.total#one['"]: (.*),$""", src, re.M)
        assert one and "{size}" in one.group(1) and "{count}" in one.group(1), lang
    en = (WEB / "i18n" / "en.ts").read_text(encoding="utf-8")
    assert '"{size} in {count} file"' in en and '"{size} in {count} files"' in en


def test_the_all_period_does_not_promise_every_day_for_the_local_gateway(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "settings" / "sections" / "periodHint.ts", "return [m.allPeriodHint(false), m.allPeriodHint(true)]")
    assert out == ["stats.period.allHint", None]
    bar = (WEB / "pages" / "settings" / "sections" / "UsagePeriod.tsx").read_text(encoding="utf-8")
    assert "allPeriodHint(limited)" in bar
    assert "limited={local}" in (WEB / "pages" / "settings" / "sections" / "Usage.tsx").read_text(encoding="utf-8")


def test_an_old_quota_reading_shows_its_date(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", """const now = Date.UTC(2026, 11, 23, 12) / 1000
        return [0, 1, 5, 7, 14, 21].map((d) => m.fmtSeen(now - d * 86400 - 420, 'en', 'UTC', now))""")
    assert len(set(out)) == 6
    assert all("Dec" not in s and "Nov" not in s for s in out[:3])       # recent: weekday and time, as before
    assert all("Dec" in s or "Nov" in s for s in out[3:])                # past six days: the date too


def test_a_credit_shows_more_decimals_only_when_two_would_hide_the_alert(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", """return [
        [4.999, 5], [5, 5], [0.0045, 0.004], [0.003, 0.002], [0.001, 0.002], [0, 0.002], [12.3456, 5], [0.5, 0], [1234.5, 5],
      ].map(([v, th]) => m.fmtCredit(v, 'en', [th, th / 2]))""")
    assert out == ["4.999", "5.00", "0.0045", "0.003", "0.001", "0.00", "12.35", "0.50", "1,234.50"]
    plain = _run_ts(tmp_path, WEB / "lib" / "format.ts", "return [m.fmtCredit(4.999, 'en'), m.fmtCredit(0.5, 'fr')]")
    assert plain == ["5.00", "0,50"]    # without thresholds: the usual two decimals (a plain amount of another screen)


def test_a_quota_window_keeps_its_exact_length_in_the_sidebar_and_the_card(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts",
                  "return [1, 2, 15, 60, 75, 90, 120, 300, 1440, 10080].map((n) => m.windowSpan(n))")
    assert [(o["unit"], o["n"]) for o in out] == [("minute", 1), ("minute", 2), ("minute", 15), ("hour", 1), ("minute", 75),
                                                  ("minute", 90), ("hour", 2), ("hour", 5), ("day", 1), ("day", 7)]
    # both places read the window through it (the sidebar ring and the subscription card)
    assert "windowSpan(m)" in (WEB / "components" / "shell" / "UsageIndicator.tsx").read_text(encoding="utf-8")
    assert "windowSpan(m)" in (WEB / "pages" / "settings" / "sections" / "Usage.tsx").read_text(encoding="utf-8")


def test_a_size_that_rounds_up_to_the_next_unit_is_shown_in_it(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts",
                  "return [1023.5, 1048575, 1024 * 1024 * 1023.9, 1023, -2048, 512].map((n) => m.fmtBytes(n))")
    assert out == ["1.0 KB", "1.0 MB", "1.0 GB", "1023 B", "-2.0 KB", "512 B"]


def test_a_size_that_rounds_up_to_ten_is_shown_whole(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts",
                  "return [10189, 10239, 10240, 10137, -10220, 1024 * 1024 * 9.97].map((n) => m.fmtBytes(n))")
    assert out == ["10 KB", "10 KB", "10 KB", "9.9 KB", "-10 KB", "10 MB"]


def test_a_zone_the_browser_refuses_builds_its_fallback_formatter_once(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", """const O = Intl.DateTimeFormat
        let built = 0
        Intl.DateTimeFormat = function (...a) { built++; return new O(...a) }
        const shown = new Set()
        for (let i = 0; i < 1000; i++) shown.add(m.fmtDate(1794816000 + i, 'en', 'Mars/Base') !== '')
        Intl.DateTimeFormat = O
        return [built <= 2, [...shown]]""")
    assert out == [True, [True]]


def test_a_relative_time_switches_unit_on_the_rounded_value(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", """const now = 1e9
        const r = new Intl.RelativeTimeFormat('en', { numeric: 'auto', style: 'short' })
        const got = [-3590, 86399, 86400 * 29.9, 86400 * 359, -120, 7200].map((d) => m.fmtRelative(now + d, 'en', now))
        return [got, [r.format(-1, 'hour'), r.format(1, 'day'), r.format(1, 'month'), r.format(1, 'year'),
                      r.format(-2, 'minute'), r.format(2, 'hour')]]""")
    assert out[0] == out[1]


def test_a_relative_day_counts_calendar_days_of_the_workspace_zone(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts", """
        const at = (iso) => Date.parse(iso) / 1000
        m.setWorkspaceZone('Europe/Paris')
        const now = at('2026-12-23T18:00:00Z')               // 19:00 in Paris on the 23rd
        const r = new Intl.RelativeTimeFormat('en', { numeric: 'auto', style: 'short' })
        const past = ['2026-12-22T05:00:00Z', '2026-12-22T18:00:00Z', '2026-12-21T22:00:00Z', '2026-12-20T10:00:00Z'].map((d) => m.fmtRelative(at(d), 'en', now))
        const future = ['2026-12-24T20:00:00Z', '2026-12-25T01:00:00Z'].map((d) => m.fmtRelative(at(d), 'en', now))
        // across the autumn change: 36 h are still "yesterday" for the 26th at 23:00 -> 25th at 10:00 (Paris)
        const dst = m.fmtRelative(at('2026-10-25T09:00:00Z'), 'en', at('2026-10-26T22:00:00Z'))
        // a full day away but the same calendar day: hours, never "today"
        const same = m.fmtRelative(at('2026-12-23T22:50:00Z'), 'en', at('2026-12-22T23:10:00Z'))
        m.setWorkspaceZone('Mars/Base')                       // unknown zone: no throw (UTC)
        const unknown = m.fmtRelative(at('2026-12-22T05:00:00Z'), 'en', now)
        return [past, future, dst, same, unknown, [r.format(-1, 'day'), r.format(-2, 'day'), r.format(1, 'day'), r.format(2, 'day')],
                m.fmtRelative(now - 7200, 'en', now), m.fmtRelative(now - 600, 'en', now)]""")
    past, future, dst, same, unknown, words, hours, minutes = out
    y, b4, t, tt = words
    assert past == [y, y, b4, "3 days ago"], past
    assert future == [t, tt], future
    assert dst == y, dst
    assert "hr" in same, same
    assert unknown == y, unknown
    assert (hours, minutes) == ("2 hr. ago", "10 min. ago")


GUIDE_API_SWAP = {
    "import { useQuery, useQueryClient } from '@tanstack/react-query'":
        "const useQuery = (o: any) => o, useQueryClient = () => (globalThis as any).QC",
    "import { api } from '@/lib/api'": "const api = (globalThis as any).API",
}
GUIDE_API_PRELUDE = """
let data = { index: 0, cards: {} }
globalThis.QC = { getQueryData: () => data, setQueryData: (_, f) => { data = typeof f === 'function' ? f(data) : f },
                  invalidateQueries() {} }
globalThis.server = { index: 0, cards: {} }
globalThis.later = (ms, f) => new Promise((r, j) => setTimeout(() => { try { r(f()) } catch (e) { j(e) } }, ms))
globalThis.API = {
  put: (_, p) => later(p.index === 1 ? 100 : 300, () => (server = { ...server, ...p }, { ...server })),
  get: () => later(10, () => ({ ...server })),
}
"""


def test_a_guide_poll_waits_for_a_step_made_while_it_waited(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "guide" / "api.ts", """
      const acts = m.useGuideActions(), q = m.useGuide()
      acts.patch({ index: 1 })
      const wait = (ms) => new Promise((r) => setTimeout(r, ms))
      await wait(10)
      const poll = q.queryFn()
      await wait(40)
      acts.patch({ index: 2 })
      return (await poll).index""", prelude=GUIDE_API_PRELUDE, swap=GUIDE_API_SWAP)
    assert out == 2


def test_a_guide_card_request_that_fails_shows_the_card_failed(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "guide" / "api.ts", """
      QC.setQueryData(null, { index: 0, cards: { done: { status: 'ready', intro: 'x', at: 1 } } })
      API.post = () => Promise.reject(new Error('offline'))
      await m.useGuideActions().cards(['a', 'done'])
      const c = QC.getQueryData().cards
      return [c.a.status, c.done.status]""", prelude=GUIDE_API_PRELUDE, swap=GUIDE_API_SWAP)
    assert out == ["failed", "ready"]


def test_a_mousedown_in_a_portaled_toolbar_menu_keeps_its_focus():
    src = (WEB / "features" / "composer" / "MessageBox.tsx").read_text(encoding="utf-8")
    down = src[src.index("onMouseDown={(e) => {"):]
    down = down[:down.index("e.preventDefault()")]
    assert "if (!e.currentTarget.contains(e.target as Node)) return" in down
    assert down.index("e.currentTarget.contains(e.target as Node)") < down.index("querySelector('textarea')")


def test_a_git_block_reads_limits_quotes_comments_cases_and_yaml_lists(tmp_path):
    src = (WEB / "features" / "git" / "GitBlock.tsx").read_text(encoding="utf-8")
    part = tmp_path / "parse.ts"
    part.write_text(src[src.index("export type GitBlockSpec"):src.index("/** Waits until")], encoding="utf-8")
    (tmp_path / "run").mkdir()
    out = _run_ts(tmp_path / "run", part, r"""return [
        'repo: /r\nlimit: 1e2', 'repo: "/root/my site"  # the shop', 'Repo: /r\nLimit: 1,000',
        'repo: /r\nbranches:\n  - main\n  - "feat/x"\nhighlight:\n  - ABC123',
        'repo: /r\nlimit: 12'].map((c) => m.parseGitBlock(c))""")
    assert out[0]["limit"] == 100
    assert out[1]["repo"] == "/root/my site"
    assert out[2]["repo"] == "/r" and out[2]["limit"] == 300
    assert out[3]["branches"] == ["main", "feat/x"] and out[3]["highlight"] == ["abc123"]
    assert out[4] == {"repo": "/r", "branches": [], "limit": 12, "highlight": []}


def test_a_git_block_never_highlights_an_empty_value_and_reads_bracketed_and_comma_lists(tmp_path):
    src = (WEB / "features" / "git" / "GitBlock.tsx").read_text(encoding="utf-8")
    part = tmp_path / "parse.ts"
    part.write_text(src[src.index("const unquote"):src.index("/** Waits until")], encoding="utf-8")
    (tmp_path / "run").mkdir()
    out = _run_ts(tmp_path / "run", part, r"""return [
        'repo: /r\nhighlight:\n  - ""', "repo: /r\nhighlight:\n  - ''", 'repo: /r\nhighlight: ""',
        'repo: /r\nbranches: [main, dev]\nhighlight: [3F2A9C1, 8be04d2]',
        'repo: /r\nbranches:\n  - main, dev\nhighlight:\n  - 3f2a9c1, 8be04d2\n  - [abc]'].map((c) => m.parseGitBlock(c))""")
    assert [o["highlight"] for o in out[:3]] == [[], [], []]
    assert out[3]["branches"] == ["main", "dev"] and out[3]["highlight"] == ["3f2a9c1", "8be04d2"]
    assert out[4]["branches"] == ["main", "dev"] and out[4]["highlight"] == ["3f2a9c1", "8be04d2", "abc"]


def test_a_writing_command_behind_sudo_env_timeout_or_nice_is_not_folded_as_a_read(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "sessions" / "toolLabel.ts", """return [
        'sudo sort -o x a', 'env sort -o x a', 'timeout 5 xxd -r a b', 'nice fd -x rm', "sudo sed -n 'w out' f",
        'sudo uniq in out', 'sudo tree -o x', 'sudo journalctl --vacuum-time=1s', 'command sort -o x a',
        'env -u HOME LC_ALL=C sort -o x a', 'sudo cat f'].map((c) => m.toolKind('Bash', 'shell', { command: c }))""")
    assert out == ["other"] * 10 + ["read"]


def test_sed_that_writes_or_runs_and_sort_or_xxd_writing_a_file_are_not_folded_as_reads(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "sessions" / "toolLabel.ts", """const k = (c) => m.toolKind('Bash', 'shell', { command: c })
        return [['sed -n wout f', 'sed -e 1wout f', 'sed "s/a/touch x/e" f', 'sed -Ei s/a/Z/ e', 'sort --outp=x a',
                 'sort --o=x a', 'xxd in out', "sed -n '$w out' f", "sed 's/a/b/gw out' f", "sed '1e date' f",
                 'sed -f script.sed f', 'sed -ixe1p f'].map(k),
                ["sed -n '1,50p' f", "sed -n '/error/p' log", "sed 's/a/b/g' f", 'sed -n 10p f', 'xxd -l 64 f',
                 'sort -u a', "sed -E 's#x#y#' f", "sed -n '/^w/p' f"].map(k)]""")
    assert out[0] == ["other"] * 12
    assert out[1] == ["read"] * 8


def test_two_quick_show_earlier_clicks_add_two_pages(tmp_path):
    src = (WEB / "pages" / "sessions" / "Thread.tsx").read_text(encoding="utf-8")
    load = src[src.index("  const loadEarlier = React.useCallback(() => {"):]
    load = load[:load.index("\n  }, [")]
    line = next(x for x in load.splitlines() if "const target =" in x).strip()
    body = line.replace("const target =", "return").replace("growTo.current", "g")
    out = _run_ts(tmp_path, SCHEDULE, f"""const PAGE = 120, STEP = 30
        const click = (from, g) => {{ {body} }}
        const t1 = click(760, null), t2 = click(Math.max(t1, 760 - STEP), t1)
        return [t1, t2, click(50, null)]""")
    assert out == [640, 520, 0]


def test_the_danger_check_stays_fast_on_a_long_line_after_git_push(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "sessions" / "toolLabel.ts", """
        const d = (c) => m.toolLabel('Bash', 'shell', { command: c }, (k) => k, (p) => p).danger
        const long = 'git push' + ' '.repeat(800000) + 'x'
        const t0 = performance.now(); const slow = d(long); const ms = performance.now() - t0
        return [slow, ms < 150, d('git push  --force origin main'), d('git push origin main')]""")
    assert out == [False, True, True, False]


def test_forced_or_deleting_pushes_and_find_delete_get_the_danger_badge(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "sessions" / "toolLabel.ts", """
        const d = (c) => m.toolLabel('Bash', 'shell', { command: c }, (k) => k, (p) => p).danger
        return [['git push origin +main', 'git push -uf origin main', 'git push -fu origin main',
                 'git push origin --delete feat', 'git push -d origin feat', 'git push origin :main',
                 'find . -name "*.log" -delete'].map(d),
                ['git push origin main', 'git push -u origin feat/x', 'git push origin main:main',
                 'git push --follow-tags origin main', 'find . -name "*.log"'].map(d)]""")
    assert out[0] == [True] * 7
    assert out[1] == [False] * 5


def test_a_symbol_shortcut_matches_with_option_or_shift_but_not_with_the_altgr_of_windows(tmp_path):
    out = _run_ts(tmp_path, WEB / "commands" / "hotkeyMatch.ts", """
        const ev = (key, o = {}) => ({ key, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...o })
        const gr = { getModifierState: (k) => k === 'AltGraph' }
        return [m.matchStep(ev('\\\\', { ctrlKey: true }), 'mod+\\\\'),                          // US
                m.matchStep(ev('\\\\', { ctrlKey: true, altKey: true, ...gr }), 'mod+\\\\'),     // AZERTY / QWERTZ AltGr on Windows: text
                m.matchStep(ev('\\\\', { ctrlKey: true, ...gr }), 'mod+\\\\'),                   // Ctrl+AltGr+8 on Linux: the shortcut
                m.matchStep(ev('\\\\', { metaKey: true, altKey: true, shiftKey: true }), 'mod+\\\\'),  // French Mac
                m.matchStep(ev('\\\\'), 'mod+\\\\'),                                              // no Ctrl / Cmd
                m.matchStep(ev('k', { ctrlKey: true, altKey: true }), 'mod+k'),                 // a letter keeps its check
                m.matchStep(ev('P', { shiftKey: true }), 'shift+p'), m.matchStep(ev('p'), 'shift+p')]""")
    assert out == [True, False, True, True, False, False, True, False]


def test_a_long_paste_into_the_live_view_is_sent_whole_in_pieces_cut_between_characters(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "browser" / "paste.ts", """
        const text = 'a' + '\\u{1F600}'.repeat(3500)                 // 7001 UTF-16 units
        const parts = m.pasteChunks(text)
        const lone = parts.some((p) => /[\\uD800-\\uDBFF]$/.test(p) || /^[\\uDC00-\\uDFFF]/.test(p))
        return [parts.join('') === text, parts.every((p) => p.length <= 2000), lone, m.pasteChunks('x'.repeat(200000)).join('').length]""")
    assert out == [True, True, False, 100000]


def test_the_live_view_ignores_the_late_close_of_its_previous_socket():
    src = (WEB / "features" / "browser" / "LiveView.tsx").read_text(encoding="utf-8")
    onclose = src[src.index("s.onclose = () => {"):]
    assert onclose.index("if (ws.current !== s) return") < onclose.index("ws.current = null")
    cleanup = src[src.index("stop = true"):]
    assert cleanup.index("s.onclose = s.onmessage = null") < cleanup.index("s.close()")


def test_the_browser_window_asks_again_to_move_the_persons_browser_after_a_close_or_a_failure():
    src = (WEB / "features" / "browser" / "BrowserWindow.tsx").read_text(encoding="utf-8")
    effect = src[src.index("const moved = React.useRef('')"):src.index("const id = person")]
    assert "if (!open) moved.current = ''" in effect
    assert "onError: () => (moved.current = '')" in effect


def test_a_claude_review_is_published_with_the_commit_it_read_and_never_approves_without_it(tmp_path):
    sha = "a" * 40
    out = _run_ts(tmp_path, WEB / "features" / "code" / "prReview.ts", f"""
        const r = (o) => m.parseReview(JSON.stringify({{ repo: 'o/n', number: 7, summary: 's', ...o }}))
        const a = r({{ event: 'APPROVE', sha: '{sha}' }}), b = r({{ event: 'APPROVE' }}), c = r({{ event: 'APPROVE', sha: 'HEAD' }})
        return [a.sha, a.event, m.reviewEvents(a), b.sha ?? null, b.event, m.reviewEvents(b), c.sha ?? null]""")
    assert out == [sha, "APPROVE", ["COMMENT", "APPROVE", "REQUEST_CHANGES"], None, "COMMENT", ["COMMENT", "REQUEST_CHANGES"], None]
    block = (WEB / "features" / "code" / "PrReviewBlock.tsx").read_text(encoding="utf-8")
    assert "r.comments, r.sha)" in block
    assert "sha: pr.head_sha })" in (WEB / "features" / "code" / "PrPane.tsx").read_text(encoding="utf-8")


def test_a_floor_above_a_real_speed_measure_raises_it_instead_of_erasing_it(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "files" / "netSpeed.ts", """
        const store = new Map()
        globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) }
        const a = []
        m.addNetSample(8e6, true); a.push(m.netSpeed())
        m.addNetSample(9e6, false); a.push(m.netSpeed())
        m.addNetSample(5e6, false); a.push(m.netSpeed())
        store.clear(); m.addNetSample(9e6, false); a.push(m.netSpeed())
        return a""")
    assert out == [8e6, 9e6, 9e6, None]


def test_a_shared_audio_no_player_shows_is_dropped_when_it_fails_while_playing(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "files" / "sharedAudio.ts", """
        globalThis.Audio = class extends EventTarget {
          paused = true; ended = false; src = ''
          removeAttribute() { this.src = '' }
          load() {}
        }
        const a = m.takeAudio('/x.mp3'); a.src = '/x.mp3'; a.paused = false
        m.releaseAudio('/x.mp3')
        a.dispatchEvent(new Event('error'))                  // the network went away, still "playing"
        const b = m.takeAudio('/x.mp3')
        return [a.src, a === b]""")
    assert out == ["", False]


def test_a_shortcut_with_shift_on_a_driven_computer_keeps_its_shift(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "devices" / "keys.ts", """
        const k = (key, o = {}) => m.keyInput({ key, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...o })
        return [k('T', { ctrlKey: true, shiftKey: true }), k('t', { ctrlKey: true }), k('A', { shiftKey: true }),
                k('Tab', { shiftKey: true }), k('Shift', { shiftKey: true })]""")
    assert out == [{"a": "key", "keys": "ctrl+shift+t"}, {"a": "key", "keys": "ctrl+t"}, {"a": "type", "text": "A"},
                   {"a": "key", "keys": "shift+tab"}, None]


def test_altgr_or_option_on_a_driven_computer_types_the_character(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "devices" / "keys.ts", """
        const k = (key, o = {}, mac = true) => m.keyInput({ key, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...o }, mac)
        return [k('@', { altGraph: true, ctrlKey: true, altKey: true }, false), k('€', { altGraph: true, ctrlKey: true, altKey: true }, false),
                k('~', { altKey: true }), k('t', { ctrlKey: true, altKey: true }), k('e', { altGraph: true }),
                k('@', { metaKey: true, altKey: true })]""")
    assert out == [{"a": "type", "text": "@"}, {"a": "type", "text": "€"}, {"a": "type", "text": "~"},
                   {"a": "key", "keys": "ctrl+alt+t"}, {"a": "type", "text": "e"}, {"a": "key", "keys": "alt+cmd+@"}]


def test_the_device_view_ignores_the_late_close_of_the_previous_devices_socket():
    src = (WEB / "features" / "devices" / "DeviceLive.tsx").read_text(encoding="utf-8")
    assert "if (ws.current === s) ws.current = null" in src
    cleanup = src[src.index("closed = true"):src.index("}, [id])")]
    assert cleanup.index("sock.onmessage = sock.onclose = null") < cleanup.index("sock.close()")
    assert "setSt(null)" in cleanup and "setSrc('')" in cleanup


def test_a_drag_that_ends_off_the_device_picture_stops_at_its_edge_instead_of_tapping(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "devices" / "point.ts", """
        const r = { left: 100, top: 0, width: 200, height: 400 }
        return [m.picturePoint(200, 200, r, 1080, 2160), m.picturePoint(50, 200, r, 1080, 2160),
                m.picturePoint(50, 500, r, 1080, 2160, true)]""")
    assert out == [{"x": 540, "y": 1080, "sw": 1080, "sh": 2160}, None, {"x": 0, "y": 2160, "sw": 1080, "sh": 2160}]
    src = (WEB / "features" / "devices" / "DeviceLive.tsx").read_text(encoding="utf-8")
    assert "const p1 = at(e.clientX, e.clientY, true)" in src


def test_the_agent_card_delay_is_not_restarted_by_moving_inside_the_same_link():
    src = (WEB / "features" / "agents" / "AgentHover.tsx").read_text(encoding="utf-8")
    over = src[src.index("onPointerOver={(e) => {"):src.index("onPointerLeave=")]
    assert "if (!(openTimer.current && pending.current === link)) show(link, PREVIEW_DELAY_MS)" in over
    show = src[src.index("const show = (el: HTMLAnchorElement"):src.index("const hide =")]
    assert "pending.current = el" in show


def test_a_mail_port_that_is_not_plain_digits_is_refused_not_replaced(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "mail" / "portTls.ts", """
        const known = { '465': 'ssl', '587': 'starttls', '993': 'ssl' }
        return [['', 'abc', '0x3e1', '1e3', '0', '70000', ' 587 ', '0465'].map((v) => m.portNumber(v)),
                ['0465', '0x3e1', '1e3'].map((v) => m.portTls(v, 'starttls', undefined, known).tls)]""")
    assert out == [[None, None, None, None, None, None, 587, 465], ["ssl", "starttls", "starttls"]]
    src = (WEB / "features" / "mail" / "AccountDialog.tsx").read_text()
    assert "|| 993" not in src and "|| 465" not in src and "portNumber(f.smtp_port)" in src


def test_gemini_never_sends_on_a_socket_that_is_not_set_up():
    src = (WEB / "features" / "voice" / "call" / "gemini.ts").read_text(encoding="utf-8")
    assert "this.ws?.send(" not in src                  # every message goes through send(), which checks the socket
    body = src[src.index("private send(obj"):src.index("private flushOutbox")]
    assert "this.ready" in body and "WebSocket.OPEN" in body and "this.outbox.push" in body
    tools = src[src.index("private async tools("):src.index("private send(obj")]
    assert "this.ws === ws" in tools and "[Tool results]" in tools
    assert "this.flushOutbox()" in src[src.index("private async reconnect("):]


def test_openai_a_failed_offer_leaves_no_rejection_behind():
    src = (WEB / "features" / "voice" / "call" / "openai.ts").read_text(encoding="utf-8")
    connect = src[src.index("const opened = new Promise"):src.index("live = true")]
    assert "opened.catch(() => {})" in connect
    early = connect[connect.index("try {"):connect.index("dc.onclose")]
    assert "catch (e)" in early and "window.clearTimeout(openTimer)" in early and "createOffer" in early


def test_a_reserved_project_name_is_an_error_not_a_project_to_reuse():
    src = (WEB / "features" / "workspace" / "CreateProjectTopic.tsx").read_text(encoding="utf-8")
    assert "err.status === 409" not in src and "if (!isApiError(err, 'exists')) throw" in src


def test_a_free_agent_named_in_a_devices_access_shows_it_on(tmp_path):
    """Same rule as devices.agent_allows: the card must not show off a device the agent can use."""
    src = WEB / "features" / "devices" / "access.ts"
    out = _run_ts(tmp_path, src, """const A = 'projects/acme/topics/blog/agents/bot'
        return [m.agentDevice(['agent:' + A], A, false, [], 'd1'), m.agentDevice(['agent:' + A], A, true, [], 'd1'),
                m.agentDevice(['agent:' + A], A, true, ['d1'], 'd1'), m.agentDevice(['project:acme'], A, false, [], 'd1')]""")
    assert out == ["access", "", "switch", ""]


def test_the_add_dialog_title_does_not_claim_a_connection_that_the_row_may_deny():
    en = (WEB / "i18n" / "en.ts").read_text(encoding="utf-8")
    assert "connected" not in re.search(r"'devices.add.ready': \"([^\"]*)\"", en).group(1)  # the dialog stays open while the device may go offline


def test_the_help_after_adding_a_device_does_not_list_the_modes_of_the_selector():
    en = (WEB / "i18n" / "en.ts").read_text(encoding="utf-8")
    for key in ("readyDesc", "readyPhone"):
        text = re.search(r"'devices.add." + key + r"': \"([^\"]*)\"", en).group(1)
        assert "View only" not in text and "Control" not in text and "Power" not in text


def test_the_add_help_after_a_mac_app_does_not_ask_for_a_terminal(tmp_path):
    src = WEB / "features" / "devices" / "addHelp.ts"
    out = _run_ts(tmp_path, src, "return ['darwin', 'android', 'linux', 'windows'].map(m.offlineHelpKey)")
    assert out == ["devices.offlineHelp.mac", "devices.offlineHelp.android", "devices.offlineHelp", "devices.offlineHelp"]
    en = (WEB / "i18n" / "en.ts").read_text(encoding="utf-8")
    assert "terminal" not in re.search(r"'devices.add.readyDesc': \"([^\"]*)\"", en).group(1)
    assert "menu bar" in re.search(r"'devices.offlineHelp.mac': \"([^\"]*)\"", en).group(1)


def test_the_mac_app_download_error_is_written_in_the_language_of_the_moment(tmp_path):
    src = WEB / "features" / "devices" / "addHelp.ts"
    out = _run_ts(tmp_path, src, """const en = (k, v) => k + '|' + (v ? v.message : '')
        const zh = (k, v) => 'zh:' + k + '|' + (v ? v.message : '')
        const errs = [m.macError(502, {}), m.macError(500, { message: 'boom' }), m.macError(500, { error: 'sign_tool_missing' }), { kind: 'network' }]
        return errs.map((e) => [m.macErrorText(en, e), m.macErrorText(zh, e)])""")
    assert out == [
        ["devices.add.macAppFailed|502", "zh:devices.add.macAppFailed|502"],
        ["devices.add.macAppFailed|boom", "zh:devices.add.macAppFailed|boom"],
        ["devices.add.macAppNoTool|", "zh:devices.add.macAppNoTool|"],
        ["devices.add.macAppFailed|common.networkError|", "zh:devices.add.macAppFailed|zh:common.networkError|"],
    ]
    page = (WEB / "features" / "devices" / "DevicesSettings.tsx").read_text(encoding="utf-8")
    assert "setMacErr(" in page and "setMacError" not in page


def test_the_device_modes_guide_falls_back_to_the_feature_switch_when_no_device_is_confirmed():
    src = (WEB / "features" / "whatsnew" / "showcases.ts").read_text(encoding="utf-8")
    line = next(x for x in src.splitlines() if x.lstrip().startswith("'device-functions':"))
    assert "targets: ['device-functions', 'devices-feature']" in line


LISTEN_AUDIO = WEB / "features" / "voice" / "listen-audio.ts"


def test_one_kana_in_an_answer_does_not_disable_listen(tmp_path):
    out = _run_ts(tmp_path, LISTEN_AUDIO, """return [
        m.isJapanese('Here is the recipe for ramen (ラーメン): boil water, add the noodles and wait four minutes.'),
        m.isJapanese('ラーメンの作り方を説明します。お湯を沸かしてください。'),
        m.isJapanese('拉面的做法很简单。'),
        m.isJapanese('No Japanese at all.'),
        m.isJapanese('ramen (ラーメン)'),
        m.isJapanese('I like すし'),
        m.isJapanese('日本語を話します。')]""")
    assert out == [False, True, False, False, False, False, True]   # a short answer quoting a word stays readable


def test_japanese_in_a_code_block_does_not_disable_listen(tmp_path):
    """The server skips code blocks when it reads an answer: Japanese inside one says nothing of the answer's language."""
    out = _run_ts(tmp_path, LISTEN_AUDIO, """return [
        m.isJapanese('Here is the file:\\n```\\nラーメンの作り方を説明します。お湯を沸かしてください。\\n```\\nRun it.'),
        m.isJapanese('Unclosed:\\n```\\nラーメンの作り方を説明します。'),
        m.isJapanese('ラーメンの作り方を説明します。\\n```\\nprint(1)\\n```')]""")
    assert out == [False, False, True]


def test_a_listen_part_the_browser_refuses_to_play_is_said(tmp_path):
    """play() rejected by the autoplay rules used to end each part silently: it now says why, and listen.tsx shows
    an error when no part could be heard. The element is made in the click and reused for every part."""
    out = _run_ts(tmp_path, LISTEN_AUDIO, """
        const made = []
        globalThis.Audio = class { constructor(src) { this.src = src; made.push(this) }
          play() { return this.src.startsWith('data:') ? Promise.resolve()
            : this.src === 'refused' ? Promise.reject(new Error('NotAllowedError')) : (setTimeout(() => this.onended(), 0), Promise.resolve()) } }
        const a = m.unlockedAudio()
        const signal = new AbortController().signal
        return [await m.play(a, 'refused', signal), await m.play(a, 'ok.wav', signal), made.length]""")
    assert out == ["NotAllowedError", None, 1]
    src = (WEB / "features" / "voice" / "listen.tsx").read_text(encoding="utf-8")
    assert "'failed'" in src and "fail({ code: 'failed'" in src and "unlockedAudio()" in src


def test_a_partial_listen_is_said_unless_it_was_stopped(tmp_path):
    """A part that fails (503) or a stream cut short used to close the card without a word once one part was heard."""
    out = _run_ts(tmp_path, LISTEN_AUDIO, """
        const o = (s) => m.listenOutcome({ parts: 3, said: 3, heard: 3, done: true, stopped: false, errored: false, ...s })
        return [o({}), o({ heard: 2 }), o({ said: 1, heard: 1, done: false }), o({ said: 1, heard: 1 }), o({ done: false }),
                o({ heard: 0 }), o({ heard: 1, stopped: true }), o({ said: 1, heard: 1, done: false, errored: true }),
                o({ parts: undefined, said: 2, heard: 2 })]""")
    assert out == ["ok", "incomplete", "incomplete", "incomplete", "incomplete", "failed", "ok", "ok", "ok"]
    src = (WEB / "features" / "voice" / "listen.tsx").read_text(encoding="utf-8")
    assert "listenOutcome({" in src and "'listen.incomplete'" in src


def test_a_chart_scale_stays_finite_at_the_ends_of_the_float_range(tmp_path):
    """1.7e308 made a max of Infinity, 5e-324 a max of 0: the chart drew NaN coordinates."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts",
                  "return [[1.7e308], [-1.7e308], [5e-324], [3, 1.7e308]].map((v) => m.chartScale(v))")
    for sc in out:
        assert isinstance(sc["min"], (int, float)) and isinstance(sc["max"], (int, float)), out   # null = not finite
        assert sc["max"] > sc["min"] and all(isinstance(t, (int, float)) for t in sc["ticks"]), out


def test_after_offers_no_task_that_already_waits_for_this_one(tmp_path):
    """A waits for B, C waits for A: B's "After" offered A and C, and the server refused both (a loop)."""
    out = _run_ts(tmp_path, WEB / "features" / "tasks" / "model.ts", """
        const ts = [{id: 'A', after: ['B']}, {id: 'B', after: []}, {id: 'C', after: ['A']}, {id: 'D'}]
        const many = Array.from({length: 21}, (_, i) => ({id: 'x' + i, after: []}))
        return [m.afterOptions(ts[1], ts), m.afterOptions(ts[0], ts),
                m.afterOptions({id: 'y', after: many.slice(0, 20).map((x) => x.id)}, [...many, {id: 'y'}])]""")
    assert out == [["D"], ["D"], []]



def test_the_csv_delimiter_is_guessed_on_the_first_record_even_with_a_line_break_in_a_header(tmp_path):
    src = (WEB / "features" / "files" / "rich.tsx").read_text(encoding="utf-8")
    part = src[src.index("function guessDelimiter("):src.index("const ROWS_STEP")]
    (tmp_path / "mod.ts").write_text("const extOf = (n: string) => n.split('.').pop()\nexport " + part, encoding="utf-8")
    out = _run_ts(tmp_path, tmp_path / "mod.ts", """return [
        m.guessDelimiter('"Nom\\ncomplet";"Ville";"Pays"\\nA;B;C', 'a.csv'),
        m.guessDelimiter('"Nom\\r\\ncomplet";"Ville";"Pays"\\r\\nA;B;C', 'a.csv'),
        m.guessDelimiter('a;b;c\\n1,2;3;4', 'a.csv'), m.guessDelimiter('a,b', 'a.csv'), m.guessDelimiter('x', 'a.tsv')]""")
    assert out == [";", ";", ";", ",", "\t"]



def test_a_lone_inch_mark_in_a_csv_header_does_not_hide_its_semicolons(tmp_path):
    src = (WEB / "features" / "files" / "rich.tsx").read_text(encoding="utf-8")
    part = src[src.index("function guessDelimiter("):src.index("const ROWS_STEP")]
    (tmp_path / "mod.ts").write_text("const extOf = (n: string) => n.split('.').pop()\nexport " + part, encoding="utf-8")
    out = _run_ts(tmp_path, tmp_path / "mod.ts", """return [
        m.guessDelimiter('ref;taille 5";description\\n1;10;"rouge, vert, bleu, jaune"\\n2;12;"a, b, c"', 'a.csv'),
        m.guessDelimiter('"a ""x"", y";b;c\\n1,2,3,4,5', 'a.csv'),
        m.guessDelimiter('"Nom\\ncomplet";"Ville";"Pays"\\nA,B,C,D', 'a.csv')]""")
    assert out == [";", ";", ";"]


def test_an_inch_mark_before_a_quoted_csv_header_cell_does_not_hide_its_commas(tmp_path):
    """The quoted text was cut by a regex that took 5" for an opening quote: the commas up to the next quote went."""
    src = (WEB / "features" / "files" / "rich.tsx").read_text(encoding="utf-8")
    part = src[src.index("function guessDelimiter("):src.index("const ROWS_STEP")]
    (tmp_path / "mod.ts").write_text("const extOf = (n: string) => n.split('.').pop()\nexport " + part, encoding="utf-8")
    out = _run_ts(tmp_path, tmp_path / "mod.ts", """return [
        m.guessDelimiter('id,size 5",h3,h4,"x;y;z"\\n1,2,3,4,5', 'a.csv'),
        m.guessDelimiter('a,b 5",c\\n1,2,3', 'a.csv'),
        m.guessDelimiter('"a;b";c;d\\n1;2;3', 'a.csv'),
        m.guessDelimiter('"a ""x;y"", z";b;c\\r\\n1;2;3', 'a.csv'),
        m.guessDelimiter('a|b|c', 'a.csv')]""")
    assert out == [",", ",", ";", ";", "|"]

def test_a_pdf_page_keeps_its_picture_when_the_sharper_one_fails_after_a_zoom():
    src = (WEB / "features" / "files" / "pdfPages.tsx").read_text(encoding="utf-8")
    assert "const failed = src !== null && failedUrl === src" in src     # not the address wanted after the zoom
    assert "img.onerror = () => live && setFailedUrl(want)" in src        # a failed preload is not tried again
    assert "onError={() => setFailedUrl(src)}" in src                     # the picture shown failed: the error


def test_names_and_previews_cut_at_a_length_never_keep_half_an_emoji():
    """A cut on .slice could keep half of an emoji: a broken name sent to the server, encodeURIComponent throwing."""
    cuts = {"agents/GroupForm.tsx": "clip(s, 59)", "agents/AgentPage.tsx": ".split('\\n')[0], 90)",
            "agents/OfficeCustom.tsx": "clip(last.text || '', 300)", "team/SendTo.tsx": "clip(initial.trim(), TEXT_MAX)"}
    for f, cut in cuts.items():
        src = (WEB / "features" / f).read_text(encoding="utf-8")
        assert cut in src and re.search(r"import \{[^}]*\bclip\b[^}]*\} from '@/lib/format'", src), f
    assert "const firstLine = (s: string) => clip(" in (WEB / "features" / "agents" / "AgentPage.tsx").read_text()


def test_clip_never_ends_on_half_an_emoji(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "format.ts",
                  "const s = 'A'.repeat(58) + '🚀 extra'; return [m.clip(s, 59), m.clip('x'.repeat(89) + '🎉 fin', 90)]"
                  ".map((c) => { try { encodeURIComponent(c); return c.length } catch { return -1 } })")
    assert out == [58, 89]



def test_flicking_through_heavy_videos_queues_no_copy_only_one_left_open_does(tmp_path):
    # each preview opened then left at once asked the server for an encode (never cancelled): 20 queued, then refused
    out = _run_ts_stubbed(tmp_path, WEB / "features/files/preloadCopy.ts", """
      const info = { auto: 1080, qualities: [{ q: 1080, state: 'none' }] }
      for (let i = 0; i < 25; i++) {
        m.usePreloadCopy(`clip${i}.mp4`, info, true)
        globalThis.left.splice(0).forEach((f) => f())     // the next video replaces this preview
      }
      m.usePreloadCopy('kept.mp4', info, true)
      await new Promise((r) => setTimeout(r, 5200))
      return globalThis.asked""",
                          prelude="globalThis.asked = []\nglobalThis.left = []\n"
                                  "globalThis.R = { useRef: (v) => ({ current: v }), "
                                  "useEffect: (f) => { const c = f(); if (c) globalThis.left.push(c) } }\n",
                          swap={"import * as React from 'react'": "const React = globalThis.R",
                                "import { useQueryClient } from '@tanstack/react-query'":
                                    "const useQueryClient = () => ({ setQueryData() {} })",
                                "import { api } from '@/lib/api'":
                                    "const api = { post: (u, b) => (globalThis.asked.push(b.path), Promise.resolve({})) }",
                                "import { videoInfoKey, type VideoInfo } from './videoQuality'":
                                    "const videoInfoKey = (p, v) => ['files', 'video', p, v ?? null]"})
    assert out == ["kept.mp4"]


def test_a_hidden_browser_line_stays_hidden_at_the_end_of_its_turn(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "browser" / "hidden.ts", """
        m.hideLine('s', true)
        return [m.lineHidden('s', true), m.lineHidden('s', true), m.lineHidden('s', false), m.lineHidden('s', true)]""")
    assert out == [True, True, True, False]


def test_a_tab_back_from_the_browser_cache_never_writes_a_message_another_tab_took(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "mail" / "localDraft.ts", """
        const store = new Map()
        globalThis.localStorage = {getItem: (k) => store.has(k) ? store.get(k) : null, get length() { return store.size },
          key: (i) => [...store.keys()][i] ?? null,
          setItem: (k, v) => { if (globalThis.full) throw new Error('QuotaExceededError'); store.set(k, String(v)) },
          removeItem: (k) => store.delete(k)}
        globalThis.document = {addEventListener() {}}
        globalThis.indexedDB = {open() { const r = {}; setTimeout(() => r.onerror && r.onerror()); return r }}
        const held = new Map(), queue = []
        const grant = (name, cb) => { held.set(name, true); Promise.resolve(cb({name})).then(() => {
          held.delete(name); const i = queue.findIndex((q) => q.name === name)
          if (i >= 0) { const [q] = queue.splice(i, 1); grant(q.name, q.cb) } }) }
        Object.defineProperty(globalThis, 'navigator', {configurable: true, value: {locks: {
          request(name, opts, cb) { if (!held.has(name)) grant(name, cb); else if (opts.ifAvailable) cb(null)
            else queue.push({name, cb}); return Promise.resolve() },
          query: async () => ({held: [...held.keys()].map((name) => ({name})), pending: queue.map((q) => ({name: q.name}))})}}})
        const win = () => { const l = {}; return {setInterval: () => 0, clearInterval() {},
          addEventListener(t, f) { (l[t] ||= []).push(f) }, removeEventListener(t, f) { l[t] = (l[t] || []).filter((x) => x !== f) },
          fire(t) { for (const f of [...(l[t] || [])]) f() }} }
        const tick = () => new Promise((r) => setTimeout(r, 5))
        const wa = win(); globalThis.window = wa
        const A = await import('./mod.ts?tab=A')
        const wb = win(); globalThis.window = wb
        const B = await import('./mod.ts?tab=B')
        const msg = {mode: 'new', acc: 'x', to: ['bob@example.com'], cc: [], bcc: [], subject: 's', text: 'hi', kept: [],
                     showCc: false, files: 0}
        let lostA = 0
        globalThis.window = wa
        const slot = A.newSlot()
        A.holdCompose(slot, false, () => lostA++)
        A.saveCompose(slot, msg)
        await tick()
        wa.fire('pagehide'); await tick()                     // A leaves; B opens the page and takes the message
        globalThis.window = wb
        const got = B.loadCompose()
        B.holdCompose(slot, true, () => {})
        await tick()
        globalThis.window = wa
        wa.fire('pageshow'); await tick()                     // Back in A: B holds the message, A is told
        if (!lostA) A.saveCompose(slot, {...msg, text: 'edited in A'})   // (Compose: a closed dialog writes nothing)
        // an untouched dialog (no copy left) comes back as it was
        let lostC = 0
        const other = A.newSlot()
        A.holdCompose(other, false, () => lostC++)
        wa.fire('pagehide'); wa.fire('pageshow'); await tick()
        // a full storage drops the copy: coming back, the dialog keeps its message (it was closed, text lost)
        let lostF = 0
        const full = A.newSlot()
        A.holdCompose(full, false, () => lostF++)
        A.saveCompose(full, msg)
        globalThis.full = true
        A.saveCompose(full, {...msg, text: 'too long'})
        globalThis.full = false
        await tick()
        wa.fire('pagehide'); await tick(); wa.fire('pageshow'); await tick()
        return [got && got.slot === slot, lostA, JSON.parse(store.get('mx-mail-compose:' + slot)).text, lostC,
                held.has('mx-mail-compose:' + other), store.has('mx-mail-compose:' + full), lostF,
                held.has('mx-mail-compose:' + full)]""")
    assert out == [True, 1, "hi", 0, True, False, 0, True]


def test_a_browser_line_hidden_just_after_its_turn_comes_back_in_the_next_turn(tmp_path):
    # x within the 15 s after a turn (idle, `using` still true): the next turn that uses the browser shows the line
    out = _run_ts(tmp_path, WEB / "features" / "browser" / "hidden.ts", """
        m.hideLine('s', true)
        return [m.lineHidden('s', true), m.lineHidden('s', false), m.lineHidden('s', true)]""")
    assert out == [True, True, False]


def test_a_hidden_browser_line_follows_the_browser_use_not_the_turn_count_when_a_message_is_queued(tmp_path):
    # With a message queued the session stays running from one turn to the next while the count goes up at the end of
    # each turn, and `using` stays true up to 15 s after it. Each step: the server state (using, turns, running), only
    # `using` being read.
    out = _run_ts(tmp_path, WEB / "features" / "browser" / "hidden.ts", """
        const seen = (sid, steps) => steps.map(([u, t, r]) => m.lineHidden(sid, u))
        m.hideLine('a', true)                               // x during turn 1, Claude using the browser
        const a = seen('a', [[true, 1, true], [false, 1, true]])   // queued turn 2 starts without the browser
        m.hideLine('b', true)                               // x after turn 1, before the queued turn starts
        const b = seen('b', [[false, 1, true], [true, 1, true]])   // turn 2: Claude uses the browser again
        return [a, b]""")
    assert out == [[True, True], [True, False]]


def test_a_hidden_browser_line_comes_back_for_a_new_browser_use_begun_while_the_session_was_away(tmp_path):
    # x during use 1, the user leaves the session (the line is not mounted: lineHidden not called), use 1 ends and use 2
    # begins; on return the first render already sees `using`: the start of the use tells them apart
    out = _run_ts(tmp_path, WEB / "features" / "browser" / "hidden.ts", """
        m.hideLine('s', true, 100)
        const same = m.lineHidden('s', true, 100)
        return [same, m.lineHidden('s', true, 200)]""")
    assert out == [True, False]


def test_a_damaged_list_of_reply_drafts_never_stops_a_reply_from_being_saved(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "mail" / "localDraft.ts", """
        const store = new Map()
        globalThis.localStorage = {getItem: (k) => store.has(k) ? store.get(k) : null,
                                   setItem: (k, v) => { store.set(k, String(v)) }, removeItem: (k) => store.delete(k)}
        const res = []
        for (const bad of ['{"u|INBOX|1":null,"u|INBOX|2":{"folder":"INBOX"}}', '[1,2]', '"x"']) {
          store.set('mx-mail-replies', bad)
          m.rememberReply('u', {folder: 'Drafts', uid: 9}, {folder: 'INBOX', uid: 4})
          res.push(m.replyOf('u', {folder: 'Drafts', uid: 9}))
        }
        return res""")
    assert out == [{"folder": "INBOX", "uid": 4}] * 3


def test_a_long_pdf_mounts_only_the_pages_around_the_one_read(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "files" / "pdfWindow.ts", """
        return [m.pageWindow(1, 12), m.pageWindow(1, 50000), m.pageWindow(25000, 50000), m.pageWindow(50000, 50000),
                m.pageWindow(5, 201)]""")
    assert out == [[1, 12], [1, 61], [24970, 25030], [49940, 50000], [1, 61]]


def test_a_line_selected_in_a_pr_file_is_kept_only_while_the_diff_is_the_one_it_was_picked_in(tmp_path):
    # the selection is a row index: a new revision that inserts a line moved the draft comment onto another line
    out = _run_ts(tmp_path, WEB / "features" / "code" / "diffKey.ts", """
        const line = (t, o, n, s) => ({ t, o, n, s })
        const a = [{ head: '@@ -1,2 +1,2 @@', lines: [line(' ', 1, 1, 'x'), line('+', null, 2, 'let padding=40')] }]
        const same = JSON.parse(JSON.stringify(a))
        const inserted = [{ head: '@@ -1,2 +1,3 @@', lines: [line('+', null, 1, 'new'), line(' ', 1, 2, 'x'), line('+', null, 3, 'let padding=40')] }]
        return [m.diffKey(a) === m.diffKey(same), m.diffKey(a) === m.diffKey(inserted)]""")
    assert out == [True, False]
    src = _src("features", "code", "PrPane.tsx")
    assert "const stale = sel != null && pickedOn !== key0" in src and "if (!sel || stale || !text.trim()) return" in src
    assert "sel={stale ? null : sel}" in src


def test_a_ctrl_wheel_notch_in_lines_or_pages_zooms_like_one_in_pixels(tmp_path):
    # Firefox sends deltaMode 1 (3 lines a notch) with Ctrl + wheel: 3 never reached the 30 px threshold
    out = _run_ts(tmp_path, WEB / "features" / "files" / "wheelDelta.ts", """
        const notch = (dy, mode) => Math.abs(m.wheelPixels(dy, mode)) >= 30
        return [notch(100, 0), notch(-3, 1), notch(1, 2), notch(2, 0), m.wheelPixels(7, 0)]""")
    assert out == [True, True, True, False, 7]                     # a pinch's small pixel deltas still add up
    for f in ("textZoom.tsx", "pdfPages.tsx"):
        assert "acc += wheelPixels(e.deltaY, e.deltaMode)" in (WEB / "features" / "files" / f).read_text(encoding="utf-8")


def test_the_pdf_counter_follows_pages_of_different_heights(tmp_path):
    # two 598 px pages then four 224 px ones (8 px apart): the page crossing the middle of the screen, not a share of the scroll height
    out = _run_ts(tmp_path, WEB / "features" / "files" / "pdfWindow.ts", """
        const heights = [598, 598, 224, 224, 224, 224]
        let y = 8
        const boxes = heights.map((h, i) => { const b = { n: i + 1, top: y, bottom: y + h }; y += h + 8; return b })
        const at = (n) => m.pageAtMiddle(boxes, (boxes[n - 1].top + boxes[n - 1].bottom) / 2)
        // a window of a long file: pages 61..91 mounted, the middle in the block above, then below
        const win = [{ n: 61, top: 1000, bottom: 1100 }, { n: 62, top: 1108, bottom: 1208 }]
        return [[1, 2, 3, 4, 5, 6].map(at), m.pageAtMiddle(boxes, 3), m.pageAtMiddle(win, 500), m.pageAtMiddle(win, 5000), m.pageAtMiddle(win, 1104), m.pageAtMiddle([], 10)]""")
    assert out == [[1, 2, 3, 4, 5, 6], None, None, None, 61, None]


def test_the_blocks_of_a_very_long_pdf_stay_under_what_a_browser_can_scroll(tmp_path):
    # 50 000 pages of 1 250 px: 62 M px laid out in one element, beyond the ~33.5 M of Chromium: the page was then nowhere
    out = _run_ts(tmp_path, WEB / "features" / "files" / "pdfWindow.ts", """
        const unit = 1250
        const f = m.spacerScale(50000, unit)
        const u = unit * f
        // 61 pages mounted from 24 971, the block above ends at the first box, the one below starts at the last
        const boxes = [{ n: 24971, top: 1000, bottom: 2250 }, { n: 25031, top: 80000, bottom: 81250 }]
        return [m.spacerScale(300, unit), m.spacerScale(5000, unit), f < 0.17 && f * 50000 * unit <= m.MAX_SPACER,
                m.pageInSpacer(boxes, 999, u, 50000), m.pageInSpacer(boxes, 1000 - 3 * u + 1, u, 50000), m.pageInSpacer(boxes, 81250 + 2.5 * u, u, 50000),
                m.pageInSpacer(boxes, -1e9, u, 50000), m.pageInSpacer(boxes, 1e12, u, 50000), m.pageInSpacer([], 0, u, 50000)]""")
    assert out == [1, 1, True, 24970, 24968, 25034, 1, 50000, 1]


def test_a_segmented_control_whose_value_is_not_an_option_can_still_be_reached_with_tab():
    # Usage -> Tokens with a custom period passes value='': every option had tabIndex=-1 and Tab skipped the group
    src = (WEB / "components" / "ui" / "segmented.tsx").read_text(encoding="utf-8")
    assert "tabIndex={active || (at < 0 && i === 0) ? 0 : -1}" in src
    assert "const at = options.findIndex((o) => o.value === value)" in src


def test_a_path_that_the_browser_reads_as_another_host_is_not_internal(tmp_path):
    # '/\\site' and '/<tab>/site' are '//site' for the browser: react-router failed then loaded that site in the tab
    out = _run_ts_stubbed(tmp_path, WEB / "lib" / "utils.ts", r"""
        return ['/tasks', '/sessions/x?y=1', '/\\example.org/login', '/\t/example.org', '//example.org', 'https://x.org', '']
          .map((p) => m.isInternalPath(p))""",
                          swap={"import { clsx, type ClassValue } from 'clsx'\n": "", "export { slugify } from './slug'\n": "",
                                "import { twMerge } from 'tailwind-merge'\n": ""})
    assert out == [True, True, False, False, False, False, False]


def test_a_base_group_saved_with_the_other_kind_shows_once_in_its_own_section(tmp_path):
    out = _run_ts(tmp_path, WEB / "components" / "shell" / "appsLayout.ts",
                  "return m.resolveLayout([{id: 'features', title: '', kind: 'extensions', items: ['/x/a']}],"
                  " ['/files', '/git'], ['/x/a']).map((g) => [g.id, g.kind, g.items])")
    assert out == [["features", "features", ["/files", "/git"]], ["extensions", "extensions", ["/x/a"]]]


TURN_TIME = WEB / "pages" / "sessions" / "turnTime.ts"


def test_a_result_line_shows_the_time_since_the_turn_started_not_claude_codes_last_stretch(tmp_path):
    out = _run_ts(tmp_path, TURN_TIME, """return [
        m.turnMs(4000, 2000, 602),      // woken again by a background sub-agent: 23 min 18 s, not 4 s
        m.turnMs(58409, 1050, 1000),    // a plain turn: Claude Code's figure when the clock says less
        m.turnMs(30000, 1100, 1000),    // the start of the process counts too
        m.turnMs(4000, 2000, null),     // turn start in an older page not loaded: Claude Code's figure
        m.turnMs(0, 900, 1000),         // a result written before the turn start (clock): never negative
      ]""")
    assert out == [1_398_000, 58_409, 100_000, 4000, 0]


def test_alt_with_a_symbol_off_a_mac_stays_a_shortcut_on_a_driven_computer(tmp_path):
    # Alt+. in bash on Windows (last argument) was typed as "." since Option-on-a-Mac characters are typed
    out = _run_ts(tmp_path, WEB / "features" / "devices" / "keys.ts", """
        const k = (key, o = {}, mac = false) => m.keyInput({ key, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...o }, mac)
        return [k('.', { altKey: true }), k('-', { altKey: true }), k('-', { ctrlKey: true, altKey: true }),
                k('[', { altKey: true }), k('<', { altKey: true, shiftKey: true }),
                k('-', { ctrlKey: true, altKey: true }, true), k('@', { altKey: true, altGraph: true }),
                k('.', { altKey: true }, true)]""")
    assert out == [{"a": "key", "keys": "alt+."}, {"a": "key", "keys": "alt+-"}, {"a": "key", "keys": "ctrl+alt+-"},
                   {"a": "key", "keys": "alt+["}, {"a": "key", "keys": "alt+shift+<"}, {"a": "key", "keys": "ctrl+alt+-"},
                   {"a": "type", "text": "@"}, {"a": "type", "text": "."}]


def test_ctrl_alt_with_a_symbol_without_the_altgraph_state_is_typed_on_a_driven_computer(tmp_path):
    # left Ctrl+Alt used as AltGr (or a remote desktop) reports no AltGraph: "@" went out as the shortcut "ctrl+alt+@"
    out = _run_ts(tmp_path, WEB / "features" / "devices" / "keys.ts", """
        const k = (key, o = {}) => m.keyInput({ key, ctrlKey: true, altKey: true, metaKey: false, shiftKey: false,
                                                 getModifierState: () => false, ...o }, false)
        return [k('@', { code: 'Digit0' }), k('€', { code: 'KeyE' }), k('€'), k('{', { code: 'Digit7' }),
                k('-', { code: 'Minus' }), k('t', { code: 'KeyT' }), k('5', { code: 'Digit5' }),
                k('.', { code: 'Period', ctrlKey: false })]""")
    assert out == [{"a": "type", "text": "@"}, {"a": "type", "text": "€"}, {"a": "type", "text": "€"},
                   {"a": "type", "text": "{"}, {"a": "key", "keys": "ctrl+alt+-"}, {"a": "key", "keys": "ctrl+alt+t"},
                   {"a": "key", "keys": "ctrl+alt+5"}, {"a": "key", "keys": "alt+."}]


def test_dead_keys_ime_text_and_function_keys_reach_a_driven_computer(tmp_path):
    # ^ then e typed "e" (the dead key was dropped), an IME typed nothing, F1-F12 and Insert were ignored
    out = _run_ts(tmp_path, WEB / "features" / "devices" / "keys.ts", """
        const k = (key, o = {}) => m.keyInput({ key, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...o }, false)
        return [k('F5'), k('F12', { ctrlKey: true }), k('Insert', { shiftKey: true }),
                k('e', { isComposing: true }), k('Enter', { isComposing: true }),
                m.composedText?.('ê', false), m.composedText?.('ê', true), m.composedText?.('', false)]""")
    assert out == [{"a": "key", "keys": "f5"}, {"a": "key", "keys": "ctrl+f12"}, {"a": "key", "keys": "shift+insert"},
                   None, None, {"a": "type", "text": "ê"}, None, None]
    live = (WEB / "features" / "devices" / "DeviceLive.tsx").read_text(encoding="utf-8")
    field = live[live.index("<textarea"):live.index("<img")]
    assert "onKeyDown={onKeyDown}" in field and "onCompositionEnd=" in field and "onInput=" in field
    assert "isComposing: e.nativeEvent.isComposing" in live and "keyField.current?.focus(" in live


def _drawer_release(tmp_path: Path, moves: list) -> bool:
    """Drive the drawer's swipe hook (drawer.tsx, its JSX left out) through touches [(x, ms)], True when it closes."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = (WEB / "components" / "ui" / "drawer.tsx").read_text(encoding="utf-8")
    hook = src[src.index("function useSwipeClose"):]
    hook = hook[:hook.index("\n}\n") + 3]
    (tmp_path / "hook.ts").write_text("const React = { useRef: (v) => ({ current: v }), useCallback: (f) => f }\n"
                                      "const NO_DRAG = '[data-no-drag]'\nexport " + hook, encoding="utf-8")
    (tmp_path / "main.mjs").write_text(f"""
let now = 0
globalThis.performance = {{ now: () => now }}
globalThis.MutationObserver = class {{ observe() {{}} disconnect() {{}} }}
const on = {{}}
const node = {{ style: {{}}, offsetWidth: 320, addEventListener: (k, f) => {{ on[k] = f }}, getAttribute: () => 'open' }}
const {{ useSwipeClose }} = await import('./hook.ts')
let closed = false
useSwipeClose('right', () => {{ closed = true }}, {{ current: null }})(node)
const t = (x) => ({{ touches: [{{ clientX: x, clientY: 0 }}], target: {{ closest: () => null }}, preventDefault() {{}} }})
on.touchstart(t(0))
for (const [x, ms] of {json.dumps(moves)}) {{ now = ms; on.touchmove(t(x)) }}
on.touchend()
console.log(JSON.stringify(closed))
""", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_drawer_pushed_back_fast_towards_its_place_stays_open(tmp_path):
    slow = [[10, 0], [30, 300], [60, 600], [96, 900]]            # slowly to 90 px (under 30 % of 320 px)...
    assert _drawer_release(tmp_path, slow + [[46, 940]]) is False   # ...then fast back to 40 px: no close
    assert _drawer_release(tmp_path, slow[:3] + [[90, 640]]) is True   # a fast flick towards the edge closes


def _sheet_follows(tmp_path: Path, chain: str) -> bool:
    """A finger put on the innermost element of `chain` (sheet > ... > input, `!` = data-no-drag) then moved down:
    True when the sheet follows it (sheet-drag.ts on a small fake DOM)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = (WEB / "components" / "ui" / "sheet-drag.ts").read_text(encoding="utf-8")
    (tmp_path / "drag.ts").write_text(src.replace("from 'react'", "from './react.mjs'")
                                      .replace("from '@/stores/media'", "from './media.mjs'"), encoding="utf-8")
    (tmp_path / "react.mjs").write_text("export const useRef = (v) => ({ current: v })\n"
                                        "export const useCallback = (f) => f\nexport const useMemo = (f) => f()\n")
    (tmp_path / "media.mjs").write_text("export const isCompact = () => true\n")
    (tmp_path / "main.mjs").write_text(f"""
globalThis.HTMLElement = class {{
  constructor(tag, noDrag, parent) {{ this.tag = tag; this.noDrag = noDrag; this.parentElement = parent; this.style = {{}} }}
  matches(sel) {{ return sel.split(',').map((s) => s.trim()).some((s) => s === this.tag || (s === '[data-no-drag]' && this.noDrag)) }}
  closest(sel) {{ for (let e = this; e; e = e.parentElement) if (e.matches(sel)) return e; return null }}
}}
globalThis.HTMLInputElement = class extends HTMLElement {{ type = 'text' }}
globalThis.document = {{ activeElement: null }}
globalThis.getComputedStyle = () => ({{ overflowY: 'visible' }})
globalThis.MutationObserver = class {{ observe() {{}} disconnect() {{}} }}
const on = {{}}
let el = new HTMLElement('div', false, null)
const sheet = Object.assign(el, {{ offsetHeight: 400, addEventListener: (k, f) => {{ on[k] = f }}, getAttribute: () => 'open' }})
for (const part of {json.dumps(chain.split(">")[1:])}) {{
  const tag = part.replace('!', '')
  el = tag === 'input' ? new HTMLInputElement(tag, part.includes('!'), el) : new HTMLElement(tag, part.includes('!'), el)
}}
const {{ useSheetDrag }} = await import('./drag.ts')
useSheetDrag(() => {{}}, () => true)(sheet)
const t = (y) => ({{ touches: [{{ clientX: 0, clientY: y }}], target: el, preventDefault() {{}} }})
on.touchstart(t(0)); on.touchmove(t(20)); on.touchmove(t(60))
console.log(JSON.stringify(!!sheet.style.transform))
""", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_an_unfocused_field_in_a_no_drag_area_never_drags_the_sheet(tmp_path):
    assert _sheet_follows(tmp_path, "sheet>div>input") is True          # a search at the top of a sheet: it drags
    assert _sheet_follows(tmp_path, "sheet>div!>div>form>input") is False   # the address bar of a no-drag panel


def test_the_restore_of_an_undone_file_sends_only_its_paths():
    # Without paths, /api/code/undo put back every file changed since the undo, not only the undone one.
    src = (WEB / "features" / "code" / "ChangesPane.tsx").read_text(encoding="utf-8")
    body = src[src.index("function useRestore("):src.index("function UndoBarView()")]
    assert "codeApi.restore(repo.root, repo.pre, paths)" in body and "undo: out.undo, paths: done }" in body


def test_a_second_undo_keeps_the_restore_of_the_first(tmp_path):
    # The bar held one undo: undoing b.ts after a.ts made a.ts impossible to restore.
    out = _run_ts(tmp_path, WEB / "features" / "code" / "undoStack.ts", """
        const a = m.stackUndo(null, {id: 1, label: 'a.ts', files: 1, back: [{root: '/r', undo: 'A', paths: ['a.ts']}], expires: 20}, 5)
        const b = m.stackUndo(a, {id: 2, label: 'b.ts', files: 1, back: [{root: '/r', undo: 'B', paths: ['b.ts']}], expires: 30}, 10)
        return [a.back.map((u) => u.undo), b.back.map((u) => u.undo), b.files, b.id]""")
    assert out == [["A"], ["B", "A"], 2, 2]
    src = (WEB / "features" / "code" / "ChangesPane.tsx").read_text(encoding="utf-8")
    assert "set(stackUndo(bar, " in src


def test_an_expired_undo_bar_is_never_joined_or_shown_again(tmp_path):
    # The 10 s timer lived in the view: reopened later, the old bar came back with 10 s more and Restore put back
    # an old photo together with the new one.
    out = _run_ts(tmp_path, WEB / "features" / "code" / "undoStack.ts", """
        const a = {id: 1, label: 'a.ts', files: 1, back: [{root: '/r', undo: 'A'}], expires: 10}
        const b = m.stackUndo(a, {id: 2, label: 'b.ts', files: 1, back: [{root: '/r', undo: 'B'}], expires: 60}, 50)
        return [b.back.map((u) => u.undo), b.files]""")
    assert out == [["B"], 1]
    src = (WEB / "features" / "code" / "ChangesPane.tsx").read_text(encoding="utf-8")
    view = src[src.index("function UndoBarView()"):]
    assert "bar.expires <= Date.now()" in view and "bar.expires - Date.now()" in view


def test_commit_and_push_waits_for_the_verification_even_before_it_is_loaded():
    # guarded was false while useVerify loaded (or failed): commit(push=true) went out without the check.
    # Push and PR now always go through the check (ensure() reads the verification itself).
    src = (WEB / "features" / "code" / "ChangesPane.tsx").read_text(encoding="utf-8")
    line = re.search(r"const guarded = (.*)\n", src)[1]
    assert line == "then !== 'commit'"


def test_the_repo_header_of_the_changes_pane_stays_on_one_line():
    # At 360 px the header wrapped: the "undo all" button fell alone onto a second line, at the left.
    src = (WEB / "features" / "code" / "ChangesPane.tsx").read_text(encoding="utf-8")
    block = src[src.index("function RepoBlock("):src.index("{repo.error && <p")]
    assert "flex-wrap" not in block
    right = block[block.index('<div className="ml-auto flex shrink-0 items-center gap-1">'):]
    assert "+{repo.add}" in right and "aria-label={t('code.undoAll')}" in right
    chip = src[src.index("function BranchChip("):src.index("function PrBadge(")]
    assert 'inline-flex min-w-0 ' in chip and '<span className="min-w-0 truncate">' in chip


def test_the_terminal_shortcut_of_the_small_session_menu_is_hidden_on_touch_screens():
    # "Ctrl J" showed next to "Open a terminal" on touch screens, where there is no keyboard shortcut.
    src = (WEB / "pages" / "sessions" / "SessionOptions.tsx").read_text(encoding="utf-8")
    row = src[src.index("function MiniRow("):]
    line = next(l for l in row.splitlines() if "{kbd &&" in l)
    assert "pointer-coarse:hidden" in line


def test_archive_and_delete_of_the_small_session_menu_are_tall_enough_for_a_finger():
    # Tablet (820x600, touch): the popover's Archive and Delete were 22 px tall, too small for a finger.
    src = (WEB / "pages" / "sessions" / "SessionOptions.tsx").read_text(encoding="utf-8")
    for action in ("onArchive", "onDelete"):
        m = re.search(r'<button type="button" onClick=\{run\(' + action + r'\)\} className="([^"]*)"', src)
        assert m, action
        assert "pointer-coarse:min-h-10" in m.group(1).split(), action


WAKE = WEB / "features" / "voice" / "call" / "wake.ts"


def test_a_refused_wake_listener_takes_the_microphone_when_the_owner_stops(tmp_path):
    """Split view: the column holding the wake word closes -> the other one listens, not nobody."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = WAKE.read_text(encoding="utf-8")
    assert "from './capture'" in src
    (tmp_path / "wake.ts").write_text(src.replace("from './capture'", "from './capture.ts'"), encoding="utf-8")
    (tmp_path / "capture.ts").write_text(
        "export const live: string[] = []\n"
        "export type Capture = { stop: () => void }\n"
        "export function toWav(c: unknown) { return c }\n"
        "let n = 0\n"
        "export async function startCapture(_f: unknown): Promise<Capture> {\n"
        "  const id = String(++n); live.push(id)\n"
        "  return { stop: () => { live.splice(live.indexOf(id), 1) } }\n"
        "}\n", encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        "import { WakeListener } from './wake.ts'\nimport { live } from './capture.ts'\n"
        "const none = () => {}\n"
        "const a = new WakeListener(undefined, none, none), b = new WakeListener(undefined, none, none)\n"
        "const c = new WakeListener(undefined, none, none)\n"
        "const out = [await a.start(), await b.start(), await c.start(), live.length]\n"
        "c.stop()\n"   # gone while waiting: never takes the microphone
        "a.stop(); await new Promise((r) => setTimeout(r, 10))\n"
        "out.push(live.length, await a.start())\n"
        "b.stop(); await new Promise((r) => setTimeout(r, 10))\n"
        "out.push(live.length)\n"
        "console.log(JSON.stringify(out))\n", encoding="utf-8")
    # transform, not strip: WakeListener's constructor has parameter properties
    r = subprocess.run([node, "--experimental-transform-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("transform-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot transform types")
    assert r.returncode == 0, r.stderr
    # a holds it, b and c refused; a stops -> b holds it (c left); a closed cannot start again; b stops -> none
    assert json.loads(r.stdout) == [True, False, False, 1, 1, False, 0]


def test_a_late_microphone_refusal_of_a_stopped_wake_listener_does_not_start_a_second_one(tmp_path):
    """A asks for the microphone, B and C wait; A's column closes (B takes it), then A's permission is refused:
    C took the microphone too, two captures ran at once."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = WAKE.read_text(encoding="utf-8")
    assert "from './capture'" in src
    (tmp_path / "wake.ts").write_text(src.replace("from './capture'", "from './capture.ts'"), encoding="utf-8")
    (tmp_path / "capture.ts").write_text(
        "export const live: string[] = []\n"
        "export const pending: { res: () => void; rej: (e: Error) => void }[] = []\n"
        "export type Capture = { stop: () => void }\n"
        "export function toWav(c: unknown) { return c }\n"
        "let n = 0\n"
        "export function startCapture(_f: unknown): Promise<Capture> {\n"
        "  const id = String(++n)\n"
        "  return new Promise((res, rej) => pending.push({ rej, res: () => { live.push(id); "
        "res({ stop: () => { live.splice(live.indexOf(id), 1) } }) } }))\n"
        "}\n", encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        "import { WakeListener } from './wake.ts'\nimport { live, pending } from './capture.ts'\n"
        "const none = () => {}, tick = () => new Promise((r) => setTimeout(r, 10))\n"
        "const a = new WakeListener(undefined, none, none), b = new WakeListener(undefined, none, none)\n"
        "const c = new WakeListener(undefined, none, none)\n"
        "const pa = a.start().catch((e) => e.message)\n"
        "const out = [await b.start(), await c.start()]\n"
        "a.stop(); await tick()\n"           # b takes the microphone (its start is pending)
        "pending[0].rej(new Error('NotAllowedError')); out.push(await pa); await tick()\n"
        "for (const p of pending.slice(1)) p.res()\n"
        "await tick()\n"
        "out.push(pending.length, live.length)\n"
        "console.log(JSON.stringify(out))\n", encoding="utf-8")
    r = subprocess.run([node, "--experimental-transform-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("transform-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot transform types")
    assert r.returncode == 0, r.stderr
    # only b asked for the microphone after a: one capture alive
    assert json.loads(r.stdout) == [False, False, "NotAllowedError", 2, 1]


def test_no_wake_word_listens_in_another_column_during_a_call(tmp_path):
    """Split view: a call in column 1 stopped only its own listener; column 2's took the microphone, heard the
    conversation and could start a second call."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = WAKE.read_text(encoding="utf-8")
    (tmp_path / "wake.ts").write_text(src.replace("from './capture'", "from './capture.ts'"), encoding="utf-8")
    (tmp_path / "capture.ts").write_text(
        "export const live: string[] = []\n"
        "export type Capture = { stop: () => void }\n"
        "export function toWav(c: unknown) { return c }\n"
        "let n = 0\n"
        "export async function startCapture(_f: unknown): Promise<Capture> {\n"
        "  const id = String(++n); live.push(id)\n"
        "  return { stop: () => { live.splice(live.indexOf(id), 1) } }\n"
        "}\n", encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        "import * as w from './wake.ts'\nimport { live } from './capture.ts'\n"
        "const none = () => {}, tick = () => new Promise((r) => setTimeout(r, 10))\n"
        "const a = new w.WakeListener(undefined, none, none), b = new w.WakeListener(undefined, none, none)\n"
        "const out = [await a.start(), await b.start()]\n"
        "w.holdWake?.(); a.stop(); await tick()\n"     # call in a's column: its listener stops
        "out.push(live.length)\n"
        "w.releaseWake?.(); await tick()\n"            # call ended: b listens
        "out.push(live.length)\n"
        "w.holdWake?.(); await tick(); out.push(live.length)\n"  # call in a's column again, b holds the microphone
        "w.releaseWake?.(); await tick(); out.push(live.length)\n"
        "console.log(JSON.stringify(out))\n", encoding="utf-8")
    r = subprocess.run([node, "--experimental-transform-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("transform-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot transform types")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [True, False, 0, 1, 0, 1]
    call = (WEB / "features" / "voice" / "VoiceCall.tsx").read_text(encoding="utf-8")
    assert "holdWake()" in call and "releaseWake()" in call


def test_a_failed_audio_setup_after_the_microphone_permission_turns_the_microphone_off(tmp_path):
    """One AudioContext too many after getUserMedia was granted: the tracks stayed live (browser mic light on)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = (WEB / "features" / "voice" / "call" / "capture.ts").read_text(encoding="utf-8")
    assert "from '../mic'" in src
    (tmp_path / "capture.ts").write_text(src.replace("from '../mic'", "from './mic.ts'"), encoding="utf-8")
    (tmp_path / "mic.ts").write_text(
        "export const tracks: { live: boolean; stop: () => void }[] = []\n"
        "export async function openMic() {\n"
        "  const t = { live: true, stop() { t.live = false } }; tracks.push(t)\n"
        "  return { getTracks: () => [t] }\n"
        "}\n", encoding="utf-8")
    (tmp_path / "main.mjs").write_text(
        "import { startCapture } from './capture.ts'\nimport { tracks } from './mic.ts'\n"
        "let closed = 0\n"
        "globalThis.window = { AudioContext: class { state = 'running'; sampleRate = 48000\n"
        "  createMediaStreamSource() { return {} }\n"
        "  createScriptProcessor() { throw new Error('NotSupportedError') }\n"
        "  close() { closed++; return Promise.resolve() } } }\n"
        "const err = await startCapture(() => {}).then(() => 'started', (e) => e.message)\n"
        "console.log(JSON.stringify([err, tracks.filter((t) => t.live).length, closed]))\n", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ["NotSupportedError", 0, 1]


def test_the_characters_read_of_local_models_usage_are_compact_like_the_other_numbers():
    # "15230 characters read" next to "1.4M" and "234.6K"; a count of 1 stays a number for the "#one" form
    src = (WEB / "features" / "localModels" / "Usage.tsx").read_text(encoding="utf-8")
    call = re.search(r"t\('local\.usage\.chars', \{([^}]*)\}\)", src)
    assert call, "the characters read"
    assert "compact(c.chars, lang)" in call.group(1) and "c.chars === 1 ? 1" in call.group(1)


def test_an_upload_that_fails_with_no_box_open_is_kept_for_its_draft(tmp_path):
    """Its composer gone, a failed upload vanished: the message armed to leave once its files were up went without it."""
    src = (WEB / "pages" / "sessions" / "uploads.ts").read_text(encoding="utf-8")
    swap = {"import { uploadAttachment } from '@/lib/queries'": "const uploadAttachment = (...a) => globalThis.up(...a)",
            "import { busyEnd, busyStart } from '@/lib/busy'": "const busyEnd = () => {}, busyStart = () => {}",
            "import { loadAtts, saveAtts } from './store'": "const loadAtts = () => [], saveAtts = () => {}"}
    if "import { errorMessage } from '@/lib/api'" in src:
        swap["import { errorMessage } from '@/lib/api'"] = "const errorMessage = (e) => e.message"
    out = _run_ts_stubbed(tmp_path, WEB / "pages" / "sessions" / "uploads.ts", """
      globalThis.up = () => Promise.reject(new Error('disk full'))
      m.startUpload('draft-1', 'topic', { name: 'a.png', size: 3 }, 'L1')
      await new Promise((r) => setTimeout(r, 10))
      const kept = m.uploadsOf('draft-1').map((u) => [u.lid, u.error])
      m.cancelUpload('L1')                              // removed from the box: gone
      return [kept, m.uploadsOf('draft-1').length]""", swap=swap)
    assert out == [[["L1", "disk full"]], 0]


def test_a_task_link_waiting_for_its_new_session_survives_a_reload(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "lib" / "taskStart.ts", """
      m.giveTask('new:a', 't1', 'Fix the bug')
      const again = await load('?reloaded')            // the page was reloaded before the first message
      return [again.hasTask('new:a'), again.takeTask('new:a', 'Fix the bug today'), again.hasTask('new:a')]""",
                          prelude="const box = new Map()\nglobalThis.sessionStorage = { getItem: (k) => box.get(k) ?? null, "
                                  "setItem: (k, v) => box.set(k, String(v)), removeItem: (k) => box.delete(k) }\n")
    assert out == [True, "t1", False]


def test_a_task_link_left_aside_does_not_take_a_later_session(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "lib" / "taskStart.ts", """
      const now = Date.now()
      m.giveTask('new:a', 't1', 'Docs')
      const middle = m.takeTask('new:a', 'Update the Docs page')     // the title in the middle: something else
      m.giveTask('new:a', 't1', 'Docs')
      Date.now = () => now + 60 * 60_000                             // the draft was left aside an hour ago
      const late = [m.hasTask('new:a'), m.takeTask('new:a', 'Docs')]
      Date.now = () => now
      m.giveTask('new:a', 't1', 'Docs')
      return [middle, late, m.takeTask('new:a', 'Docs\\n\\nnotes')]""",
                          prelude="const box = new Map()\nglobalThis.sessionStorage = { getItem: (k) => box.get(k) ?? null, "
                                  "setItem: (k, v) => box.set(k, String(v)), removeItem: (k) => box.delete(k) }\n")
    assert out == [None, [False, None], "t1"]


CODE = WEB / "features" / "code"


def _src(*parts: str) -> str:
    return WEB.joinpath(*parts).read_text(encoding="utf-8")


def _fn(src: str, start: str, end: str) -> str:
    return src[src.index(start):src.index(end, src.index(start))]


def test_a_file_deleted_elsewhere_while_edited_keeps_its_editor():
    # The Files page swapped the editor for "not found": the unsaved text was lost.
    page = _src("pages", "files", "index.tsx")
    assert "kindQ.data === 'missing' && !keepGone ?" in page and "useUnsaved((s) => !!s.paths[path])" in page
    view = _src("pages", "files", "FileView.tsx")
    assert "useUnsaved.getState().set(path, dirty)" in view and "{gone && (" in view


def test_a_session_of_another_project_asks_before_the_files_window_loses_an_unsaved_file(tmp_path):
    # A notification / the palette opened a session of "shop" from the space "acme": the new space sent the Files
    # window (draft.md, not saved) to shop's folder without the question of the top bar, the edit was lost.
    files = "/files?path=" + "%2Froot%2Fws%2Fprojects%2Facme%2Ftopics%2Fblog%2Fdraft.md"
    ws = '{root: "/root/ws", projects: [{name: "acme", path: "projects/acme"}, {name: "shop", path: "projects/shop"}]}'
    got = _run_ts(tmp_path, WEB / "features" / "desktop" / "paths.ts",
                  f"const ws = {ws}; return [m.spaceMovesFiles({files!r}, 'acme', 'shop', ws), "
                  f"m.spaceMovesFiles({files!r}, 'acme', 'acme', ws), m.spaceMovesFiles(undefined, 'acme', 'shop', ws), "
                  f"m.spaceMovesFiles('/files?path=%2Froot%2Fws%2Fnotes', 'acme', 'shop', ws)]")
    assert got == [True, False, False, False]
    guard = _src("features", "desktop", "unsaved.ts")
    assert "dirty && spaceMovesFiles(" in guard and "filesMayLeave(t).then(" in guard
    desk = _src("features", "desktop", "Desktop.tsx")
    assert "setFocusProject(" not in desk                     # every space change goes through the question
    assert desk.count("spaceForAddress(") == 3 and "chooseFocusProject(there, tree, t)" in desk

def test_a_commit_from_a_past_view_says_what_it_takes():
    # "This turn" listed a.ts while Commit took every uncommitted file (git add -A): b.ts went out unseen.
    body = _fn(_src("features", "code", "ChangesPane.tsx"), "function GitActions(", "\nfunction ")
    assert "st.dirty > 0 && scope !== 'uncommitted'" in body and "t('code.commitTakes', { count: st.dirty })" in body


def test_commit_push_and_pr_is_off_on_the_base_branch():
    # The combined action pushed main, then the pull request failed (same branch).
    src = _src("features", "code", "ChangesPane.tsx")
    assert "onSelect={() => void commit('pr')} disabled={!st.github || !st.branch || BASES.includes(st.branch)}" in src


def test_a_verification_that_is_no_longer_fresh_holds_the_push():
    # A commit made while the check ran: the check passed on the old commit and the push went out unchecked.
    body = _fn(_src("features", "code", "Verify.tsx"), "const ensure = ", "}, [root, put])")
    assert "return v.run?.state === 'passed' && v.run.fresh" in body


def test_a_separate_copy_is_never_dropped_while_the_repositories_are_read():
    # Sent before the repositories were read, the session started without the separate copy asked for.
    assert "const pending = on && want && !!path && q.isLoading" in _src("features", "code", "NewCopy.tsx")
    start = _fn(_src("pages", "sessions", "Column.tsx"), "const start = async", "const onSend = ")
    assert start.index("if (copy.pending) {") < start.index("create.mutateAsync(")


def test_a_partial_revert_names_what_did_not_go_back():
    src = _src("features", "code", "useRevert.ts")
    assert "out.missing ?? []" in src and "out.failed ?? []" in src and "t('code.revertPartial'" in src


def test_more_than_20_undos_are_sent_in_batches(tmp_path):
    # The server put back the first 20 repositories only: Restore skipped the others.
    out = _run_ts(tmp_path, CODE / "undoStack.ts", "return m.undoBatches(Array.from({length: 45}, (_, i) => i)).map((b) => b.length)")
    assert out == [20, 20, 5]
    assert "for (const part of undoBatches(repos))" in _src("features", "code", "api.ts")


def test_a_line_comment_being_written_does_not_follow_the_next_file():
    assert "<PrFileBody key={file.path} " in _src("features", "code", "PrPane.tsx")


def test_review_drafts_written_on_an_older_commit_ask_first():
    src = _src("features", "code", "PrPane.tsx")
    assert "body: text.trim(), sha: pr.head_sha })" in src
    review = _fn(src, "const review = async", "const failed = ")
    assert review.index("d.sha && d.sha !== pr.head_sha") < review.index("prApi.review(")


def test_a_sent_review_keeps_the_comments_added_meanwhile():
    review = _fn(_src("features", "code", "PrPane.tsx"), "const review = async", "const failed = ")
    assert "useDrafts.getState().sent(key, sent)" in review and ".clear(key)" not in review and "setText(keep)" in review


def test_a_refused_push_still_shows_the_commit_that_was_made():
    run = _fn(_src("features", "code", "ChangesPane.tsx"), "const run = async (what: Act", "const deliver = ")
    catch = run[run.index("} catch (e) {"):]
    assert "refresh()" in catch[:catch.index("return false")]


def test_closed_pull_requests_stay_reachable_on_a_narrow_screen():
    body = _fn(_src("features", "git", "GitPage.tsx"), "function PullList(", "\nfunction ")
    assert "return null" not in body.split("return (")[0] and "{quiet ? null : pulls.isLoading" in body


def test_refresh_on_the_git_page_reloads_the_pull_requests():
    body = _fn(_src("features", "git", "GitPage.tsx"), "const doRefresh = async", "} finally {")
    assert "queryKey: ['git', 'pulls']" in body


VNC_LOOP = WEB / "features" / "browser" / "vncReconnect.ts"
# a fake noVNC client and the clock of vncLoop: `live` = the clients whose stream is still open, `waits` = the
# delays of the new tries it planned, `prepared` = view tokens asked
_VNC_FAKES = """
const live = new Set(); let made = 0, prepared = 0, asked = 0; const waits = [], phases = []; let st = { state: 'running' }
class Fake extends EventTarget { constructor() { super(); this.id = ++made; live.add(this) }
  open() { this.dispatchEvent(new Event('connect')) }
  drop(code = 1006) { this.code = code; if (live.delete(this)) this.dispatchEvent(new Event('disconnect')) }
  disconnect() { this.drop(1000) } }
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms))
const loop = m.vncLoop({
  prepare: async () => { prepared++; await tick(20); return () => { const c = new Fake(); return { client: c, code: () => c.code || 0 } } },
  state: async () => { asked++; return st },
  phase: (p) => phases.push(p),
  wait: (fn, ms) => { waits.push(ms); return setTimeout(fn, 0) },
  cancel: (t) => clearTimeout(t),
})
"""


def test_a_vnc_window_does_not_restart_a_stopped_browser_nor_retry_a_refused_screen(tmp_path):
    out = _run_ts(tmp_path, VNC_LOOP, _VNC_FAKES + """
        loop.connect(); await tick(40); loop.current().open()
        // the person clicks Stop: the profile stops, its stream drops
        st = { state: 'stopped' }; loop.current().drop(); await tick(60)
        const stop = [prepared, waits.length, live.size, phases.at(-1)]
        // the server refuses the screen (not installed): no new try, the state is not even asked
        loop.connect(); await tick(40); const a = asked; loop.current().drop(4409); await tick(60)
        const refused = [prepared, waits.length, asked - a, phases.at(-1)]
        // a running profile whose stream drops: new tries, a longer wait each time, 2 s again once connected
        st = { state: 'running' }; loop.connect(); await tick(40)
        for (let i = 0; i < 3; i++) { loop.current().drop(); await tick(60) }
        loop.current().open(); loop.current().drop(); await tick(60)
        loop.close()
        return { stop, refused, waits, phase: phases.at(-1) }""")
    assert out["stop"] == [1, 0, 0, "stopped"]
    assert out["refused"] == [2, 0, 0, "closed"]
    assert out["waits"] == [2000, 4000, 8000, 2000]


def test_a_vnc_window_keeps_one_client_and_closes_it_with_the_window(tmp_path):
    out = _run_ts(tmp_path, VNC_LOOP, _VNC_FAKES + """
        loop.connect(); loop.connect(); await tick(40)       // a double click on "Show this browser again"
        const double = [prepared, made, live.size]
        loop.connect(); await tick(40)                       // once more: the previous client is closed first
        const again = [made, live.size, waits.length]
        loop.connect(); loop.close(); await tick(40)         // the window closes while a connection is prepared
        return { double, again, after: [made, live.size, waits.length] }""")
    assert out["double"] == [1, 1, 1]
    assert out["again"] == [2, 1, 0]
    assert out["after"] == [2, 0, 0]


def test_a_vnc_window_tries_again_when_its_token_could_not_be_had_but_not_when_signed_out(tmp_path):
    out = _run_ts(tmp_path, VNC_LOOP, """
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms))
const run = async (err, n) => {
  let prepared = 0; const waits = [], phases = []
  const loop = m.vncLoop({
    prepare: async () => { prepared++; throw err },
    state: async () => ({ state: 'running' }),
    phase: (p) => phases.push(p),
    final: (e) => e.status === 401,
    wait: (fn, ms) => { waits.push(ms); return prepared < n ? setTimeout(fn, 0) : null },
    cancel: (t) => clearTimeout(t),
  })
  loop.connect(); await tick(40); loop.close()
  return { prepared, waits, phase: phases.at(-1) }
}
return { offline: await run({ status: 0 }, 3), signedOut: await run({ status: 401 }, 3) }""")
    # offline a moment: new tries, a longer wait each time (the window shows it failed meanwhile)
    assert out["offline"] == {"prepared": 3, "waits": [2000, 4000, 8000], "phase": "failed"}
    # signed out: the sign-in page takes over, no new try
    assert out["signedOut"] == {"prepared": 1, "waits": [], "phase": "failed"}


def test_a_whole_agent_or_group_thread_is_captured_without_waiting_for_a_status(tmp_path):
    out = _run_ts(tmp_path, WEB / "components/shell/threadHistory.ts", """
      const run = async (attrs, earlier = 0) => {
        let t = 0, frames = 0
        const btn = { disabled: false, click() { earlier-- } }
        const el = { querySelector: () => (earlier > 0 ? btn : null), getAttribute: (k) => attrs[k] ?? null }
        const whole = await m.loadWholeThread(el, async () => { t += 16; frames++ }, () => t)
        return [whole, frames]
      }
      return [await run({}), await run({}, 2), await run({ 'data-status': 'ready' }, 1),
              await run({ 'data-status': 'loading' }), await run({ 'data-status': 'error' })]""")
    assert out[:3] == [[True, 3], [True, 5], [True, 4]]  # agent / group threads have no data-status
    assert out[3] == [False, 7500]                        # a session history still loading after 2 minutes
    assert out[4] == [False, 0]


def test_the_last_shift_click_wins_while_the_selection_texts_load(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "pages/sessions/selection.ts", """
      const tree = { querySelectorAll: () => ['a', 'b', 'c', 'd', 'e'].map((r) => ({ dataset: { sessionRow: r } })) }
      const row = { closest: () => tree }
      const S = m.useSessionSelection
      m.setAnchor('a')
      const p1 = m.pickRange('b', row), p2 = m.pickRange('e', row)   // two clicks before the texts are loaded
      globalThis.release(); await Promise.all([p1, p2])
      const range = S.getState().ids
      const p3 = m.pickAll(['x']), p4 = m.pickAll(['y'])
      globalThis.release(); await Promise.all([p3, p4])
      return [range, S.getState().ids]""",
                          prelude="let gate\nglobalThis.loaded = new Promise((r) => (gate = r))\n"
                                  "globalThis.release = () => gate()\n",
                          swap={"import { create } from 'zustand'\n": """const create = (init: any) => {
  let state = init(); const store: any = () => state
  store.getState = () => state
  store.setState = (p: any) => { state = { ...state, ...p } }
  return store
}
""", "import { loadGroups } from '@/i18n'\n": "const loadGroups = (_: string[]) => (globalThis as any).loaded.then(() => undefined)\n"})
    assert out == [["a", "b", "c", "d", "e"], ["a", "b", "c", "d", "e", "y"]]


def test_a_plain_click_on_the_starting_row_while_the_texts_load_drops_the_range(tmp_path):
    out = _run_ts_stubbed(tmp_path, WEB / "pages/sessions/selection.ts", """
      const tree = { querySelectorAll: () => ['a', 'b', 'c'].map((r) => ({ dataset: { sessionRow: r } })) }
      const row = { closest: () => tree }
      const S = m.useSessionSelection
      m.setAnchor('a')
      const p1 = m.pickRange('c', row)
      m.setAnchor('a')                                   // a plain click on the starting row before the texts are loaded
      globalThis.release(); await p1
      return [S.getState().ids, S.getState().anchor]""",
                          prelude="let gate\nglobalThis.loaded = new Promise((r) => (gate = r))\n"
                                  "globalThis.release = () => gate()\n",
                          swap={"import { create } from 'zustand'\n": """const create = (init: any) => {
  let state = init(); const store: any = () => state
  store.getState = () => state
  store.setState = (p: any) => { state = { ...state, ...p } }
  return store
}
""", "import { loadGroups } from '@/i18n'\n": "const loadGroups = (_: string[]) => (globalThis as any).loaded.then(() => undefined)\n"})
    assert out == [[], "a"]


def test_a_topic_server_hides_the_project_one_of_the_same_name_as_claude_code_does(tmp_path):
    out = _run_ts(tmp_path, WEB / "features/mcp/visible.ts", """
      const srv = (name, scope, rel, state) => ({ name, scope, state, type: 'http', where: { rel } })
      const all = [srv('notion', 'project', 'projects/acme', 'needs_auth'), srv('notion', 'local', 'projects/acme/topics/blog', 'connected'),
                   srv('notion', 'user', null, 'needs_auth'), srv('docs', 'project', '.', 'connected'),
                   srv('docs', 'project', 'projects/acme/', 'needs_auth'), srv('mail', 'user', null, 'connected')]
      const pick = (f) => m.serversFor(all, f).map((s) => `${s.name}:${s.scope}:${s.where.rel}`)
      return [pick('projects/acme/topics/blog'), pick('projects/acme/topics/other'), pick('projects/zen')]""")
    assert out == [["notion:local:projects/acme/topics/blog", "docs:project:projects/acme/", "mail:user:null"],
                   ["notion:project:projects/acme", "docs:project:projects/acme/", "mail:user:null"],
                   ["notion:user:null", "docs:project:.", "mail:user:null"]]


def test_an_unapproved_project_server_hides_nothing_as_claude_code_does(tmp_path):
    out = _run_ts(tmp_path, WEB / "features/mcp/visible.ts", """
      const all = [{ name: 'notion', scope: 'user', state: 'needs_auth', type: 'http', where: { rel: null } },
                   { name: 'notion', scope: 'project', state: 'needs_auth', type: 'http', where: { rel: 'projects/acme' },
                     approved: false }]
      return m.serversFor(all, 'projects/acme/topics/blog').map((s) => `${s.name}:${s.scope}`)""")
    assert out == ["notion:user"]


PRELOAD_COPY = WEB / "features" / "files" / "preloadCopy.ts"


def test_a_video_replaced_at_the_same_path_gets_its_own_lighter_copy(tmp_path):
    # MediaPlayer keeps its instance (key={path}) when the file changes; the light copy follows mtime+size
    src = PRELOAD_COPY.read_text(encoding="utf-8")
    for imp, shim in [("import * as React from 'react'", "const React = (globalThis as any).R"),
                      ("import { useQueryClient } from '@tanstack/react-query'",
                       "const useQueryClient = () => ({ setQueryData() {} })"),
                      ("import { api } from '@/lib/api'", "const api = (globalThis as any).API"),
                      ("import { videoInfoKey, type VideoInfo } from './videoQuality'",
                       "type VideoInfo = any\nconst videoInfoKey = (p: string, v: unknown) => [p, v]")]:
        assert imp in src
        src = src.replace(imp, shim)
    (tmp_path / "hook.ts").write_text(src, encoding="utf-8")
    out = _run_main(tmp_path, """
let refs = [], effects = [], ri = 0, ei = 0
globalThis.R = {
  useRef: (v) => (refs[ri] ??= { current: v }, refs[ri++]),
  useEffect: (fn, deps) => {
    const e = effects[ei] ?? (effects[ei] = {}); ei++
    if (e.deps && deps.every((d, i) => Object.is(d, e.deps[i]))) return
    e.cleanup?.(); e.deps = deps; e.cleanup = fn() || undefined
  },
}
const timers = []
globalThis.setTimeout = (f) => (timers.push(f), timers.length)
globalThis.clearTimeout = (id) => { timers[id - 1] = null }
const flush = () => timers.splice(0).forEach((f) => f && f())
const posts = []
globalThis.API = { post: (u, b) => (posts.push(b), new Promise(() => {})) }
const { usePreloadCopy } = await import('./hook.ts')
const render = (...a) => { ri = 0; ei = 0; usePreloadCopy(...a) }
const info = () => ({ auto: 480, qualities: [{ q: 480, state: 'none' }] })
render('/v.mp4', info(), true, 100); flush()
render('/v.mp4', info(), true, 100); flush()
render('/v.mp4', info(), true, 200); flush()
const out = posts.length
""")
    assert out == 2


MEDIA_MEMORY = WEB / "features" / "files" / "mediaMemory.ts"


def test_a_stored_position_dated_in_the_future_does_not_win_over_a_new_one(tmp_path):
    src = MEDIA_MEMORY.read_text(encoding="utf-8")
    imp = "import { store } from '@/lib/utils'"
    assert imp in src
    (tmp_path / "mod.ts").write_text(src.replace(imp, "const store = (globalThis as any).S"), encoding="utf-8")
    out = _run_main(tmp_path, """
const ls = new Map([['mx-media-pos', JSON.stringify({ 'v|': { t: 40, at: 9e15 } })]])
globalThis.S = { get: (k) => ls.get(k) ?? null, set: (k, v) => ls.set(k, v), remove: (k) => ls.delete(k) }
const m = await import('./mod.ts')
m.setMediaPos('v|', 80)
await new Promise((r) => setTimeout(r, 1100))
const out = [m.resumePos('v|', 100), JSON.parse(ls.get('mx-media-pos'))['v|'].t]
""")
    assert out == [80, 80]


def test_local_answer_links_open_the_viewer_and_preview_only_allowed_files(tmp_path):
    util = (WEB / "pages" / "sessions" / "util.ts").read_text(encoding="utf-8")
    mod = tmp_path / "links.ts"
    kinds = util[util.index("const IMG = "):util.index("export const baseName")]
    links = util[util.index("const PATH_CHARS"):util.index("/* ---------------------------------------------------------------- Quotes")]
    mod.write_text("const FILE_HREF = '#mx-file='\n" + kinds + links, encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """
      const p = '/work/topic/my film.mp4', enc = encodeURIComponent(p)
      const link = '[Video](sandbox:/work/topic/my%20film.mp4)'
      const raw = '[Save](/api/files/raw?path=' + enc + '&download=1)'
      const other = ['[Site](https://example.org/a)', '[Page](/sessions/123)', '[Bad](sandbox:/work/%ZZ.mp4)',
        '[Outside](sandbox:/mnt/data/movie.mp4)', '[Wrong](sandbox:/work/topic/%2e%2e/movie.mp4)']
      const md = s => m.linkifyMarkdown(s, '/work')
      const media = (s, root) => m.mediaPaths(s, root)
      return [md(link), md(raw), md('[Video](/work/topic/film.mp4)'), other.every(s => md(s) === s),
        md('```' + link + '```') === '```' + link + '```',
        media('/work/one.mp4 ' + link + ' ' + raw + ' /work/two.png', '/work'),
        media(link, ['/work/other']), media(link, ['/work/topic']), media(other.join(' '), '/work'),
        m.linkifyMarkdown(link, ['/work/other']) === link, media(link, null)]
    """)
    assert out == ["[Video](#mx-file=%2Fwork%2Ftopic%2Fmy%20film.mp4)", "[Save](#mx-file=%2Fwork%2Ftopic%2Fmy%20film.mp4)",
                   "[Video](#mx-file=%2Fwork%2Ftopic%2Ffilm.mp4)", True, True,
                   ["/work/one.mp4", "/work/topic/my film.mp4", "/work/two.png"], [], ["/work/topic/my film.mp4"], [], True, []]


def test_a_picture_file_link_and_spaced_name_open_whatever_model_wrote_them(tmp_path):
    """GPT writes `![caption](sandbox:/...)` for a picture of the disk: shown as a broken image until its caption became
    a link (the preview is the thumbnail under the message). `file://` and `<a name with spaces>` open too."""
    util = (WEB / "pages" / "sessions" / "util.ts").read_text(encoding="utf-8")
    mod = tmp_path / "links.ts"
    kinds = util[util.index("const IMG = "):util.index("export const baseName")]
    links = util[util.index("const PATH_CHARS"):util.index("/* ---------------------------------------------------------------- Quotes")]
    mod.write_text("const FILE_HREF = '#mx-file='\n" + kinds + links, encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """
      const md = s => m.linkifyMarkdown(s, '/work'), media = s => m.mediaPaths(s, '/work')
      const same = ['![Raw](/api/files/raw?path=%2Fwork%2Fa.png)', '![Web](https://example.org/a.png)',
        '![Out](sandbox:/mnt/data/a.png)', '[Out](file:///etc/a.png)', '[Up](</work/../etc/a b.png>)']
      return [md('Look: ![Before](sandbox:/work/a.png) and ![](/work/b_c.png)'), media('![Before](sandbox:/work/a.png) ![](/work/b.png)'),
        md('**[Get it](sandbox:/work/a.zip)** 3 MB'), md('[Doc](file:///work/a%20b.pdf)'), md('[Shot](</work/my shot (1).png>)'),
        media('[Shot](</work/my shot (1).png>)'), same.every(s => md(s) === s), media(same.join(' '))]
    """)
    assert out == ["Look: [Before](#mx-file=%2Fwork%2Fa.png) and [b\\_c.png](#mx-file=%2Fwork%2Fb_c.png)", ["/work/a.png", "/work/b.png"],
                   "**[Get it](#mx-file=%2Fwork%2Fa.zip)** 3 MB", "[Doc](#mx-file=%2Fwork%2Fa%20b.pdf)",
                   "[Shot](#mx-file=%2Fwork%2Fmy%20shot%20%281%29.png)", ["/work/my shot (1).png"], True, []]

def test_a_failed_upload_seen_by_an_open_composer_is_still_there_when_it_comes_back(tmp_path):
    """A file that failed (507) while its box was open vanished when the box was unmounted and shown again (another
    session and back): the message then left without it, with no trace of the failure."""
    swap = {
        "import { uploadAttachment } from '@/lib/queries'":
            "const uploadAttachment = (...a: any[]) => (globalThis as any).up(...a)",
        "import { busyEnd, busyStart } from '@/lib/busy'": "const busyEnd = () => {}, busyStart = () => {}",
        "import { errorMessage } from '@/lib/api'": "const errorMessage = (e: any) => String(e?.message ?? e)",
        "import { loadAtts, saveAtts } from './store'":
            "const loadAtts = (k: string) => (globalThis as any).drafts[k] || [], "
            "saveAtts = (k: string, v: any) => { (globalThis as any).drafts[k] = v }",
        "import type { VoiceMeta } from '@/features/voice/meta'": "type VoiceMeta = unknown",
    }
    out = _run_ts_stubbed(tmp_path, WEB / "pages" / "sessions" / "uploads.ts", """
      globalThis.up = () => Promise.reject(new Error('HTTP 507'))
      const tick = () => new Promise((s) => setTimeout(s, 0))
      const off = m.onUploads((e) => e.up.key === 'A')          // the open box of draft A takes the event
      m.startUpload('A', 't', { name: 'big.zip', size: 5 }, 'l1')
      m.startUpload('B', 't', { name: 'b.zip', size: 5 }, 'l2')   // no box open for B
      await tick(); await tick()
      off()
      const shown = (k) => m.uploadsOf(k).map((u) => [u.name, u.error])
      const before = [shown('A'), shown('B')]
      m.cancelUpload('l1')                                        // removed from the box: gone
      return [...before, shown('A')]""", prelude="globalThis.drafts = {}\n", swap=swap)
    assert out == [[["big.zip", "HTTP 507"]], [["b.zip", "HTTP 507"]], []]


def test_idle_model_label_tracks_selection_without_losing_the_last_answer(tmp_path):
    labels = _run_ts(tmp_path, WEB / "pages/sessions/modelDisplay.ts", """
        const old = 'claude-opus-5-5', next = 'claude-opus-5-6'
        return [m.displayedModel(next, old, false), m.displayedModel(next, old, true),
                m.displayedModel('opus', old, false), m.displayedModel('', old, false),
                m.displayedModel(next, null, false)]
    """)
    assert labels == ["claude-opus-5-6", "claude-opus-5-5", "claude-opus-5-5", "claude-opus-5-5", "claude-opus-5-6"]


def test_a_switch_of_engine_leaves_the_model_of_the_previous_one(tmp_path):
    """Back on Codex after Claude Code, the picker kept `opus` checked under Codex until the server answered."""
    out = _run_ts(tmp_path, WEB / "lib/engineModels.ts", """
        const claude = { id: 'claude-code', models: 'default', via: ['openrouter'] }
        const codex = { id: 'codex', models: 'default', via: ['openrouter'] }
        const open = { id: 'opencode', models: 'provider', via: [] }
        return [m.modelAfterSwitch('opus', 'claude-code', codex), m.modelAfterSwitch('gpt-6.3-astra', 'codex', claude),
                m.modelAfterSwitch('sonnet', 'opencode', claude), m.modelAfterSwitch('opus', 'claude-code', claude),
                m.modelAfterSwitch('openrouter/z-ai/glm', 'claude-code', codex), m.modelAfterSwitch('opus', 'claude-code', open),
                m.runsModel(codex, 'opus[1m]'), m.runsModel(codex, 'claude-opus-5-6'), m.runsModel(codex, 'gpt-6.3-astra'),
                m.runsModel(codex, 'mistral/x'), m.runsModel(null, 'opus')]
    """)
    assert out == ["", "", "sonnet", "opus", "openrouter/z-ai/glm", "", False, False, True, False, True]


# The graph's layout as it was before the vertical runs were built by `layout` itself (one "pass" edge per open lane
# and row, joined afterwards by `passRuns`): the new one must give the same drawing.
OLD_LAYOUT = r"""
type OEdge = { from: number; to: number; lane: number; kind: 'in' | 'out' | 'pass' }
type ORow = { commit: GitCommit; col: number; color: number; edges: OEdge[]; merge: boolean; span: number }

/** Lane assignment: `lanes[i]` = the sha lane i is waiting for (the next commit of that line). */
function oldLayout(commits: GitCommit[]): { rows: ORow[]; width: number } {
  const lanes: (string | null)[] = []
  const laneColor: number[] = []   // colour index of each lane, given when the lane opens
  let nextColor = 0
  let width = 1
  const known = new Set(commits.map((c) => c.sha))
  const rows: ORow[] = commits.map((c) => {
    let col = lanes.indexOf(c.sha)
    const continued = col !== -1 // a child above leads into this lane
    if (col === -1) {
      col = lanes.indexOf(null)
      if (col === -1) col = lanes.length
      lanes[col] = c.sha
      laneColor[col] = nextColor++
    }
    const edges: OEdge[] = []
    // lines passing by, and lines ending here (several children of this commit = a fork seen from below)
    lanes.forEach((sha, i) => {
      if (sha === null || i === col) return
      if (sha === c.sha) {
        edges.push({ from: i, to: col, lane: laneColor[i], kind: 'in' })
        lanes[i] = null
      }
    })
    const above = lanes.map((s) => s)
    if (continued) edges.push({ from: col, to: col, lane: laneColor[col], kind: 'in' })
    const parents = c.parents.filter((p) => known.has(p))
    const cColor = laneColor[col]
    lanes[col] = parents[0] ?? null
    if (parents[0]) edges.push({ from: col, to: col, lane: cColor, kind: 'out' })
    for (const p of parents.slice(1)) {
      let j = lanes.indexOf(p)
      if (j === -1) {
        j = lanes.indexOf(null)
        if (j === -1) j = lanes.length
        lanes[j] = p
        laneColor[j] = nextColor++
      }
      edges.push({ from: col, to: j, lane: laneColor[j], kind: 'out' })
    }
    above.forEach((sha, i) => {
      if (sha !== null && i !== col && lanes[i] === sha) edges.push({ from: i, to: i, lane: laneColor[i], kind: 'pass' })
    })
    while (lanes.length && lanes[lanes.length - 1] === null) lanes.pop()
    width = Math.max(width, lanes.length, col + 1)
    // lanes drawn on this row: its text starts right after the rightmost one (not after the widest row of the graph)
    const span = Math.max(col, ...edges.map((e) => Math.max(e.from, e.to))) + 1
    return { commit: c, col, color: cColor, edges, merge: parents.length > 1, span }
  })
  return { rows, width }
}

/** Lines passing by, joined into one vertical run per lane: one path per run instead of one per lane and row
 * (300 open branches were 45 000 paths). `from`/`to` are row indexes, `to` included. */
function passRuns(rows: ORow[]): { lane: number; color: number; from: number; to: number }[] {
  const runs: { lane: number; color: number; from: number; to: number }[] = []
  const open = new Map<number, { lane: number; color: number; from: number; to: number }>()
  rows.forEach((row, i) => {
    for (const e of row.edges) {
      if (e.kind !== 'pass') continue
      const run = open.get(e.from)
      if (run && run.to === i - 1 && run.color === e.lane) run.to = i
      else {
        const next = { lane: e.from, color: e.lane, from: i, to: i }
        open.set(e.from, next)
        runs.push(next)
      }
    }
  })
  return runs
}

"""


def test_the_git_graph_layout_draws_the_same_with_its_runs_built_in_one_pass(tmp_path):
    src = (WEB / "features" / "git" / "GitGraph.tsx").read_text(encoding="utf-8")
    new = src[src.index("type Edge ="):src.index("const curve =")]
    mod = tmp_path / "graph"
    mod.mkdir()
    (mod / "mod.ts").write_text("type GitCommit = { sha: string; parents: string[]; refs: unknown[] }\n" + new
                                + "\nexport { layout }\n", encoding="utf-8")
    (mod / "old.ts").write_text("type GitCommit = { sha: string; parents: string[]; refs: unknown[] }\n" + OLD_LAYOUT
                                + "\nexport { oldLayout, passRuns }\n", encoding="utf-8")
    out = _run_ts(mod, mod / "mod.ts", """
      const old = await import('./old.ts')
      let seed = 7
      const rnd = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n }
      const histories = []
      for (let h = 0; h < 150; h++) {
        const n = 1 + rnd(60), shas = Array.from({ length: n }, (_, i) => 'c' + h + '_' + i)
        histories.push(shas.map((sha, i) => {
          const parents = []
          for (let k = rnd(4); k > 0; k--) {                      // 0 to 3 parents: later commits, or unknown ones
            const j = i + 1 + rnd(Math.min(12, n - i + 1))
            parents.push(j < n ? shas[j] : 'unknown' + k)
          }
          return { sha, parents, refs: [] }
        }))
      }
      histories.push(Array.from({ length: 301 }, (_, i) => ({ sha: 's' + i, parents: i < 300 ? ['s300'] : [], refs: [] })))
      let same = 0
      for (const commits of histories) {
        const a = old.oldLayout(commits), b = m.layout(commits)
        const rowsOld = a.rows.map((r) => ({ ...r, edges: r.edges.filter((e) => e.kind !== 'pass') }))
        if (JSON.stringify([rowsOld, a.width, old.passRuns(a.rows)]) === JSON.stringify([b.rows, b.width, b.runs])) same++
      }
      return [same, histories.length]
    """)
    assert out[0] == out[1] == 151


AGENTS_ORDER = WEB / "features" / "agents" / "order.ts"


def test_the_agents_order_follows_the_layout_without_searching_the_lists_again_and_again(tmp_path):
    out = _run_ts(tmp_path, AGENTS_ORDER, """
const mk = (project, topic, name) => ({ project, topic, display_name: name, path: `projects/${project}/topics/${topic}/agents/${name}` })
const agents = []
for (let i = 0; i < 2000; i++) agents.push(mk('big', 't', 'a' + String(i).padStart(4, '0')))
agents.push(mk('zed', 't', 'x'), mk('acme', 't', 'y'), mk('ws', 't', 'z'))
const hand = agents.filter((a) => a.project === 'big').map((a) => a.path).reverse()
const lay = { projects: ['zed'], colors: {}, agents: { big: hand } }
let searches = 0
const real = Array.prototype.indexOf
Array.prototype.indexOf = function (...a) { searches++; return real.apply(this, a) }
const groups = m.groupAgents(lay, ['ws', 'big'], agents)
Array.prototype.indexOf = real
return {
  projects: groups.map((g) => g.project),
  first: groups.find((g) => g.project === 'big').agents.slice(0, 2).map((a) => a.display_name),
  size: groups.reduce((n, g) => n + g.agents.length, 0),
  searches,
  proto: m.groupAgents({ projects: [], colors: {}, agents: {} }, [], [mk('constructor', 't', 'q')]).length,
}""")
    assert out["projects"] == ["zed", "ws", "big", "acme"]       # by hand, then the workspace order, then by name
    assert out["first"] == ["a1999", "a1998"] and out["size"] == 2003 and out["proto"] == 1
    assert out["searches"] == 0                                  # ranks come from a Map, not an indexOf per comparison


def test_the_agents_layout_api_is_one_object_until_something_changes():
    src = (WEB / "features" / "agents" / "layout.tsx").read_text(encoding="utf-8")
    body = src[src.index("export function useAgentsLayout"):src.index("// ---- drag and drop")]
    assert "return React.useMemo(() => {" in body and "}, [colorOf, group, projects, lay, all, mutate])" in body
    assert "save.mutate" not in body                             # the whole `save` result is a new object every render


def test_the_avatars_out_of_the_window_share_one_observer_and_are_marked_off(tmp_path):
    (tmp_path / "offscreen.ts").write_text((WEB / "features" / "agents" / "offscreen.ts").read_text(encoding="utf-8"),
                                           encoding="utf-8")
    out = _run_main(tmp_path, """
const made = [], seen = new Set()
globalThis.IntersectionObserver = class {
  constructor(cb) { this.cb = cb; made.push(this) }
  observe(el) { seen.add(el) }
  unobserve(el) { seen.delete(el) }
}
const face = () => { const attrs = new Set(); return { attrs, setAttribute: (k) => attrs.add(k), removeAttribute: (k) => attrs.delete(k) } }
const { pauseOffscreen } = await import('./offscreen.ts')
const faces = Array.from({ length: 50 }, face)
const stops = faces.map((f) => pauseOffscreen(f))
const watched = seen.size
made[0].cb(faces.map((f, i) => ({ target: f, isIntersecting: i < 10 })))   // 10 in the window, 40 out
const off = faces.filter((f) => f.attrs.has('data-off')).length
made[0].cb([{ target: faces[20], isIntersecting: true }])                    // one scrolls into view
const back = faces.filter((f) => f.attrs.has('data-off')).length
stops[21]()                                                                 // an avatar leaves the page
const out = { observers: made.length, watched, off, back, left: seen.size, cleared: !faces[21].attrs.has('data-off') }
""")
    assert out == {"observers": 1, "watched": 50, "off": 40, "back": 39, "left": 49, "cleared": True}


def test_an_animated_avatar_is_watched_and_the_css_pauses_the_ones_marked_off():
    avatar = (WEB / "features" / "agents" / "Avatar.tsx").read_text(encoding="utf-8")
    css = (WEB / "styles" / "globals.css").read_text(encoding="utf-8")
    assert "ref={animate ? pauseOffscreen : undefined}" in avatar          # a still face has nothing to pause
    assert re.search(r"svg\[data-off\] \*[^{]*\{[^}]*animation-play-state: paused !important", css)


def test_a_team_message_never_delivered_is_not_shown_as_delivered():
    chat = (WEB / "features" / "team" / "Chat.tsx").read_text(encoding="utf-8")
    i = chat.index("m.undelivered?.length", chat.index("function DeliveryMarks("))   # its own mark, not the clock of `pending`
    assert "team.undelivered" in chat[i:i + 400] and "names(m.undelivered)" in chat[i:i + 400]
    assert "team.undelivered" in (WEB / "i18n" / "en.ts").read_text(encoding="utf-8")


def test_a_chart_scale_keeps_a_value_that_is_a_power_of_ten_even_when_tiny(tmp_path):
    """10 ** -4 is 0.00009999999999999999: the top of 0.0001 doubled and the ticks carried float noise."""
    out = _run_ts(tmp_path, WEB / "pages" / "dashboard" / "chartScale.ts", """
        const bad = []
        for (let k = -20; k <= 22; k++) { const v = Number(`1e${k}`); if (m.niceMax(v) !== v) bad.push(k) }
        return [bad, m.chartScale([0.0001], 100), m.niceMax(0.00035), m.niceMax(3), m.niceMax(70)]""")
    assert out == [[], {"min": 0, "max": 0.0001, "ticks": [0, 0.00005, 0.0001]}, 0.0005, 5, 100]


def test_a_list_badge_initials_never_cut_an_emoji_in_half(tmp_path):
    src = (WEB / "pages" / "dashboard" / "rich.tsx").read_text(encoding="utf-8")
    m = re.search(r"^function initials\(.*?^}\n", src, re.S | re.M)
    assert m, "initials() not found"
    mod = tmp_path / "src.ts"
    mod.write_text("export " + m.group(0), encoding="utf-8")
    out = _run_ts(tmp_path, mod, """return ['😀 Smile', '𝒜cme beta', '😀', 'acme-corp', 'solo', '', 'a'].map(m.initials)""")
    assert out == ["😀S", "𝒜B", "😀", "AC", "SO", "?", "A"]


def test_a_bash_title_reads_quoted_files_and_patterns_and_skips_option_values(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "sessions" / "toolLabel.ts", """
        const t = (c) => m.toolLabel('Bash', 'shell', { command: c }, (k, v) => k + JSON.stringify(v || {}), (p) => p).title
        return ['cat "my file (1).txt"', 'grep -A 3 foo f.txt', 'rg -t py foo', 'grep -rn "a|b" src', 'cat a.txt && cat b.txt',
                "grep 'x;y' f", 'ls | grep foo'].map(t)""")
    assert out == ['tl.bash.read{"file":"my file (1).txt"}', 'tl.bash.search{"what":"foo"}', 'tl.bash.search{"what":"foo"}',
                   'tl.bash.search{"what":"a|b"}', 'tl.bash.read{"file":"a.txt"}', 'tl.bash.search{"what":"x;y"}',
                   'tl.bash.list{}']


def test_a_touch_cancelled_by_the_system_sends_no_click_to_the_live_browser(tmp_path):
    (tmp_path / "react2.mjs").write_text(REACT_STUB + """export function useCallback(f) { return f }
""", encoding="utf-8")
    src = WEB / "features" / "browser" / "useLiveTouch.ts"
    out = _run_ts_stubbed(tmp_path, src, """
        const sent = []
        const box = { left: 0, top: 0, right: 100, bottom: 100, width: 100, height: 100 }
        const h = {}
        const pane = { current: { addEventListener: (n, f) => { h[n] = f }, removeEventListener() {}, getBoundingClientRect: () => box, clientWidth: 100, clientHeight: 100 } }
        const img = { current: { getBoundingClientRect: () => box, style: {}, offsetLeft: 0, offsetTop: 0, offsetWidth: 100, offsetHeight: 100 } }
        m.useLiveTouch(pane, img, (x) => sent.push(x), true)
        const t = (i, x, y) => ({ identifier: i, clientX: x, clientY: y })
        const ev = (touches) => ({ target: img.current, touches, preventDefault() {} })
        const clicks = () => sent.filter((x) => x.t === 'mouse' && x.type === 'up').length
        const run = (fingers, end) => {
          const before = clicks()
          h.touchstart(ev(fingers))
          h[end](ev([]))
          return clicks() - before
        }
        const one = [t(1, 50, 50)], two = [t(1, 30, 50), t(2, 70, 50)]
        const res = [run(one, 'touchcancel'), run(two, 'touchcancel'), run(one, 'touchend')]
        return res""", prelude="globalThis.setInterval = () => 0\nglobalThis.ResizeObserver = class { observe() {} disconnect() {} }\nglobalThis.requestAnimationFrame = () => 1\nglobalThis.cancelAnimationFrame = () => {}\n",
        swap={"import * as React from 'react'": "import * as React from './react2.mjs'", "import './live-touch.css'\n": ""})
    assert out == [0, 0, 1]


def test_a_lone_carriage_return_is_said_before_the_editor_rewrites_it(tmp_path):
    """CodeMirror cuts on a lone \\r too: such a file is written back with \\n (never all in \\r), and the viewer says so."""
    out = _run_ts(tmp_path, WEB / "features" / "files" / "lineEnds.ts", """
        return ['a\\nb\\rc\\n', 'a\\rb\\nc\\n', 'a\\rb\\r\\nc', 'a\\r\\nb\\n', 'a\\r\\nb\\r\\n', '\\na\\n', 'a\\rb\\r', 'ab']
          .map((v) => [m.eolOf(v), m.mixedEol(v)])""")
    assert out == [["\n", True], ["\n", True], ["\r\n", True], ["\r\n", True], ["\r\n", False], ["\n", False], ["\r", False], ["", False]]
    view = (WEB / "pages" / "files" / "FileView.tsx").read_text(encoding="utf-8")
    assert "mixedEol(base.content)" in view and "{dirty && mixed && (" in view
    assert "eolOf(value)" in (WEB / "features" / "files" / "CodeEditor.tsx").read_text(encoding="utf-8")


def test_a_name_with_letters_that_have_no_accent_form_is_written_in_plain_letters(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "slug.ts", """return ['Œuvres', 'Straße', 'Łódź', 'Ørsted', 'Café Été', 'Æther Þor',
        'Đà Nẵng', '  --Hello, World!  '].map(m.slugify)""")
    assert out == ["oeuvres", "strasse", "lodz", "orsted", "cafe-ete", "aether-thor", "da-nang", "hello-world"]


def test_a_webhook_body_is_indented_without_changing_its_numbers(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "prettyJson.ts", """return [
        m.prettyJson('{"id": 1234567890123456789, "user": {"id": 7350012345678901234}, "e": {}, "l": []}'),
        m.prettyJson('{"p": 10.00, "s": "a,b:{c}\\\\"d", "n": [1, 2]}'),
        m.prettyJson('{"a":1,"b":[true,null],"c":"\\\\u00e9"}'),
        m.prettyJson('not json {1}'), m.prettyJson('')]""")
    assert out[0] == ('{\n  "id": 1234567890123456789,\n  "user": {\n    "id": 7350012345678901234\n  },\n'
                      '  "e": {},\n  "l": []\n}')
    assert out[1] == '{\n  "p": 10.00,\n  "s": "a,b:{c}\\"d",\n  "n": [\n    1,\n    2\n  ]\n}'
    assert out[2] == '{\n  "a": 1,\n  "b": [\n    true,\n    null\n  ],\n  "c": "\\u00e9"\n}'   # the text as written, escapes included
    assert out[3] == "not json {1}" and out[4] == ""


def test_a_webhook_body_with_a_repeated_key_shows_every_value_in_order(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "prettyJson.ts", """return ['10.00', '10'].map((q) =>
        m.prettyJson('{"order":42,"status":"pending","status":"paid","qty":' + q + '}'))""")
    for q, text in zip(("10.00", "10"), out):
        assert text == '{\n  "order": 42,\n  "status": "pending",\n  "status": "paid",\n  "qty": ' + q + '\n}'


def test_a_docs_link_to_a_page_file_opens_that_page_and_keeps_its_anchor(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "docsLinks.ts", """const s = new Set(['voice', 'sessions', 'welcome'])
        return [['18-voice.md#x', '04-sessions.md', './04-sessions.md#layout', 'nope.md', '99-nope.md#a', 'voice',
                 '/docs/voice#x', '/docs/voice.md', 'https://example.com/a.md', 'mailto:a@b.c']
                  .map((h) => m.docRoute(h, s)),
                ['Layout', 'What a package does (before it is installed)', 'Café  1/2', 'a_b-c'].map(m.headingId)]""")
    assert out[0] == ["/docs/voice#x", "/docs/sessions", "/docs/sessions#layout", None, None, "/docs/voice",
                      "/docs/voice#x", "/docs/voice", None, None]
    assert out[1] == ["layout", "what-a-package-does-before-it-is-installed", "café--12", "a_b-c"]


def test_every_page_file_link_of_the_user_docs_points_to_a_page_and_a_heading_that_exist():
    docs = Path(__file__).resolve().parents[2] / "docs" / "user"
    pages = {p.name: p.read_text(encoding="utf-8") for p in docs.glob("*.md")}

    def anchors(text: str) -> set[str]:
        out, fenced = set(), False
        for line in text.splitlines():
            fenced ^= line.startswith("```")
            if not fenced and (h := re.match(r"#{1,6}\s+(.*?)\s*#*\s*$", line)):
                out.add(re.sub(r"[^\w\s-]", "", h.group(1).lower()).replace(" ", "-"))
        return out

    bad = []
    for name, text in pages.items():
        for target, anchor in re.findall(r"\]\((?:\./)?(\d+-[a-z0-9-]+\.md)(?:#([^)]*))?\)", text):
            if target not in pages:
                bad.append(f"{name} -> {target}")
            elif anchor and anchor not in anchors(pages[target]):
                bad.append(f"{name} -> {target}#{anchor}")
    assert not bad, bad


def test_a_docs_link_to_a_page_file_keeps_the_canonical_address_for_a_copy_or_a_new_tab(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "docsLinks.ts", """const s = new Set(['settings-and-keys', 'voice'])
        const gone = []
        const l = m.docLink('11-settings-and-keys.md#apps-panel', s, (to) => gone.push(to))
        l()
        return [l.href, gone, m.docLink('nope.md', s, () => {}), m.docLink('https://example.com/a.md', s, () => {})]""")
    assert out == ["/docs/settings-and-keys#apps-panel", ["/docs/settings-and-keys#apps-panel"], None, None]


def test_a_claude_job_turned_into_a_command_in_the_editor_sends_no_topic_nor_prompt(tmp_path):
    out = _run_ts(tmp_path, SCHEDULE, """const f = {kind: 'shell', command: 'ls', retries: 1, topic_path: 'projects/a/topics/b', prompt: 'p',
          model: 'm', reuse_session: true, permission_mode: 'bypass', budget: '2', check: 'x', fallback: 'codex'}
        return [m.kindFields(f), m.kindFields({...f, kind: 'claude'})]""")
    assert out[0] == {"command": "ls", "retries": 1, "topic_path": "", "prompt": "", "model": "", "reuse_session": False,
                      "permission_mode": "", "budget_usd": 0, "check": "", "fallback": []}
    assert out[1]["topic_path"] == "projects/a/topics/b" and out[1]["command"] == "" and out[1]["fallback"] == ["codex"]
    assert out[1]["budget_usd"] == 2


APPS_LAYOUT = WEB / "components" / "shell" / "appsLayout.ts"


def test_a_pin_change_waits_for_the_one_being_saved(tmp_path):
    out = _run_ts(tmp_path, APPS_LAYOUT, """return [
        m.pinPatch('/sessions', false, [], [], true), m.pinPatch('/settings', true, [], [], true),
        m.pinPatch('/sessions', false, [], [], false), m.pinPatch('/sessions', false, [], ['/sessions', '/files'], false),
        m.pinPatch('/settings', true, ['/settings'], [], false), m.pinPatch('/settings', true, [], [], false)]""")
    assert out == [None, None, {"sidebar_hidden": ["/sessions"]}, {"sidebar_hidden": ["/files"]},
                   {"sidebar_added": []}, {"sidebar_added": ["/settings"]}]


def test_a_saved_layout_keeps_the_place_of_the_apps_that_are_not_available_now(tmp_path):
    out = _run_ts(tmp_path, APPS_LAYOUT, """const g = (id, kind, items) => ({id, title: id === 'features' || id === 'extensions' ? '' : id, kind, items})
        const saved = [g('features', 'features', ['/files']), g('extensions', 'extensions', ['/x/b']),
                       g('g1', 'extensions', ['/x/a', '/x/off', '/x/c', '/x/gone'])]
        // the extensions still loading: only the pages exist, a new empty group is added
        const loading = [g('features', 'features', ['/files']), g('extensions', 'extensions', []),
                         g('g1', 'extensions', []), g('g2', 'features', [])]
        // /x/off is switched off, /x/gone's group was deleted
        const partial = [g('features', 'features', ['/files']), g('extensions', 'extensions', ['/x/b', '/x/c', '/x/a'])]
        return [m.keepUnavailable(saved, loading).map((x) => [x.id, x.items]), m.keepUnavailable(saved, partial).map((x) => [x.id, x.items]),
                m.keepUnavailable(undefined, partial).map((x) => x.items)]""")
    assert out[0] == [["features", ["/files"]], ["extensions", ["/x/b"]], ["g1", ["/x/a", "/x/off", "/x/c", "/x/gone"]], ["g2", []]]
    assert out[1] == [["features", ["/files"]], ["extensions", ["/x/b", "/x/c", "/x/a", "/x/off", "/x/gone"]]]
    assert out[2] == [["/files"], ["/x/b", "/x/c", "/x/a"]]


def test_a_new_layout_keeps_the_manual_order_of_the_pinned_extensions(tmp_path):
    out = _run_ts(tmp_path, APPS_LAYOUT, """const e = (id, pinned, pin_order) => ({id, name: id, pinned, pin_order})
        // alpha and zeta pinned, zeta dragged before alpha; beta not pinned
        const exts = [e('alpha', true, 2), e('beta', false, null), e('zeta', true, 1)]
        const sorted = m.sortExtensions(exts).map((x) => x.id)
        // the layout resolved from the extensions in that order (nothing saved yet), as when a group is created
        const layout = m.resolveLayout(undefined, [], sorted.map((id) => '/x/' + id))
        return [sorted, m.pinsToSave(m.flat(layout), exts), m.pinsToSave(['/x/alpha', '/x/zeta'], exts),
                m.pinsToSave(['/x/zeta', '/x/alpha'], exts), m.pinsToSave(['/x/zeta'], exts)]""")
    assert out == [["zeta", "alpha", "beta"], None, ["alpha", "zeta"], None, None]


def test_dragging_in_the_sidebar_keeps_the_slot_of_a_page_unpinned_from_it(tmp_path):
    out = _run_ts(tmp_path, APPS_LAYOUT, """const full = ['/files', '/sessions', '/']      // /files is unpinned: the bar shows the other two
        const dragged = ['/', '/sessions']
        const order = m.slotOrder(full, dragged)
        const layout = [{id: 'features', title: '', kind: 'features', items: full}, {id: 'extensions', title: '', kind: 'extensions', items: []}]
        // the Apps panel reslots the same drag in its layout
        const panel = m.flat(m.reslot(layout, dragged))
        return [order, panel, m.slotOrder(full, ['/', '/sessions', '/files', '/other']), m.slotOrder(full, ['/files'])]""")
    assert out == [["/files", "/", "/sessions"], ["/files", "/", "/sessions"], ["/", "/sessions", "/files"], ["/files", "/sessions", "/"]]
def test_renaming_a_topic_or_project_moves_the_drafts_of_its_agents_and_groups(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "draftMove.ts", """
        const data = new Map()
        const store = { get length() { return data.size }, key: (i) => [...data.keys()][i] ?? null,
          getItem: (k) => data.get(k) ?? null, setItem: (k, v) => void data.set(k, String(v)), removeItem: (k) => void data.delete(k) }
        const a = 'projects/p/topics/old/agents/bot'
        const files = JSON.stringify([{ path: '/ws/' + a + '/attachments/2026-12/note.txt' }])
        data.set('mx-draft:agent:' + a, 'hello')
        data.set('mx-draft:agent:' + a + ':atts', files)
        data.set('mx-prefilled:agent:' + a, 'x')
        data.set('mx-draft:agent:projects/p/topics/older/agents/bot', 'other topic')
        data.set('mx-draft:group:projects/p/groups/g', 'group text')
        data.set('mx-draft:s_123', 'a session')
        m.moveStoredDrafts(store, 'projects/p/topics/old', 'projects/p/topics/new')
        m.moveStoredDrafts(store, 'projects/p', 'projects/q')
        return Object.fromEntries([...data].sort())""")
    moved = "projects/q/topics/new/agents/bot"
    assert out == {
        "mx-draft:agent:projects/q/topics/older/agents/bot": "other topic",
        "mx-draft:agent:" + moved: "hello",
        "mx-draft:agent:" + moved + ":atts": '[{"path":"/ws/' + moved + '/attachments/2026-12/note.txt"}]',
        "mx-prefilled:agent:" + moved: "x",
        "mx-draft:group:projects/q/groups/g": "group text",
        "mx-draft:s_123": "a session",
    }


def test_opening_a_run_reads_the_alerts_only_once_the_session_is_known_to_be_the_agents(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "agents" / "runSeen.ts", """
        const a = 'projects/p/topics/t/agents/bot'
        return [m.runSeenRequest(undefined, a, 2, 1),
                m.runSeenRequest('projects/p/topics/other', a, 2, 1),
                m.runSeenRequest(a, a, 2, 1),
                m.runSeenRequest(a, a, 2, 0),
                m.runSeenRequest(a, a, 0, 0)]""")
    a = "projects/p/topics/t/agents/bot"
    assert out == [None, None, {"path": a, "errors": True}, {"path": a, "errors": False}, None]


def test_a_run_waits_only_for_a_request_of_its_own_session(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "agents" / "waiting.ts", """
        const old = [{ session: 's_old' }]
        return [m.sessionWaits([], 's_new'), m.sessionWaits(old, 's_new'), m.sessionWaits([...old, { session: 's_new' }], 's_new')]""")
    assert out == [False, False, True]


def test_text_typed_while_the_memory_saves_keeps_the_editor_open(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "agents" / "memorySave.ts", """
        return [m.afterMemorySave('sent', 'sent', 5), m.afterMemorySave('sent', 'sent plus last sentence', 5)]""")
    assert out == [{"edit": None}, {"edit": "sent plus last sentence", "mtime": 5}]
def test_the_docs_search_finds_names_with_underscores_and_dashes(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "docsLinks.ts", """const md = '| Key | Use |\\n|---|---|\\n| `GITHUB_TOKEN` | **a** _soft_ |\\n\\n- set RESTORE_FROM or --dry-run\\n'
        const hit = (q) => { const s = m.snippet(md, q); return s && s.match }
        return [hit('GITHUB_TOKEN'), hit('RESTORE_FROM'), hit('--dry-run'), hit('soft'), hit('_soft'), m.snippet(md, 'absent'),
          m.snippet(md, 'Use').after.includes('---')]""")
    assert out == ["GITHUB_TOKEN", "RESTORE_FROM", "--dry-run", "soft", None, None, False]


def test_a_write_answer_counts_only_with_the_servers_confirmation_and_the_new_date(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "files" / "writeResult.ts", """
        return [{ok: true, mtime: 1.5e9}, '<html>proxy</html>', undefined, null, {}, {ok: true}, {ok: true, mtime: '12'},
          {ok: false, mtime: 5}, {ok: true, mtime: NaN}].map(m.writeConfirmed)""")
    assert out == [True, False, False, False, False, False, False, False, False]


def test_a_dropped_upload_with_an_expired_session_goes_back_to_the_sign_in(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = (WEB / "lib" / "xhrUpload.ts").read_text(encoding="utf-8").replace("'./api'", "'./api.ts'")
    (tmp_path / "xhrUpload.ts").write_text(src, encoding="utf-8")
    (tmp_path / "api.ts").write_text(
        "export const calls: unknown[] = []\nexport const networkError = () => new Error('network')\n"
        "export const signOutIfAuthRequired = (status: number, data: unknown) => { calls.push([status, data]) }\n", encoding="utf-8")
    (tmp_path / "main.mjs").write_text("""
import { xhrUpload } from './xhrUpload.ts'
import { calls } from './api.ts'
let answer
globalThis.XMLHttpRequest = class {
  upload = {}
  open() {}
  setRequestHeader() {}
  send() { queueMicrotask(() => { Object.assign(this, answer); this.onload() }) }
}
const out = []
for (answer of [{ status: 401, statusText: 'x', responseText: '{"error":"auth_required"}' }, { status: 200, statusText: 'ok', responseText: 'not json' }]) {
  calls.length = 0
  const r = await xhrUpload('/u', new File(['x'], 'a.txt'))
  out.push([r.status, r.data, [...calls]])
}
console.log(JSON.stringify(out))
""", encoding="utf-8")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "main.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    if r.returncode and ("strip-types" in r.stderr or "Unknown file extension" in r.stderr):
        pytest.skip("this node cannot strip types")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [[401, {"error": "auth_required"}, [[401, {"error": "auth_required"}]]], [200, None, [[200, None]]]]


def test_the_event_stream_catches_up_on_its_first_open_after_failures(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "streamLink.ts", """
        const clean = m.streamLink().opened(1000)                     // first open, nothing failed: no catch-up
        const a = m.streamLink()                                      // never opened before
        const f = [a.failed(2000), a.failed(3000), a.failed(4000), a.failed(5000)]
        const afterFailures = a.opened(20000)
        const b = m.streamLink()
        b.opened(0); b.failed(100); const dropped = b.opened(900)     // the ordinary reconnection
        const c = m.streamLink(); c.failed(0); c.opened(1); const calm = c.opened(2)
        return [clean, f, afterFailures, a.attempt, dropped, calm]""")
    assert out == [None, [1, 2, 3, 4], 18000, 0, 800, None]


def test_a_key_another_shortcut_took_does_not_leave_the_g_prefix_waiting(tmp_path):
    out = _run_ts(tmp_path, WEB / "commands" / "hotkeyMatch.ts", """
        const to = ['d', 's', 'f', 't']
        const ev = (key) => ({ key, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, defaultPrevented: false })
        const run = (keys) => {
          const seqs = to.map((k) => m.hotkeySeq(['g', k]))
          const opened = []
          for (const key of keys) {
            const e = ev(key)
            seqs.forEach((q, i) => { if (q.press(e) === 'fire') { e.defaultPrevented = true; opened.push(to[i]) } })
          }
          return opened.join('')
        }
        return [run('gs'), run('gsf'), run('gsgf'), run('gsgt'), run('gdgs'), run('s')]""")
    assert out == ["s", "s", "sf", "st", "ds", ""]


def test_the_palette_lists_every_active_page_extension_whether_pinned_or_not(tmp_path):
    out = _run_ts(tmp_path, WEB / "components" / "shell" / "extPages.ts", """
        const e = (id, over = {}) => ({ id, name: id.toUpperCase(), type: 'page', enabled: true, error: null, pinned: false, ...over })
        return [m.activePages([e('orion', { pinned: true }), e('alta', { pinned: true }), e('ceto'), e('boreal', { enabled: false }),
                               e('broken', { error: 'x' }), e('w', { type: 'widget' })]), m.activePages(undefined)]""")
    assert out == [[{"id": "orion", "name": "ORION", "to": "/x/orion"}, {"id": "alta", "name": "ALTA", "to": "/x/alta"},
                    {"id": "ceto", "name": "CETO", "to": "/x/ceto"}], []]
    palette = (WEB / "components" / "shell" / "CommandPalette.tsx").read_text(encoding="utf-8")
    assert "activePages(extList)" in palette and "navigate(x.to)" in palette


def test_a_tab_dropped_between_two_stacked_sessions_lands_where_the_marker_was(tmp_path):
    store = (WEB / "pages" / "sessions" / "store.ts").read_text(encoding="utf-8")   # (runtime imports: cut out the strip helpers)
    mod = tmp_path / "strip.ts"
    mod.write_text("type Col = any\n" + store[store.index("export const MAX_STACK"):store.index("export const ROW_SPLIT_MIN")],
                   encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    out = _run_ts(run, mod, """const S = (spec) => spec.split(' ').map((k) => (k.endsWith('^') ? { key: k.slice(0, -1), below: true } : { key: k }))
        const fmt = (cols) => cols.map((c) => c.key + (c.below ? '^' : '')).join(' ')
        const go = (spec, key, target, side) => fmt(m.moveTabCols(S(spec), key, target, side))
        return [go('a b c d', 'd', 'a', 'right'), go('a b^ c d', 'd', 'a', 'right'), go('a b^ c d', 'd', 'b', 'left'),
                go('a b^ c d', 'd', 'b', 'right'), go('a b^ c^ d', 'c', 'a', 'right'), go('a b^ c d', 'a', 'c', 'right'),
                m.moveTabCols(S('a b'), 'a', 'a', 'left')]""")
    assert out == ["a d b c", "a d b c", "a d b c", "a b^ d c", "a c b d", "b c a d", None]


def test_the_docs_search_cleans_each_page_once_not_on_every_key(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "docsLinks.ts", """
        const real = String.prototype.replace
        let n = 0
        String.prototype.replace = function (...a) { n++; return real.apply(this, a) }
        const md = '# Title\\n\\nSome `code` and **bold** text about GITHUB_TOKEN.\\n'
        const run = (q) => { n = 0; const r = m.snippet(md, q); return [r && r.match, n] }
        const first = run('bold'), second = run('bold t'), third = run('github_token')
        const other = (n = 0, m.snippet(md + 'more', 'more'), n)
        String.prototype.replace = real
        return [first[0], first[1] > 0, second, third, other > 0]""")
    assert out == ["bold", True, ["bold t", 0], ["GITHUB_TOKEN", 0], True]


def test_a_link_to_a_heading_waits_for_the_page_to_be_on_screen(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "docsLinks.ts", """
        return [m.anchorId('#install-without-root', false), m.anchorId('#install-without-root', true), m.anchorId('#caf%C3%A9', true),
                m.anchorId('#100%', true), m.anchorId('', true)]""")
    assert out == [None, "install-without-root", "café", "100%", None]
    src = (WEB / "pages" / "docs" / "index.tsx").read_text(encoding="utf-8")
    effect = src[src.index("anchorId(hash, shown)"):]
    assert "}, [hash, shown])" in effect[:400]
def test_the_restart_watch_gives_up_on_a_timer_not_on_an_answer(tmp_path):
    watch = WEB / "pages" / "settings" / "sections" / "restartWatch.ts"
    out = _run_ts(tmp_path, watch, "return [m.restartTimeLeft(1000, 1000), m.restartTimeLeft(1000, 11000), "
                  "m.restartTimeLeft(1000, 1000 + 900000), m.restartTimeLeft(1000, 1000 + 960000), m.restartTimeLeft(5000, 1000)]")
    assert out == [900000, 890000, 0, 0, 900000]
    card = (WEB / "pages" / "settings" / "sections" / "VersionCard.tsx").read_text(encoding="utf-8")
    assert "setTimeout(" in card and "restartTimeLeft(start.current" in card
    assert "Date.now() - start.current > UPDATE_TIMEOUT_MS" not in card     # the old check, reached only on an answer
UPDATE_STATE = WEB / "lib" / "updateState.ts"


def test_a_failed_recheck_keeps_the_last_valid_update_plan_on_screen(tmp_path):
    out = _run_ts(tmp_path, UPDATE_STATE, """
        const plan = { ok: true, verdict: 'adapt', customs: [] }
        return [m.planView(plan, true, false), m.planView(plan, false, false), m.planView(undefined, true, false),
                m.planView(undefined, false, true)]""")
    assert [o["kind"] for o in out] == ["plan", "plan", "plain", "loading"]
    assert [o["delayed"] for o in out] == [True, False, False, False]


def test_only_a_finished_simulation_announces_a_compatible_update(tmp_path):
    out = _run_ts(tmp_path, UPDATE_STATE, """
        const ok = { verdict: 'simple', customs: [{ status: 'ok' }, { status: 'review' }] }
        return [m.planVerdict(ok), m.planVerdict({ verdict: 'simple', customs: [{ status: 'ok' }, { status: 'unknown' }] }),
                m.planVerdict({ verdict: 'adapt', customs: [{ status: 'unknown' }] })]""")
    assert out == ["simple", "unverified", "adapt"]


def test_the_update_plan_is_asked_again_when_the_local_revision_changes(tmp_path):
    out = _run_ts(tmp_path, UPDATE_STATE, "return [m.preflightKeyPart('t1', 'a'), m.preflightKeyPart('t1', 'b'), m.preflightKeyPart('t1', 'a')]")
    assert out[0] != out[1] and out[0] == out[2]
    src = (WEB / "lib" / "queries" / "system.ts").read_text(encoding="utf-8")
    check = src[src.index("export function useCheckVersion()"):src.index("export function useChangelog")]
    assert "invalidateQueries({ queryKey: qk.system.preflight })" in check                 # the manual check drops the plan
    assert "preflightKeyPart(target, local)" in src


def test_a_rollback_that_failed_is_never_shown_as_a_restored_version(tmp_path):
    out = _run_ts(tmp_path, UPDATE_STATE, """
        return [m.pendingKind({ pending: { reason: 'health' } }), m.pendingKind({ pending: { reason: 'dependencies', rollback_failed: true } }),
                m.pendingKind({ pending: { reason: 'health', rollback_failed: true } }), m.pendingKind({ pending: { reason: 'conflict' } }),
                m.pendingKind({ pending: null, custom: { rebase: true } })]""")
    assert out == ["rolled_back", "rollback_failed", "rollback_failed", "conflict", "conflict"]


def test_a_report_of_the_previous_version_is_hidden_until_the_new_one_arrives(tmp_path):
    out = _run_ts(tmp_path, UPDATE_STATE, """
        const old = { at: 1, version: '2.3.9', ok: false, problems: 1 }, now = 1_000_000 * 1000
        const v = (report, to, at) => ({ version: '2.4.0', report, after: { to, at } })
        return [m.currentReport(v(old, '2.4.0', 1_000_000)), m.currentReport(v({ ...old, version: '2.4.0', ok: true }, '2.4.0', 1_000_000)) !== null,
                m.awaitingReport(v(old, '2.4.0', 1_000_000 - 30), now), m.awaitingReport(v({ ...old, version: '2.4.0' }, '2.4.0', 1_000_000 - 30), now),
                m.awaitingReport(v(null, '2.4.0', 1_000_000 - 3600), now), m.awaitingReport(v(null, '2.3.9', 1_000_000 - 30), now)]""")
    assert out == [None, True, True, False, False, False]
    src = (WEB / "lib" / "queries" / "system.ts").read_text(encoding="utf-8")
    assert "awaitingReport(q.state.data, Date.now())" in src                               # the page asks again meanwhile


PALETTE_VIEW = WEB / "components" / "shell" / "paletteView.ts"


def test_the_palette_lists_only_results_of_the_text_in_the_field(tmp_path):
    # the search answers for the text 200 ms ago: Enter right after a keystroke opened a session of the old query
    out = _run_ts(tmp_path, PALETTE_VIEW, "return [m.settled('checkout', 'checkout '), m.settled('checkout', 'checkoutzzzzzz')]")
    assert out == [True, False]
    src = (WEB / "components" / "shell" / "CommandPalette.tsx").read_text(encoding="utf-8")
    assert "const live = settled(dq, q)" in src
    assert "const found = live && asyncResults.q === dq" in src
    assert "live && counts.q === dq" in src and "const ownN = live && asyncResults.q === dq" in src


def test_the_palette_says_nothing_found_only_when_no_session_or_result_is_listed(tmp_path):
    # cmdk does not count the force-mounted sessions and search results: "Nothing found." sat above a session
    out = _run_ts(tmp_path, PALETTE_VIEW, "return [m.showEmpty(1, 0), m.showEmpty(0, 2), m.showEmpty(0, 0)]")
    assert out == [False, False, True]
    src = (WEB / "components" / "shell" / "CommandPalette.tsx").read_text(encoding="utf-8")
    assert re.search(r"showEmpty\(sessions\.length, Object\.keys\(asyncGroups\)\.length\) && \(\s*<Cmdk\.Empty", src)


def test_the_call_screen_menu_stays_while_a_device_is_shared_even_if_it_went_offline(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "voice" / "call" / "screenMenu.ts", """
        const a = { id: 'a' }
        return [m.screenMenu([a], null), m.screenMenu([], a), m.screenMenu(undefined, a), m.screenMenu([], null), m.screenMenu(undefined, null)]""")
    assert [o["show"] for o in out] == [True, True, True, False, False]
    call = (WEB / "features" / "voice" / "VoiceCall.tsx").read_text(encoding="utf-8")
    assert "screenMenu(liveDevices, device).show && (" in call and "!!liveDevices?.length && (" not in call
    assert out[0]["devices"] == [{"id": "a"}] and out[1]["devices"] == []


def test_messages_taken_back_while_the_composer_is_away_land_once_in_the_draft_and_leave_without_touching_other_files(tmp_path):
    out = _run_ts(tmp_path, WEB / "pages" / "sessions" / "draftBack.ts", """
      const memo = { path: '/w/memo.txt', name: 'memo.txt', size: 3 }
      const photo = { path: '/w/photo.png', name: 'photo.png', size: 9 }
      // a question refused after the composer went away: its text and files come back to the stored draft
      const a = m.draftWith('annexe', [], { text: 'the question', attachments: ['/w/memo.txt'] })
      // the draft already carried the photo: coming back adds nothing for it, undoing it leaves it attached
      const b = m.draftWith('', [photo], { text: '', attachments: ['/w/photo.png', '/w/memo.txt', '/w/memo.txt'] })
      return { a: [a.text, a.atts.map((x) => x.path), a.added],
               b: [b.text, b.atts.map((x) => x.path), b.added],
               undoA: m.draftWithout(a.atts, a.added).map((x) => x.path),
               undoB: m.draftWithout(b.atts, b.added).map((x) => x.path),
               nothing: m.draftWithout([memo], []).length }""")
    assert out == {"a": ["the question\n\nannexe", ["/w/memo.txt"], ["/w/memo.txt"]],
                   "b": ["", ["/w/photo.png", "/w/memo.txt"], ["/w/memo.txt"]],
                   "undoA": [], "undoB": ["/w/photo.png"], "nothing": 1}


def test_the_composer_and_the_column_use_the_stored_draft_when_the_box_is_away():
    col = (WEB / "pages" / "sessions" / "Column.tsx").read_text(encoding="utf-8")
    back = col[col.index("const back = () =>"):col.index("aside.start(")]
    assert "else keepInDraft(sid, seed)" in back                      # not only `composer.current?.bringBack`
    comp = (WEB / "pages" / "sessions" / "Composer.tsx").read_text(encoding="utf-8")
    edit = comp[comp.index("const editQueue"):comp.index("const uploading =")]
    assert "addedHere" in edit and "unkeepFromDraft" in edit
    assert "!local.attachments.includes(x.path)" not in edit and "local.attachments.filter((p) => !got.attachments" not in edit


USAGE = WEB / "pages" / "settings" / "sections" / "Usage.tsx"
USAGE_VIEW = USAGE.with_name("usageView.ts")


def test_usage_filters_offer_nothing_while_the_facets_are_those_of_the_previous_mode(tmp_path):
    out = _run_ts(tmp_path, USAGE_VIEW, """return [m.facetValues(['openai#1', 'unknown'], true), m.facetValues(['harness'], true, 'harness'),
        m.facetValues(['harness', 'key:123'], false), m.facetValues(undefined, false)]""")
    assert out == [[], ["harness"], ["harness", "key:123"], []]
    src = USAGE.read_text(encoding="utf-8")
    assert "facetValues(facets[field], stale && field !== 'funding'" in src and "stale={otherMode}" in src
    assert "otherMode = q.isPlaceholderData && shownLocal.current !== local" in src   # a new period keeps the choices


def test_a_failed_refresh_keeps_the_last_subscription_plans_and_says_so(tmp_path):
    out = _run_ts(tmp_path, USAGE_VIEW, """const d = { plans: [{ id: 'chatgpt' }] }
        return [m.plansShown({ data: d, isError: false }), m.plansShown({ data: d, isError: true }),
          m.plansShown({ data: undefined, isError: true })]""")
    assert out == [{"plans": [{"id": "chatgpt"}], "stale": False}, {"plans": [{"id": "chatgpt"}], "stale": True},
                   {"plans": [], "stale": False}]
    src = USAGE.read_text(encoding="utf-8")
    assert "!plans.isError &&" not in src and "shown.plans.map(" in src and "{shown.stale && " in src


def test_the_usage_table_is_empty_from_its_rows_not_from_the_session_count():
    # the local gateway counts requests and tokens, never sessions: its rows must not come with "nothing used"
    src = USAGE.read_text(encoding="utf-8")
    table = src[src.index('<tbody className="divide-y">'):]
    empty = table[:table.index("stats.period.none")]
    assert "{!rows.length && (" in empty and "totals.sessions" not in empty


def test_the_secret_field_of_a_device_request_is_named_like_its_placeholder(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "devices" / "secretLabel.ts", "return [m.secretLabelKey(true), m.secretLabelKey(false), m.secretLabelKey()]")
    bar = (WEB / "features" / "devices" / "SessionDevices.tsx").read_text(encoding="utf-8")
    assert "placeholder={label}" in bar and "aria-label={label}" in bar
    assert out == ["devices.ask.secretReplace", "devices.ask.secretNew", "devices.ask.secretNew"]


def test_team_delivery_marks_have_a_place_for_files_polls_and_summaries(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "team" / "delivery.ts", """return [m.textBubble({ text: 'hi' }), m.textBubble({ text: '' }),
        m.textBubble({ kind: 'poll', text: 'q' }), m.textBubble({ kind: 'summary', text: 's' }), m.textBubble({ text: 'x', deleted: true })]""")
    chat = (WEB / "features" / "team" / "Chat.tsx").read_text(encoding="utf-8")
    assert "mine && !m.deleted && !textBubble(m) && (" in chat and chat.count("<DeliveryMarks ") == 2
    assert out == [True, False, False, False, False]


def test_every_dictation_setting_says_what_the_release_does(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "voice" / "end.ts", """const s = (r, a) => ({ send_recording: r, auto_send: a })
        return [m.voiceEnd(true, s(false, false)), m.voiceEnd(true, s(true, false)), m.voiceEnd(false, s(false, false)),
          m.voiceEnd(false, s(false, true)), m.voiceEnd(true, undefined)].map((e) => [e, m.sendsAll(e)])""")
    mic = (WEB / "features" / "voice" / "VoiceButton.tsx").read_text(encoding="utf-8")
    assert "sendsAll(end) ? t('voice.stopSend')" in mic and "sendsAll(end) ? t('voice.releaseSend')" in mic
    assert out == [["attach", False], ["send", True], ["draft", False], ["text", True], ["attach", False]]


def test_the_filter_bar_of_the_palette_scrolls_just_enough_to_show_the_chosen_filter(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "scrollToShow.ts", """return [
        m.scrollToShow(0, 300, 20, 120),      // already inside: stays
        m.scrollToShow(0, 300, 250, 363),     // cut on the right: moves right, keeps an 8 px edge
        m.scrollToShow(200, 300, -90, 10),    // cut on the left: moves left, keeps an 8 px edge
        m.scrollToShow(0, 100, -5, 195),      // wider than the bar: its start wins
    ]""")
    assert out == [0, 71, 102, -13]


def test_dozens_of_git_branches_fold_their_lanes_instead_of_pushing_the_commit_text_away(tmp_path):
    out = _run_ts(tmp_path, WEB / "features" / "git" / "laneFit.ts", """const f = (w, b) => m.laneFit(w, b, 16, 7, 0.34, 12)
        return [f(3, 314), f(14, 314), f(46, 1000), f(46, 314), f(46, 0)]""")
    few, fourteen, wide, many, unmeasured = out
    assert few == {"lane": 16, "cols": 3}                          # few branches: as before
    assert fourteen == {"lane": 7, "cols": 12}                     # squeezed to the minimum, the last two share a column
    assert many["lane"] == 7 and 2 <= many["cols"] < 46            # folded
    assert 24 + many["lane"] * (many["cols"] - 1) <= 314 * 0.34    # within the share of the list
    assert wide == {"lane": 7, "cols": 46} and unmeasured == {"lane": 16, "cols": 46}


def test_the_seen_toggle_of_a_health_issue_is_at_least_40_px_wide_on_touch_with_its_icon_centered():
    src = (WEB / "components" / "shell" / "HealthIndicator.tsx").read_text(encoding="utf-8")
    panel = src[src.index("function IssueList("):src.index("function Metric(")]
    btn = panel[panel.index("<button"):panel.index("</button>")]
    cls = re.search(r'className="([^"]*)"', btn)[1].split()
    assert "pointer-coarse:h-10" in cls and "pointer-coarse:min-w-10" in cls and "justify-center" in cls


def test_the_detail_of_a_system_alert_in_settings_opens_without_a_hover():
    src = (WEB / "components" / "shell" / "HealthIndicator.tsx").read_text(encoding="utf-8")
    panel = src[src.index("function IssueList("):src.index("function Metric(")]
    assert "<details" in panel and "<summary" in panel and "{i.detail}</p>" in panel    # a real disclosure: keyboard, screen reader, touch
    assert "{i.detail && (" in panel and "t('health.more')" in panel                    # same words as the health window


def test_arrow_keys_move_through_a_radio_group_and_wrap_around(tmp_path):
    out = _run_ts(tmp_path, WEB / "lib" / "radioStep.ts", """return [['ArrowRight', 0, 4], ['ArrowDown', 3, 4], ['ArrowLeft', 0, 4],
        ['ArrowUp', 2, 4], [' ', 1, 4], ['Enter', 1, 4], ['Tab', 1, 4], ['ArrowRight', 0, 0]].map(([k, i, n]) => m.radioStep(k, i, n))""")
    assert out == [1, 0, 3, 1, None, None, None, None]


def test_the_import_agents_are_one_tab_stop_moved_by_the_arrows():
    src = (WEB / "features" / "import" / "ImportWizard.tsx").read_text()
    assert "tabIndex={agent === a.value ? 0 : -1}" in src
    key = src.split("onKeyDown={(e) => {")[1].split("className=")[0]
    assert "radioStep(e.key, i, AGENTS.length)" in key and "e.preventDefault()" in key and "setAgent(AGENTS[n].value)" in key and ".focus()" in key
    assert "onClick={() => setAgent(a.value)}" in src       # Space and Enter click the focused button
