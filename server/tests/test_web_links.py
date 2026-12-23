"""Addresses written by Claude in an answer: the patterns of the interface that decide what loads or becomes a link."""
from __future__ import annotations

import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "src"


def _js_regex(path: Path, prefix: str) -> re.Pattern[str]:
    """The regex literal that follows `prefix` in a source file (the patterns used are valid Python ones too)."""
    src = path.read_text(encoding="utf-8")
    m = re.search(re.escape(prefix) + r"/((?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\n\[])+)/([a-z]*)", src)
    assert m, prefix
    return re.compile(m.group(1), re.I if "i" in m.group(2) else 0)


def test_a_markdown_address_that_the_browser_reads_as_another_host_is_external():
    external = _js_regex(WEB / "components" / "ui" / "markdown.tsx", "const EXTERNAL = ")
    # `/\host` and `\\host` are read by browsers as `//host`: an image there would load without a click
    for src in ("https://evil.com/a.png", "//evil.com/a.png", "/\\evil.com/a.png", "\\\\evil.com/a.png",
                "\\/evil.com/a.png", "/\t/evil.com/a.png", "HTTPS://evil.com/a.png"):
        assert external.match(src), src
    for src in ("/api/files/raw?path=a.png", "/sessions", "./a.png", "../a.png", "#top"):
        assert not external.match(src), src


def test_the_usage_link_of_a_cut_turn_only_points_at_claude_or_anthropic():
    cut = WEB / "pages" / "sessions" / "Cut.tsx"
    usage = _js_regex(cut, "const usageUrl = (text = '') => ")
    found = lambda text: (m := usage.search(text)) and m.group(0)  # noqa: E731
    assert found("See https://claude.ai/settings/usage.") == "https://claude.ai/settings/usage."
    assert found("Visit https://console.anthropic.com/settings/billing, then") == "https://console.anthropic.com/settings/billing"
    assert found("Visit https://anthropic.com/pricing") == "https://anthropic.com/pricing"
    for text in ("Pay at https://evilanthropic.com/pay", "Pay at https://x.evilanthropic.com/pay",
                 "Pay at https://.anthropic.com/pay"):
        assert not found(text), text


def test_a_command_followed_by_a_message_sends_the_message():
    # "/plan" then a message (same line or the next one) ran /plan and the draft was cleared without being sent
    src = (WEB / "pages" / "sessions" / "SlashMenu.tsx").read_text()
    action = _js_regex(WEB / "pages" / "sessions" / "SlashMenu.tsx", "const m = ")
    assert action.match("/model opus")[2] == "opus"
    assert action.match("/plan")
    assert not action.match("/plan\nfix the login page")
    body = src[src.index("export function slashAction"):]
    assert "if (arg && !cmd?.args?.length && !cmd?.freeArg) return null" in body


def test_picking_a_mention_keeps_the_line_break_that_follows():
    src = (WEB / "pages" / "sessions" / "Composer.tsx").read_text()
    m = re.search(r"text\.slice\(caret\)\.replace\(/((?:\\.|[^/\\\n])+)/, ''\)", src)
    assert m
    rest = re.compile(m[1])
    assert rest.sub("", "Le\nnext line", count=1) == "\nnext line"
    assert rest.sub("", "Le next", count=1) == "next"


def test_a_mention_is_only_kept_when_its_whole_name_is_written():
    # "@Leah" typed after picking Lea still mentioned Lea
    src = (WEB / "pages" / "sessions" / "mentions.tsx").read_text()
    assert "(?![\\\\p{L}\\\\p{N}_-])" in src and "written(text, x.label)" in src


def test_an_icon_name_is_never_read_from_the_object_prototype():
    # a page manifest with the icon "constructor" rendered Object as a component: Settings > Pages crashed
    src = (WEB / "components" / "ui" / "icon.tsx").read_text()
    assert "Object.hasOwn(ICONS, key)" in src



def test_a_dragged_text_is_never_cut_in_the_middle_of_an_emoji():
    # cut at 20 000 between the two halves of an emoji: the message was refused (422)
    src = (WEB / "pages" / "sessions" / "contentDrag.ts").read_text()
    assert "/[\\ud800-\\udbff]/.test(t[MAX_TEXT - 1]) ? MAX_TEXT - 1 : MAX_TEXT" in src


def _links(tmp_path: Path, script: str):
    """Run `script` (`m` = the path helpers of the Sessions page, cut out of util.ts: it has runtime imports)."""
    from test_web_logic import _run_ts
    src = (WEB / "pages" / "sessions" / "util.ts").read_text(encoding="utf-8")
    mod = tmp_path / "links.ts"
    mod.write_text("const FILE_HREF = '#mx-file='\nconst fileThumbUrl = (): string => ''\n" + src[src.index("const IMG ="):src.index("export { useCompact")].replace("export { FILE_HREF, fileHrefPath }", ""), encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    return _run_ts(run, mod, script)


def test_a_path_in_any_kind_of_code_block_is_never_linked(tmp_path):
    cases = ["~~~\n/root/a.md\n~~~", "````\n```\n/root/a.md\n```\n````", "```\n/root/a.md", "~~~\n/root/a.md\n```\n/root/b.md\n~~~",
             "text\n\n    /root/a.md\n\nmore", "text\n\n\t/root/a.md", "``a ` /root/a.md``", "- item\n  ```\n  /root/a.md\n  ```"]
    out = _links(tmp_path, f"return {json.dumps(cases)}.map((c) => m.linkifyMarkdown(c, '/root'))")
    assert out == cases


def test_a_path_outside_code_is_still_linked_around_code_blocks(tmp_path):
    cases = ["~~~\nx\n~~~\n/root/a.md", "```\nx\n```\n\n/root/a.md", "- /root/a.md", "- item\n\n      /root/a.md", "- a\n    /root/a.md",
             "para\n    /root/a.md", "`/root/a.md`", "1. x\n   - /root/a.md", "```\nx\n```\n    /root/a.md",
             "```\nx\n```\n`/root/a.md`"]
    out = _links(tmp_path, f"return {json.dumps(cases)}.map((c) => m.linkifyMarkdown(c, '/root'))")
    assert [c != o for c, o in zip(cases, out)] == [True] * len(cases)
    assert out[0].endswith("[`/root/a.md`](#mx-file=%2Froot%2Fa.md)") and out[6] == "[`/root/a.md`](#mx-file=%2Froot%2Fa.md)"


def test_a_path_whose_name_is_cut_by_a_space_or_a_parenthesis_is_not_linked(tmp_path):
    cut = ["/root/Screenshot 2026-12-21 at 10.00.png", "see /root/a (1).png now", "/root/My Report.pdf", "Saved /root/Screenshot 2026 at 10.00.png."]
    prose = ["see /root/a.md and b.txt", "/root/a.md (12 KB)", "open /root/dir and run build.sh", "in /root/dir, then 10.5.txt",
             "/root/dir (see below)", "/root/a.md. Then B.txt", "/root/dir for the report.md"]
    out = _links(tmp_path, f"""const f = (c) => m.linkifyMarkdown(c, '/root')
return [{json.dumps(cut)}.map((c) => [f(c) === c, m.mediaPaths(c, '/root'), m.artifactPaths(c, '/root')]),
        {json.dumps(prose)}.map((c) => m.findPaths(c, '/root').map((h) => h[2]))]""")
    assert out[0] == [[True, [], []]] * len(cut)
    assert out[1] == [["/root/a.md"], ["/root/a.md"], ["/root/dir"], ["/root/dir"], ["/root/dir"], ["/root/a.md"], ["/root/dir"]]


def test_a_path_with_a_parenthesis_inside_its_name_is_not_cut_into_a_link(tmp_path):
    cut = ["See /root/p/report(1).pdf", "/root/p/page(auth)/login.tsx", "/root/p/a(b)/c/d.md"]
    kept = ["/root/p/a.md(12 KB)", "(/root/p/a)", "/root/p/a(12 KB)", "/root/dir(see below). Next.md"]
    out = _links(tmp_path, f"""const f = (c) => m.linkifyMarkdown(c, '/root')
return [{json.dumps(cut)}.map((c) => [f(c) === c, m.mediaPaths(c, '/root'), m.artifactPaths(c, '/root')]),
        {json.dumps(kept)}.map((c) => m.findPaths(c, '/root').map((h) => h[2]))]""")
    assert out[0] == [[True, [], []]] * len(cut)
    assert out[1] == [["/root/p/a.md"], ["/root/p/a"], ["/root/p/a"], ["/root/dir"]]


def test_a_path_in_code_that_is_already_the_text_of_a_link_is_not_linked_again(tmp_path):
    kept = ["[`/root/c.md`](/root/c.md)", "see [`/root/c.md`](https://x.dev) ok", "[`/root/c.md`][ref]\n\n[ref]: /root/c.md",
            "[the file `/root/c.md`](/root/c.md)"]
    linked = ["`/root/c.md`", "see `/root/c.md` and [x](y)", "[a] `/root/c.md`", "[a](x) `/root/c.md`", "[a]\n`/root/c.md`](x)"]
    out = _links(tmp_path, f"return [{json.dumps(kept)}, {json.dumps(linked)}].map((l) => l.map((c) => m.linkifyMarkdown(c, '/root')))")
    # (only the target of a link to a file is rewritten, for the viewer)
    assert out[0] == [c.replace("](/root/c.md)", "](#mx-file=%2Froot%2Fc.md)") for c in kept]
    assert all("[`/root/c.md`](#mx-file=%2Froot%2Fc.md)" in o for o in out[1]), out[1]


def test_a_reference_definition_and_the_text_of_a_link_keep_their_path(tmp_path):
    cases = ["[ref]: /root/a.md", "see [x][ref]\n\n[ref]: /root/a.md \"t\"", "[see /root/a.md](https://x.dev)", "[/root/a.md][ref]",
             "[a] /root/b.md", "[a](x) /root/b.md"]
    out = _links(tmp_path, f"return {json.dumps(cases)}.map((c) => m.linkifyMarkdown(c, '/root'))")
    assert out[:4] == [cases[0], cases[1], cases[2], cases[3]]
    assert all("#mx-file=%2Froot%2Fb.md" in o for o in out[4:])


def test_the_caption_of_a_link_to_a_local_file_keeps_its_path(tmp_path):
    out = _links(tmp_path, "return m.linkifyMarkdown('[see /root/a.md](/root/a.md) then /root/b.md', '/root')")
    assert out == "[see /root/a.md](#mx-file=%2Froot%2Fa.md) then [`/root/b.md`](#mx-file=%2Froot%2Fb.md)"
def test_a_path_followed_by_a_line_number_links_the_file_and_keeps_the_text(tmp_path):
    cases = ["voir /root/ws/a.md:12:3", "voir /root/ws/a.py:42, puis", "voir /root/ws/a.md#L5-L9.", "voir /root/ws/a.md:", "`/root/ws/a.md:7`"]
    out = _links(tmp_path, f"""const c = {json.dumps(cases)}
        return [c.map((t) => m.findPaths(t, '/root').map((h) => [t.slice(h[0], h[1]), h[2]])), c.map((t) => m.linkifyMarkdown(t, '/root'))]""")
    assert out[0] == [[["/root/ws/a.md:12:3", "/root/ws/a.md"]], [["/root/ws/a.py:42", "/root/ws/a.py"]],
                      [["/root/ws/a.md#L5-L9", "/root/ws/a.md"]], [["/root/ws/a.md", "/root/ws/a.md"]],
                      [["/root/ws/a.md:7", "/root/ws/a.md"]]]
    assert out[1][0] == "voir [`/root/ws/a.md:12:3`](#mx-file=%2Froot%2Fws%2Fa.md)"
    assert out[1][1].startswith("voir [`/root/ws/a.py:42`](#mx-file=%2Froot%2Fws%2Fa.py),")
    assert out[1][4] == "[`/root/ws/a.md:7`](#mx-file=%2Froot%2Fws%2Fa.md)"
