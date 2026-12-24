"""The dictionary the first page needs stays small: the preload map of the built index.html (vite.config.ts,
routePreload) gives, per language, the core dictionary and the groups of each route (src/i18n/groups.ts)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
BUDGET = 20_000  # brotli bytes of dictionary on the first load of the dashboard or a session (was ~35 kB in one piece)


def _preload_map() -> dict:
    html = (DIST / "index.html").read_text(encoding="utf-8")
    m = re.search(r"var m=(\{.*?\}),p=location", html)
    assert m, "route preload script missing from web/dist/index.html"
    return json.loads(m.group(1))


def _br(href: str) -> int:
    f = DIST / href.lstrip("/")
    br = f.with_name(f.name + ".br")
    return (br if br.is_file() else f).stat().st_size


@pytest.mark.skipif(not (DIST / "index.html").is_file(), reason="web/dist not built")
@pytest.mark.parametrize("path", ["/", "/sessions"])
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_first_load_dictionary_is_split(path, lang):
    m = _preload_map()
    groups = next((r[2] if len(r) > 2 else [] for r in m["r"] if re.search(r[0], path)), [])
    chunks = m["l"][lang]
    assert isinstance(chunks, dict) and "core" in chunks, f"{lang}: the dictionary is one chunk"
    files = [chunks["core"], *(chunks[g] for g in groups)]
    assert sum(_br(f) for f in files) <= BUDGET, files


@pytest.mark.skipif(not (DIST / "index.html").is_file(), reason="web/dist not built")
def test_every_route_group_has_a_chunk_in_every_language():
    m = _preload_map()
    for lang, chunks in m["l"].items():
        for r in m["r"]:
            for g in r[2] if len(r) > 2 else []:
                assert (DIST / chunks[g].lstrip("/")).is_file(), (lang, r[0], g)


def _run_preload_script(cases: list[dict]) -> list[list[str]]:
    """Runs the inline script of vite.config.ts (routePreload) in node, on a small map, once per case
    ({path, nav, stored}: stored = the raw `mx-ui` value, None = absent, "THROW" = localStorage fails)."""
    import shutil
    import subprocess
    import tempfile
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = (Path(__file__).resolve().parents[2] / "web" / "vite.config.ts").read_text(encoding="utf-8")
    tpl = re.search(r"const code = `(.*?)`\n", src, re.S)
    assert tpl, "the preload script template moved in vite.config.ts"
    tpl = tpl.group(1).replace("${JSON.stringify({ r: routes, l: langs })}", "${MAP}")
    langs = {c: {"core": f"/{c}-core.js", "grp": f"/{c}-grp.js"} for c in ("en", "fr", "zh")}
    routes = [["^/sessions$", ["/sessions.js"], ["grp"]], ["^/settings(/[^/]+)?$", ["/settings.js"], ["grp"]],
              ["^/$", ["/home.js"], []]]
    js = ("const vm = require('node:vm')\nconst MAP = JSON.stringify(" + json.dumps({"r": routes, "l": langs}) + ")\n"
          "const code = eval('`' + " + json.dumps(tpl) + " + '`')\nconst out = []\n"
          "for (const c of " + json.dumps(cases) + ") {\n  const links = []\n"
          "  const store = { getItem: () => { if (c.stored === 'THROW') throw new Error('denied'); return c.stored } }\n"
          "  const document = { head: { appendChild: (k) => links.push(k.href) }, createElement: () => ({}) }\n"
          "  vm.runInNewContext(code, { location: { pathname: c.path }, navigator: { language: c.nav }, localStorage: store, document })\n"
          "  out.push(links)\n}\nconsole.log(JSON.stringify(out))\n")
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "preload.cjs"
        f.write_text(js, encoding="utf-8")
        r = subprocess.run([node, str(f)], cwd=d, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_preload_script_matches_the_paths_the_router_matches():
    paths = ["/sessions", "/sessions/", "/Sessions", "/SESSIONS//", "/settings/usage/", "/Settings/Usage", "/"]
    out = _run_preload_script([{"path": p, "nav": "fr", "stored": None} for p in paths])
    assert out[0] == ["/sessions.js", "/fr-core.js", "/fr-grp.js"]
    assert out[1] == out[2] == out[3] == out[0]
    assert out[4] == out[5] == ["/settings.js", "/fr-core.js", "/fr-grp.js"]
    assert out[6] == ["/home.js", "/fr-core.js"]                 # the root keeps its slash
    assert _run_preload_script([{"path": "/nowhere/", "nav": "fr", "stored": None}])[0] == ["/fr-core.js"]


def test_the_preload_script_falls_back_on_the_language_as_the_preferences_store_does():
    def pref(v):
        return json.dumps({"state": {"language": v}, "version": 0})
    cases = [("fr", None, "fr"), ("zh", None, "zh"), ("de", None, "en"),            # no preference: the browser's, else English
             ("zh", pref("fr"), "fr"), ("zh", pref("xx"), "zh"), ("zh", pref(""), "zh"),
             ("zh", pref("constructor"), "zh"), ("zh", pref(5), "zh"), ("zh", "{", "zh"), ("zh", "null", "zh"),
             ("zh", "[]", "zh"), ("zh", '{"state":null}', "zh"), ("zh", "THROW", "zh")]
    out = _run_preload_script([{"path": "/sessions", "nav": nav, "stored": st} for nav, st, _ in cases])
    for (nav, st, want), links in zip(cases, out):
        assert links == ["/sessions.js", f"/{want}-core.js", f"/{want}-grp.js"], (nav, st, links)
