"""Phone layout rules that live in the web sources (no browser here): typing in a session on a touch screen."""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "src"
# only the session being typed in; :focus-within of the whole box, not :focus of the text: a tap on Send moves the
# focus to the button first, the box grew back and the button moved away from under the finger (tap lost)
TYPING = r"html\[data-kbd-open\] \[data-col\]:has\(\[data-kbd-box\]:focus-within\)"  # keyboard really up (lib/mobile-viewport.ts)


def _rule(css: str, marker: str) -> str:
    """Declarations of the rule `<typing> [<marker>]` (whitespace and order of the file do not matter)."""
    m = re.search(TYPING + r"\s+\[" + marker + r"\]\s*\{([^}]*)\}", css)
    assert m, f"no typing rule for [{marker}] in globals.css"
    return m[1]


def test_typing_in_a_session_keeps_the_answer_in_sight():
    # the composer autosizes up to 12 rows: with the keyboard up (Android resizes the page) it covered the thread,
    # and held sideways its send button went below the keyboard
    css = (WEB / "styles" / "globals.css").read_text()
    m = re.search(r"html\[data-kbd\]\s+\[data-kbd-box\]:focus-within\s+\[data-kbd-cap\]\s*\{([^}]*)\}", css)
    assert m, "no cap on the focused composer in globals.css"
    cap = m[1]
    assert re.search(r"max-height:[^;]*var\(--vvh", cap)
    assert re.search(r"overflow-y:\s*auto\s*!important", cap)  # the autosize sets overflow-y inline: it must scroll
    assert re.search(r"display:\s*none", _rule(css, "data-kbd-hide"))
    short = re.search(r"@media\s*\(max-height:\s*480px\)\s*\{(.*?)\n\}", css, re.S)
    assert short and re.search(r"display:\s*none", _rule(short[1], "data-kbd-short-hide"))


def test_only_the_session_composer_and_its_headers_carry_the_typing_markers():
    composer = (WEB / "pages" / "sessions" / "Composer.tsx").read_text()
    column = (WEB / "pages" / "sessions" / "Column.tsx").read_text()
    assert "data-kbd-cap" in composer and "data-kbd-box" in composer
    assert ":focus)" not in (WEB / "styles" / "globals.css").read_text()   # no rule left on the text's own focus
    assert "data-kbd-hide" in column and "data-kbd-short-hide" in column
    others = [p for p in WEB.rglob("*.tsx") if p.name not in ("Composer.tsx", "Column.tsx")]
    assert not [p.name for p in others if "data-kbd-" in p.read_text()]  # nothing else steps aside while typing


def test_the_tasks_header_leaves_room_for_the_menu_button():
    # on a 393-412 px phone the view switch in the header pushed the Menu button (the phone's navigation) off screen
    tasks = (WEB / "pages" / "tasks" / "index.tsx").read_text()
    out = re.search(r"max-\[(\d+)px\]:hidden\">\{viewSwitch\}", tasks)
    back = re.search(r"min-\[(\d+)px\]:hidden\">\{viewSwitch\}", tasks)
    assert out and back and int(out[1]) + 1 == int(back[1])  # in the header or below it, never both nor neither
    assert int(back[1]) >= 480


def test_the_tasks_open_as_a_list_on_a_phone():
    # the board shows one column at a time on a phone: the list is the default there, a view picked by hand is kept
    tasks = (WEB / "pages" / "tasks" / "index.tsx").read_text()
    assert "view: isCompact() ? 'list' : 'board'," in tasks
    assert "{ ...def, ...JSON.parse(localStorage.getItem(PREFS_KEY)" in tasks


def test_a_session_header_on_a_phone_leaves_room_to_read():
    # the tabs stayed while typing, and held sideways only ~90 px were left to read; the open sessions are behind the
    # tabs button of every session's header (phone.tsx), only Zones shows a row under it: where you are (dots)
    src = (WEB / "pages" / "sessions" / "index.tsx").read_text()
    assert "<MobileTabsSlot.Provider value={tabs ? null : <PagerDots" in src
    column = (WEB / "pages" / "sessions" / "Column.tsx").read_text()
    assert '<div data-kbd-hide="" data-tabs="">{tabs}</div>' in column
    css = (WEB / "styles" / "globals.css").read_text()
    assert re.search(
        r"@media \(orientation: landscape\) and \(max-height: 500px\) and \(pointer: coarse\) \{\s*"
        r"\[data-col\] \[data-kbd-hide\]:not\(\[data-tabs\]\) \{\s*display: none;",
        css,
    )  # the place rows go, the tabs stay (switching session with several open)


def test_the_send_button_wraps_under_the_tools_instead_of_leaving_the_screen():
    # an agent conversation has model, gauge, new chat, call, Stop, microphone and Send: wider than a 412 px phone, the
    # right group shrank to nothing and Send was cut by the right edge; the bar wraps so every button stays in sight
    src = (WEB / "features" / "composer" / "MessageBox.tsx").read_text()
    # (relative: the recorder row of the microphone covers this bar only while recording)
    assert '<div className="@container relative flex min-w-0 flex-wrap items-center gap-1 rounded-b-[inherit] px-1.5 pb-1.5">' in src
    assert '<div className="ml-auto flex min-w-0 items-center gap-1.5 max-md:@max-md:gap-1">' in src


def test_a_diff_keeps_its_line_numbers_and_hunk_heads_in_sight_when_scrolled_sideways():
    src = (WEB / "features" / "code" / "DiffRows.tsx").read_text()
    gutter = re.search(r'className="([^"]*)" data-testid="diff-gutter"', src)
    assert gutter and {"sticky", "left-0", "bg-popover"} <= set(gutter[1].split())  # opaque: the code passes under it
    assert '<span className="sticky left-0 inline-block px-3">{r.text}</span>' in src  # a full-width block never sticks


def test_show_more_is_big_enough_to_tap():
    # "Show more" in the notifications was a 50x16 px target on a phone: a bigger tap area on touch screens only
    feed = (WEB / "features" / "feed" / "FeedItems.tsx").read_text()
    more = re.search(r'<button[^>]*onClick=\{\(\) => setMore\(!more\)\}[^>]*className="([^"]*)"', feed)
    assert more and "pointer-coarse:before:absolute" in more[1] and "relative" in more[1].split()


def test_a_tap_in_a_context_menu_opened_by_a_long_press_reaches_its_item():
    # the menu is portaled but React touch events still bubble to the row: the row's long press saw the touchend of
    # the tap on an item and called preventDefault, so no click and the item never ran
    menu = (WEB / "components" / "ui" / "context-menu.tsx").read_text()
    for ev in ("onTouchStart", "onTouchMove", "onTouchEnd", "onTouchCancel"):
        assert f"{ev}={{stop}}" in menu, ev


def test_the_eye_of_a_multiline_secret_is_big_enough_to_tap():
    # a key pasted on several lines turns the field into a textarea: its show/hide button kept h-9 (44x36 px) on touch
    src = (WEB / "components" / "ui" / "secret-input.tsx").read_text()
    multi = re.search(r"multi \? '([^']*)'", src)
    assert multi and "pointer-coarse:h-11" in multi[1].split()


def test_retry_of_a_part_that_failed_is_big_enough_to_tap():
    # the inline "This part could not be shown" line offered Retry in a 43x20 px button on phones and tablets
    src = (WEB / "components" / "ui" / "error-boundary.tsx").read_text()
    inline = src[src.index('data-testid="part-error"'):]
    button = re.search(r'<button[^>]*className="([^"]*)"', inline)
    assert button and "pointer-coarse:min-h-10" in button[1].split()


def test_a_sheet_that_refuses_to_close_springs_back_after_a_swipe():
    # a dialog busy saving ignores the close: the sheet stayed where the finger left it, nearly off the screen
    src = (WEB / "components" / "ui" / "sheet-drag.ts").read_text()
    after = src[src.index("dismiss.current()"):]
    after = after[:after.index("} else set(0, true)")]
    assert "setTimeout" in after and "data-state" in after and "set(0, true)" in after


def test_the_apps_panel_on_touch_opens_the_search_and_never_the_keyboard():
    # the tab bar replaced the menu drawer and its "Search…": the Apps panel gives the way to the search of everything,
    # closing itself first (the palette never showed behind a closing dialog); its own field takes no focus on touch
    # (the keyboard came up over the apps)
    src = (WEB / "components" / "shell" / "AppsPanel.tsx").read_text()
    assert re.search(r"setOpen\(false\)\s*openPalette\(\)", src)
    assert 'data-tour="palette"' in src
    assert "onOpenAutoFocus={(e) => touch && e.preventDefault()}" in src and "autoFocus={!touch}" in src


def test_the_touch_tab_bar_is_the_menu():
    shell = WEB / "components" / "shell"
    bar = (shell / "TouchTabBar.tsx").read_text()
    for tab in ("tab-jarvis", "tab-sessions", "tab-agents", "tab-apps"):
        assert f'testid="{tab}"' in bar, tab
    assert 'data-testid="touch-tabbar"' in bar and "data-shell={shell || undefined}" in bar
    # the shell's bar under the page, and one in the session layer that covers the shell
    assert "{touch && <TouchTabBar shell />}" in (shell / "AppShell.tsx").read_text()
    assert "<TouchTabBar />" in (WEB / "pages" / "sessions" / "index.tsx").read_text()
    # the drawer holds only the page's list: no menu level left
    nav = (shell / "TouchNav.tsx").read_text()
    assert "<Sidebar" not in nav and "'app'" not in nav
    assert "drawer" not in (shell / "Sidebar.tsx").read_text().split("export const Sidebar")[1].split("\n")[0]
    # what the menu had is in the Apps panel: install, the status block (the dot on the Apps tab points to it), the
    # counters of the sidebar's rows; a page opened from inside it (a status link, Help -> Docs) closes it
    apps = (shell / "AppsPanel.tsx").read_text()
    assert "installApp()" in apps and "<StatusBlock" in apps and "<UpdateIndicator" in apps
    assert "<HomeNavExtra" in apps and "<TeamNavExtra" in apps and "<AgentsNavExtra" in apps
    assert "React.useEffect(() => setOpen(false), [pathname, setOpen])" in apps


def test_the_touch_tab_bar_gives_way_to_the_keyboard_and_the_session_layer():
    css = (WEB / "styles" / "globals.css").read_text()
    # its height, read by the toasts and the guide's card, only while it shows
    assert re.search(r"html\[data-compact\]:not\(\[data-kbd-open\]\)\s*\{[^}]*--mx-tabbar-h:", css)
    assert re.search(r"html\[data-kbd-open\][^{]*\.mx-tabbar[^{]*\{[^}]*display:\s*none", css)
    assert re.search(r"html:has\(\[data-testid='touch-session'\]\)[^{]*\.mx-tabbar\[data-shell\][^{]*\{[^}]*display:\s*none", css)
    assert "var(--mx-tabbar-h, 0px)" in (WEB / "components" / "ui" / "toast.tsx").read_text()
    assert "var(--mx-tabbar-h, 0px)" in (WEB / "guide" / "Guide.tsx").read_text()



def test_the_effort_levels_are_big_enough_to_tap():
    # max-md: missed tablets: the effort buttons of the model menu were 36 px high at 820 px on touch
    src = (WEB / "pages" / "sessions" / "Widgets.tsx").read_text()
    row = src[src.index("function EffortRow"):]
    cls = re.search(r"'(h-7 [^']*)'", row)
    assert cls and "pointer-coarse:h-10" in cls[1].split()


def test_the_side_question_buttons_are_big_enough_to_tap():
    # Copy and Close of the side question panel were 28x28 px on phones and tablets
    src = (WEB / "pages" / "sessions" / "Aside.tsx").read_text()
    for label in ("t('common.copy')", "t('aside.close')"):
        part = src[src.index(f"aria-label={{{label}}}"):]
        cls = re.search(r'className="([^"]*)"', part)
        assert cls and "pointer-coarse:size-10" in cls[1].split(), label


def test_a_pull_request_on_a_phone_never_scrolls_sideways():
    # a long branch (dependabot/…) or check name widened the pane: the GitHub link of the check went off the screen
    src = (WEB / "features" / "code" / "PrPane.tsx").read_text()
    head = src[src.index("<GitBranch"):]
    assert re.match(r'<GitBranch[^>]*/><span className="min-w-0 truncate"><Sensitive>\{`\$\{pr\.head\}', head)
    checks = src[src.index("function Checks"):]
    assert '<span className="min-w-0 truncate"><Sensitive>{c.name}</Sensitive></span>' in checks
    link = re.search(r'<a href=\{c\.url\}[^>]*className="([^"]*)"', checks)
    assert link and "shrink-0" in link[1].split()


def test_a_file_and_the_link_of_a_check_are_big_enough_to_tap():
    src = (WEB / "features" / "code" / "PrPane.tsx").read_text()
    row = re.search(r'onClick=\{\(\) => onFile\(f\)\} className="([^"]*)"', src)
    assert row and "pointer-coarse:min-h-10" in row[1].split()
    link = re.search(r'<a href=\{c\.url\}[^>]*className="([^"]*)"', src)
    assert link and "pointer-coarse:size-10" in link[1].split()


def test_the_links_of_a_cut_turn_are_big_enough_to_tap():
    src = (WEB / "pages" / "sessions" / "Cut.tsx").read_text()
    usage = re.search(r'<a href=\{url\}[^>]*className="([^"]*)"', src)
    assert usage and "pointer-coarse:h-10" in usage[1].split()
    details = re.search(r'aria-expanded=\{open\}\s+onClick=\{\(\) => setOpen\(\(o\) => !o\)\}\s+className="([^"]*)"', src)
    assert details and "pointer-coarse:h-10" in details[1].split()


def test_the_name_of_a_source_keeps_room_next_to_its_buttons():
    src = (WEB / "features" / "infra" / "Servers.tsx").read_text()
    block = re.search(r'<div className="([^"]*)">\s*<span className="truncate text-\[13px\] font-medium">\{title\}', src)
    assert block and "basis-40" in block[1].split()


def test_the_tabs_of_infra_are_big_enough_to_tap():
    src = (WEB / "features" / "infra" / "InfraPage.tsx").read_text()
    tab = re.search(r"'(-mb-px flex h-10 [^']*)'", src)
    assert tab and "pointer-coarse:h-11" in tab[1].split()


def test_the_path_of_a_memory_file_takes_the_width_of_the_table():
    src = (WEB / "pages" / "settings" / "sections" / "Memory.tsx").read_text()
    cell = re.search(r'<td className="([^"]*)" title=\{mask\(f\.path, 12\)\}>', src)
    assert cell and "w-full" in cell[1].split()


def test_the_links_under_a_git_block_are_big_enough_to_tap():
    src = (WEB / "features" / "git" / "GitBlock.tsx").read_text()
    code = re.search(r'<button type="button" className="([^"]*)" onClick=\{\(\) => setShowCode\(true\)\}', src)
    page = re.search(r'<Link to=\{`/git\?repo=[^`]*`\} className="([^"]*)"', src)
    github = re.search(r'<a href=\{repo\.url\}[^>]*className="([^"]*)"', src)
    for m in (code, page, github):
        assert m and "pointer-coarse:min-h-10" in m[1].split()
    assert "pointer-coarse:min-w-10" in github[1].split()


def test_the_error_of_a_browser_exit_breaks_inside_the_card():
    src = (WEB / "features" / "browser" / "Exits.tsx").read_text()
    err = re.search(r"exit\.state === 'down' && <span className=\"([^\"]*)\">· \{exit\.error\}", src)
    assert err and {"min-w-0", "[overflow-wrap:anywhere]"} <= set(err[1].split())


def test_the_name_of_a_browser_profile_takes_the_width_of_a_phone():
    src = (WEB / "features" / "browser" / "ProfilePage.tsx").read_text()
    field = re.search(r'className="([^"]*)"\s+data-testid="browser-profile-name"', src)
    assert field and {"w-full", "sm:w-56", "pointer-coarse:h-10"} <= set(field[1].split()) and "w-56" not in field[1].split()


def test_the_links_of_the_browser_settings_are_big_enough_to_tap():
    browser = WEB / "features" / "browser"
    settings = (browser / "BrowserSettings.tsx").read_text()
    add = re.search(r"function AddRow[^\n]*\n  const cls = '([^']*)'", settings)
    back = re.search(r'<Link to=\{BROWSER_SETTINGS\} className="([^"]*)"', settings)
    more = re.search(r'<button type="button" className="([^"]*)" onClick=\{\(\) => setMore\(!more\)\}',
                     (browser / "BrowserFeature.tsx").read_text())
    ts = re.findall(r'<button type="button" className="([^"]*)" onClick=\{\(\) => (?:setAdvanced\(true\)|set\.mutate\(\{ id: exit\.id, action: \'logout\' \}\))\}',
                    (browser / "Exits.tsx").read_text())
    assert add and back and more and len(ts) == 2
    for cls in (add[1], back[1], more[1], *ts):
        assert "pointer-coarse:min-h-10" in cls.split()


def test_a_confirmation_with_a_long_name_stays_on_the_screen():
    src = (WEB / "components" / "ui" / "alert-dialog.tsx").read_text()
    content = re.search(r"'mx-glass fixed z-50 grid ([^']*)'", src)
    title = re.search(r"<AD\.Title className=\{cn\('([^']*)'", src)
    assert content and "grid-cols-[minmax(0,1fr)]" in content[1].split()
    assert title and "[overflow-wrap:anywhere]" in title[1].split()


def test_the_audio_player_with_a_long_name_stays_on_the_screen():
    src = (WEB / "features" / "files" / "MediaPlayer.tsx").read_text()
    root = re.search(r"cn\('(relative grid w-full max-w-lg [^']*)', className\)\} tabIndex=\{0\}", src)
    assert root and "grid-cols-[minmax(0,1fr)]" in root[1].split()


def test_a_settings_card_with_a_long_title_stays_on_the_screen():
    src = (WEB / "pages" / "settings" / "sections" / "ui.tsx").read_text()
    head = re.search(r'<div className="([^"]*)">\s*\{title && <h3 className=\{cn\(\'([^\']*)\'', src)
    assert head and {"min-w-0", "grid-cols-[minmax(0,1fr)]"} <= set(head[1].split())
    assert "[overflow-wrap:anywhere]" in head[2].split()


def test_the_browser_panel_with_a_long_profile_name_stays_on_the_screen():
    src = (WEB / "features" / "browser" / "BrowserPanel.tsx").read_text()
    root = re.search(r'<div className="([^"]*)" data-testid="browser-panel">', src)
    assert root and "grid-cols-[minmax(0,1fr)]" in root[1].split()
    line = re.search(r"<p className=\"([^\"]*)\">\{t\('browser\.panel\.projectProfile'", src)
    assert line and "break-words" in line[1].split()


def test_the_profile_settings_link_of_the_browser_panel_is_big_enough_to_touch():
    src = (WEB / "features" / "browser" / "BrowserPanel.tsx").read_text()
    link = re.search(r'<Link to=\{`/settings/browser\?[^`]*`\} className="([^"]*)">', src)
    assert link and {"pointer-coarse:inline-flex", "pointer-coarse:min-h-10"} <= set(link[1].split())


def test_a_long_claude_sign_in_error_stays_inside_the_card():
    src = (WEB / "features" / "claude" / "ClaudeConnect.tsx").read_text()
    root = re.search(r'<div className="([^"]*)">\s*<Callout\s+tone=\{s\.auth\.ok', src)
    assert root and "grid-cols-[minmax(0,1fr)]" in root[1].split()
    detail = re.search(r'\{s\.auth\.detail && \(\s*<span className="([^"]*)">', src)
    assert detail and "[overflow-wrap:anywhere]" in detail[1].split()


def test_the_mail_folder_and_mailbox_menus_are_visible_and_big_enough_to_tap():
    src = (WEB / "features" / "mail" / "MailPage.tsx").read_text()
    for label in ("mail.folder.menu", "mail.accountMenu"):
        cls = re.search(r'className="([^"]*)"\s*aria-label=\{t\(\'' + re.escape(label) + r"'\)\}", src)
        assert cls and "pointer-coarse:size-10" in cls[1].split(), label
        assert "hidden" not in cls[1].split() or "pointer-coarse:flex" in cls[1].split(), label


def test_the_voice_call_status_button_is_big_enough_to_touch():
    src = (WEB / "features" / "voice" / "VoiceCall.tsx").read_text()
    cls = re.search(r'onClick=\{\(\) => voice\.current\?\.interrupt\(\)\}\s*className="([^"]*)"', src)
    assert cls and "pointer-coarse:h-10" in cls[1].split()


def test_the_linked_resources_of_an_infra_detail_are_big_enough_to_tap():
    src = (WEB / "features" / "infra" / "ResourceDetail.tsx").read_text()
    cls = re.search(r'onClick=\{\(\) => onOpen\(l\.id\)\} className="([^"]*)"', src)
    assert cls and "pointer-coarse:min-h-10" in cls[1].split()


def test_the_controls_of_the_pdf_and_html_viewers_are_big_enough_to_tap():
    for name in ("viewers.tsx", "rich.tsx"):
        src = (WEB / "features" / "files" / name).read_text()
        assert "h-7" in src and "pointer-coarse:h-9" not in src
        assert "pointer-coarse:h-10" in src


def test_the_role_protection_line_and_new_group_link_of_an_agent_are_big_enough_to_tap():
    src = (WEB / "features" / "agents" / "AgentPage.tsx").read_text()
    for testid in ("agent-sandbox-line", "agent-new-group", "agent-role"):
        cls = re.search(r"className=(?:\{cn\()?['\"]([^'\"]*)['\"][^\n]*\n(?:[^\n]*\n)?\s*data-testid=\"" + testid + '"', src)
        assert cls and "pointer-coarse:min-h-10" in cls[1].split(), testid


def test_a_dictation_arriving_during_a_team_edit_does_not_replace_the_edited_text():
    src = (WEB / "features" / "team" / "Chat.tsx").read_text(encoding="utf-8")
    m = re.search(r"const onDraft = \(e: Event\) => \{(.*?)\n    \}\n", src, re.S)
    assert m
    body = m.group(1)
    assert body.index("editingNow.current") < body.index("setText(")


def test_signing_out_and_deleting_a_session_forget_the_side_questions():
    # the side questions persist in sessionStorage `mx-asides`; drafts.ts cleared the drafts but left them for the next user
    drafts = (WEB / "lib" / "drafts.ts").read_text()
    aside = (WEB / "pages" / "sessions" / "Aside.tsx").read_text()
    assert "sessionStorage.removeItem('mx-asides')" in drafts
    assert re.search(r"export function forgetAllDrafts\(\)[\s\S]*?forgetAside\(\)", drafts)
    assert re.search(r"export function forgetDraft\(key: string\)[\s\S]*?forgetAside\(key\)", drafts)
    assert "ASIDE_FORGET_EVENT" in aside


def test_the_chips_of_empty_task_projects_are_big_enough_to_tap():
    # the chips of projects without a task were 32 px high on a phone, under the 40 px of the other buttons
    overview = (WEB / "features" / "tasks" / "Overview.tsx").read_text()
    chip = re.search(r'<button[^>]*onClick=\{\(\) => onPick\(p\.id\)\}[^>]*className="([^"]*)"', overview)
    assert chip and "pointer-coarse:h-10" in chip[1].split()


def test_the_tasks_footer_hint_has_a_touch_text_without_ctrl_click():
    src = (WEB / "pages" / "tasks" / "index.tsx").read_text()
    assert re.search(r'className="pointer-coarse:hidden">\{t\(\'tasks\.footerHint\'\)\}', src)
    assert re.search(r'className="hidden pointer-coarse:inline">\{t\(\'tasks\.footerHintTouch\'\)\}', src)
    for lang in ("en", "fr"):
        touch = re.search(r"'tasks\.footerHintTouch': '((?:[^'\\]|\\.)*)'", (WEB / "i18n" / f"{lang}.ts").read_text())
        assert touch and "Ctrl" not in touch[1], lang


def test_settings_opens_on_the_list_of_its_sections_on_a_phone():
    routes = (WEB / "routes.tsx").read_text()
    assert "path: 'settings/:section?'" in routes and "path: 'settings', element: <Navigate" not in routes
    src = (WEB / "pages" / "settings" / "index.tsx").read_text()
    assert 'return mobile ? <SettingsList /> : <Navigate to="/settings/general" replace />' in src
    lst = src[src.index("function SettingsList"):src.index("function SettingsPage")]
    assert re.search(r"SETTINGS_GROUPS(\.filter\(.*?\))?\.map", lst) and "min-h-12" in lst, "every section, grouped, big enough to tap"


def test_files_on_a_phone_is_the_folder_until_a_file_is_open():
    # a phone landed on an empty viewer ("pick a file on the left") with the folder behind the drawer (#151)
    src = (WEB / "pages" / "files" / "index.tsx").read_text()
    assert "const inline = mobile && !file" in src and "inline={inline}" in src and "{!inline && (" in src
    page_list = (WEB / "components" / "shell" / "PageList.tsx").read_text()
    assert "if (here && panel === 'list') useTouchNav.getState().setPanel(null)" in page_list


def test_the_agent_limits_ignore_a_number_that_overflows_once_scaled():
    # 1e308 * 60 (minutes -> seconds) is Infinity: JSON.stringify sends null for it
    src = (WEB / "features" / "agents" / "parts.tsx").read_text(encoding="utf-8")
    assert re.search(r"if \(Number\.isFinite\(v\)\) onChange\(\{ \.\.\.value, \[k\]: v \}\)", src)


def test_the_inline_page_list_keeps_its_filter_and_tools():
    # on a phone with nothing open, the list is the page: its ListHead (filter, view, sort, hidden files) must be there
    src = (WEB / "components" / "shell" / "PageList.tsx").read_text()
    inline = src[src.index("  if (here) {"):src.index("  if (!slot) return null")]
    assert "<ListHead" in inline and "search={search}" in inline and "{actions}" in inline


def test_the_key_checks_of_an_agent_are_big_enough_to_tap():
    src = (WEB / "features" / "agents" / "parts.tsx").read_text()
    row = re.search(r'<label key=\{n\} className="([^"]*)"', src)
    assert row and "pointer-coarse:min-h-10" in row[1].split()


def test_an_inline_edit_diff_wraps_its_lines_on_a_phone():
    # at 360 px about 34 characters of a diff line fit: every edit had to be scrolled sideways to be read
    src = (WEB / "pages" / "sessions" / "Items.tsx").read_text()
    view = src[src.index("export function DiffView"):src.index("function ToolOutput")]
    row = re.search(r"'flex min-w-max px-2([^']*)'", view)
    assert row and "max-md:min-w-0" in row[1].split()
    text = re.search(r'<span className="whitespace-pre ([^"]*)">\{l\.s', view)
    assert text and {"max-md:whitespace-pre-wrap", "max-md:[overflow-wrap:anywhere]"} <= set(text[1].split())


def test_the_quote_button_is_big_enough_to_tap():
    src = (WEB / "pages" / "sessions" / "Quote.tsx").read_text()
    rows = re.findall(r"'(h-8 [^']*)'", src)                   # Quote, and Send to a session / New session with it
    assert len(rows) == 2 and all("pointer-coarse:h-10" in r.split() for r in rows)
    assert "window.innerHeight - 56" in src and "window.innerHeight - m" in src   # kept whole on screen


def test_the_open_url_link_of_the_infra_list_is_big_enough_to_tap():
    src = (WEB / "features" / "infra" / "ResourceList.tsx").read_text()
    link = re.search(r'target="_blank".{0,200}?className="([^"]*)"', src, re.S)
    assert link and "pointer-coarse:size-10" in link[1].split()


def test_a_notification_source_keeps_its_name_readable_on_a_phone():
    # at 360 px the 11 rem rule select left ~35 px to the name ("Cr…", "Sig…"): the name column needs a basis so
    # the row wraps the select under it instead of cutting the name
    src = (WEB / "features" / "feed" / "FeedSettings.tsx").read_text()
    start = src.index('data-testid="feed-source"')
    end = src.find("\nfunction ", start)
    row = src[start:end if end >= 0 else None]  # SourceRow only (the last function of the file)
    col = re.search(r'<div className="([^"]*)">', row)
    assert col and {"flex-1", "basis-40"} <= set(col[1].split())
    assert 'className="w-44"' in row  # wider than what is left next to a 10 rem name column on a phone


def test_the_memory_files_list_shows_whole_paths_on_a_phone():
    # every path starts with projects/<name>/topics/: cut to one line at 360 px, all the rows read the same and the
    # title holding the full path is not reachable on a touch screen
    src = (WEB / "pages" / "settings" / "sections" / "Memory.tsx").read_text()
    cell = re.search(r'<td className="([^"]*)" title=\{mask\(f\.path', src)
    assert cell and {"max-md:whitespace-normal", "max-md:[overflow-wrap:anywhere]"} <= set(cell[1].split())


def test_copy_bar_merge_button_is_capped_so_the_menu_stays_on_screen():
    # "Merge into <base>" with a long base (release/2026.11-payments-hotfix) was 324 px in a shrink-0 block: on a
    # phone the bar overflowed, the ⋯ menu (Update, Discard) went off screen and the branch fell to 0 px
    src = (WEB / "features" / "code" / "CopyBar.tsx").read_text()
    m = re.search(r'<Button [^\n]*?className="([^"]*)"[^\n]*data-testid="copy-merge">\s*<GitMerge />\s*<span className="([^"]*)">', src)
    assert m, "the merge button's label is not in its own span"
    assert re.search(r"\bmax-w-\d+\b", m[1]) and "truncate" in m[2].split() and "min-w-0" in m[2].split()
    branch = re.search(r'<span className="inline-flex ([^"]*) items-center gap-1 font-mono text-\[11px\]">\s*<GitBranch', src)
    assert branch and re.search(r"\bmin-w-(?!0\b)\d+\b", branch[1]), "the copy's branch can shrink to nothing"


def test_the_ask_harness_links_of_themes_and_appearance_are_big_enough_to_tap():
    for name, key in (("Themes.tsx", "appearance.cssVerifyPrompt"), ("Appearance.tsx", "appearance.askPrompt")):
        src = (WEB / "pages" / "settings" / "sections" / name).read_text(encoding="utf-8")
        m = re.search(r'className="([^"]*)"', src[src.index(key):])            # the button that asks Harness
        assert m and "pointer-coarse:min-h-10" in m[1].split(), name


def test_the_community_tabs_stay_on_one_line_on_a_phone():
    # Extensions, Themes, Skills with their counts took ~289 px of the 286 a 360 px phone leaves: Skills wrapped
    src = (WEB / "pages" / "settings" / "sections" / "Community.tsx").read_text(encoding="utf-8")
    seg = src[src.index("<Segmented<Tab>"):]
    seg = seg[:seg.index("/>")]
    assert 'className="max-md:[&>button]:px-2"' in seg


def test_a_long_dns_record_wraps_inside_the_domain_details():
    # a DKIM / DMARC TXT record in mono had no break point: the grid of records grew to its full length
    # and the page scrolled sideways on a phone (main 864 px wide at 360)
    src = (WEB / "features" / "infra" / "ResourceDetail.tsx").read_text()
    m = re.search(r'<span className="([^"]*)">\s*\{d\.records\.slice', src)
    assert m, "the list of DNS records moved"
    cls = m[1].split()
    assert "grid-cols-[minmax(0,1fr)]" in cls and "[overflow-wrap:anywhere]" in cls


def test_the_url_of_a_site_is_cut_inside_the_details_card():
    # the list of URLs had an auto column: its truncate never shortened a long URL, the card overflowed
    src = (WEB / "features" / "infra" / "ResourceDetail.tsx").read_text()
    m = re.search(r'<ul className="([^"]*)">\s*\{urls\.map', src)
    assert m and {"min-w-0", "grid-cols-[minmax(0,1fr)]"} <= set(m[1].split())


def test_the_linked_resources_stay_inside_their_card():
    # same cause: the "Linked to" button was 366 px wide in a 326 px card at 360 px
    src = (WEB / "features" / "infra" / "ResourceDetail.tsx").read_text()
    m = re.search(r'<ul className="([^"]*)">\s*\{links\.map', src)
    assert m and {"min-w-0", "grid-cols-[minmax(0,1fr)]"} <= set(m[1].split())
    btn = re.search(r'onClick=\{\(\) => onOpen\(l\.id\)\} className="([^"]*)"', src)
    assert btn and "min-w-0" in btn[1].split()


def test_the_domains_tab_keeps_its_title_on_a_phone():
    # "Add a domain" kept its label on a phone and squeezed the h1 of the Domains tab to nothing; the header's one
    # New button (named after the tab: "New domain") keeps only its icon there
    src = (WEB / "features" / "infra" / "InfraPage.tsx").read_text()
    assert re.search(r'data-testid="infra-new"[^>]*>\s*<Plus /> <span className="max-\[429px\]:sr-only">', src)


def test_the_file_viewer_header_keeps_room_for_the_file_name_on_a_phone():
    # Preview/Source, Previous/Next, the menu and Close were six 40 px buttons: at 360 px the name kept 42 px ("wid…")
    src = (WEB / "features" / "files" / "Viewer.tsx").read_text(encoding="utf-8")
    pane = src[src.index("function ViewerPane("):src.index("function useWarmKind(")]
    head = pane[pane.index('data-testid="viewer-name"'):pane.index("<DialogPrimitive.Close")]
    seg = head.index("<Segmented")
    assert 'className="contents max-sm:hidden"' in head[head.rindex("<span", 0, seg):seg]   # not in the phone header
    item = head[head.index('data-testid="viewer-more-view"') - 200:head.index('data-testid="viewer-more-view"')]
    assert 'className="sm:hidden"' in item and "setView(" in item                          # in the ⋯ menu instead


def test_the_telegram_reply_select_of_the_voice_settings_shows_its_whole_option():
    # w-56 (224 px) cut "After a voice note of mine" on a 360 px phone: it grows to its text, within the row
    src = (WEB / "pages" / "settings" / "sections" / "Voice.tsx").read_text(encoding="utf-8")
    cls = re.search(r'id="mx-voice-tg"\s*className="([^"]*)"', src)
    assert cls and {"w-auto", "min-w-56", "max-w-full"} <= set(cls[1].split()) and "w-56" not in cls[1].split()


def test_the_call_button_is_big_enough_to_tap_on_a_phone():
    # under sm only its icon stays (26 px wide, next to Hang up): wide enough to tap on touch
    src = (WEB / "features" / "voice" / "VoiceCall.tsx").read_text(encoding="utf-8")
    cls = re.search(r'className="([^"]*pointer-coarse:h-10[^"]*)"\s*aria-label=\{phase === \'speaking\'', src)
    assert cls and {"pointer-coarse:min-w-10", "pointer-coarse:justify-center"} <= set(cls[1].split())


def test_the_embedded_artifact_buttons_are_big_enough_to_tap():
    # "claude.ai" and "Open" were 20 px high on a phone
    src = (WEB / "pages" / "sessions" / "ArtifactEmbed.tsx").read_text(encoding="utf-8")
    cls = re.findall(r"(?:className=|cn\()[\"']([^\"']*px-1\.5 py-0\.5[^\"']*)", src)
    assert len(cls) == 2 and all({"pointer-coarse:h-9", "pointer-coarse:px-2.5"} <= set(c.split()) for c in cls)


def test_the_buttons_of_a_diagram_are_big_enough_to_tap():
    src = (WEB / "components" / "ui" / "diagram.tsx").read_text()
    sized = re.findall(r"'?\"?[^'\"\n]*\bsize-7\b[^'\"\n]*", src)
    assert len(sized) >= 3
    for cls in sized:
        assert "max-md:size-10" in cls.split() and "pointer-coarse:size-10" in cls.split(), cls


def test_the_show_diagram_button_stays_clear_of_the_copy_button_on_touch():
    src = (WEB / "components" / "ui" / "diagram.tsx").read_text()
    # Copy is 40 px wide (right-1.5) on a phone: whatever sits beside it starts at least 46 px from the right edge
    rights = [int(n) for n in re.findall(r"\babsolute top-1(?:\.5)? right-(\d+)(?![\d.])", src)]
    assert len(rights) == 3
    assert all(n * 4 >= 46 for n in rights), rights


def test_a_wide_diagram_keeps_a_readable_width_and_scrolls_in_its_own_box():
    src = (WEB / "components" / "ui" / "diagram.tsx").read_text()
    box = re.search(r'className="(mx-diagram[^"]*)"', src)
    classes = box[1].split()
    # the drawing never shrinks under a width taken from its own size, the box scrolls; centered by margins (a flex
    # justify-center would cut the left of a drawing wider than the box, out of the scroll's reach)
    assert "overflow-x-auto" in classes and "[&_svg]:min-w-(--mx-min)" in classes
    assert "justify-center" not in classes and "[&_svg]:mx-auto" in classes
    assert "'--mx-min'" in src and "0.4" in src


def test_the_tag_of_a_commit_stays_in_sight_beside_its_branches_on_a_phone():
    src = (WEB / "features" / "git" / "GitGraph.tsx").read_text()
    tag = re.search(r"if \(r\.kind === 'tag'\)\s*return \(\s*<span [^>]*className=\{cn\(([^\n]*)\)\}", src)
    # first in its box (a phone clips what does not fit, from the end), and allowed to shrink like the branches
    assert tag and "max-sm:order-first" in tag[1] and "fit(r.name)" in tag[1] and "'shrink-0" not in tag[1]


def test_the_sha_link_of_a_commit_row_is_big_enough_to_tap_where_it_shows():
    src = (WEB / "features" / "git" / "GitGraph.tsx").read_text()
    link = re.search(r"className=\{cn\(idCls, ([^\n]*)\)\}\s*data-testid=\"git-sha-link\"", src)
    assert link and "pointer-coarse:min-h-10" in link[1]
    # a tall link must be a flex box, and only at the width where the id shows (idCls hides it below)
    assert "md:pointer-coarse:inline-flex" in link[1] and "sm:pointer-coarse:inline-flex" in link[1]


def _read(*p: str) -> str:
    return WEB.joinpath(*p).read_text(encoding="utf-8")


def test_a_webhook_call_detail_cannot_widen_its_dialog():
    # a grid with an implicit auto column grows with a long unbroken text (an URL, base64): the content then went
    # past the dialog with no scrollbar
    src = _read("features", "webhooks", "WebhooksSettings.tsx")
    i = src.index("webhooks.field.summary")
    box = re.findall(r'<div className="([^"]*\bgrid\b[^"]*)">\s*<dl ', src[:i])[-1].split()
    assert "min-w-0" in box and "grid-cols-[minmax(0,1fr)]" in box
    err = re.search(r'\{c\.error && <Callout[^>]*className="([^"]*)"', src)
    assert err and "[overflow-wrap:anywhere]" in err[1].split()      # a long error breaks instead of widening


def test_a_combobox_list_in_the_phone_sheet_has_one_scroll_area():
    # the sheet is 72 % of the visible height: a fixed max-h-64 list inside it made two nested scroll areas
    css = _read("styles", "globals.css")
    m = re.search(r"html\[data-compact\]\s+\.mx-sheet\s+\.mx-combo-list\s*\{([^}]*)\}", css)
    assert m and re.search(r"max-height:[^;]*var\(--vvh[^;]*0\.72", m[1])
    assert "mx-combo-list" in _read("components", "ui", "combobox.tsx")
    assert "max-h-64" in _read("components", "ui", "combobox.tsx")      # the desktop look stays


def test_a_long_account_name_stays_inside_the_accounts_menu():
    src = _read("features", "accounts", "AccountsPage.tsx")
    ul = re.search(r'<ul className="([^"]*)">\s*\{TABS\.map', src)
    assert ul and "grid-cols-[minmax(0,1fr)]" in ul[1].split()


def test_the_feedback_dialog_gives_the_focus_back_to_the_visible_help_button():
    # it opens from a Help menu entry that is unmounted when the dialog closes: Radix's default left the focus on body
    src = _read("components", "shell", "FeedbackDialog.tsx")
    assert re.search(r"<DialogContent[^>]*onCloseAutoFocus=\{backToHelp\}", src)
    fn = src[src.index("function backToHelp"):]
    fn = fn[: fn.index("\n}\n")]
    assert 'data-testid="help-menu"' in fn and "getClientRects" in fn and "preventDefault" in fn and ".focus()" in fn


def test_the_settings_tabs_centre_the_active_one_again_when_they_change_width():
    # in Portuguese the tabs get wider after the first paint (dictionary, font): the active one stayed off screen
    src = _read("pages", "settings", "index.tsx")
    i = src.index("new ResizeObserver(")
    eff = src[src.rindex("React.useEffect", 0, i): src.index("\n  }, [", i)]
    assert "[data-active]" in eff and "scrollTo" in eff
    assert "pointerdown" in eff and "wheel" in eff and "touchstart" in eff      # a hand on the strip is left alone
    assert "behavior" not in eff                                                # instant: no smooth scroll to chase


def test_the_notifications_page_links_to_its_settings_on_a_phone():
    src = _read("pages", "feed", "index.tsx")
    gear = re.search(r"<Button[^\n]*navigate\('/settings/feed'\)[^\n]*>", src)
    assert gear and "hidden" not in gear[0]


def test_a_dialog_width_applies_to_the_desktop_layout_only():
    """The touch layout (md is off) shows every dialog as a full-width sheet: a width kept by sm:max-w-* or max-w-*
    left it glued to the left on a tablet or a phone on its side."""
    bad = []
    for f in WEB.rglob("*.tsx"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "<DialogContent" in line and re.search(r'["\s](sm:)?max-w-(?!none)', line):
                bad.append(f"{f.relative_to(WEB)}:{n}")
    assert not bad, bad


def test_a_long_extension_id_wraps_inside_its_card_in_settings_pages():
    src = (WEB / "pages" / "settings" / "sections" / "Extensions.tsx").read_text(encoding="utf-8")
    row = src[src.index('<div className="grid min-w-0 flex-1 gap-1">'):src.index("<InstalledFrom")]
    assert 'className="flex min-w-0 flex-wrap items-center gap-2"' in row    # the grid column may shrink below its content
    assert re.search(r'<span className="[^"]*\bbreak-words\b[^"]*">\{x\.name\}', row)
    assert re.search(r'<span className="[^"]*\bbreak-all\b[^"]*">\s*\{x\.id\}', row)    # 48 letters with no space


def test_the_remote_backup_panel_shrinks_to_the_card_for_a_long_destination_name():
    # the panel is a grid: its single column took the width of the select (no wrap) and pushed the arrow and the badge out of the card
    src = (WEB / "features" / "infra" / "HostingPanels.tsx").read_text(encoding="utf-8")
    panel = src[src.index("export function RemoteBackups"):]
    root = re.search(r'<div className="([^"]*)" data-testid="infra-remote-backups">', panel)
    assert root and "grid-cols-[minmax(0,1fr)]" in root.group(1).split() and "min-w-0" in root.group(1).split()
    select = re.search(r'className="([^"]*)" aria-label=\{t\(\'infra.bk.remoteTitle\'\)\}', panel)
    assert select and "max-w-full" in select.group(1).split(), "the destination select may be wider than its card"
    badge = re.search(r'<Badge variant="muted" className="([^"]*)">\{t\(\'infra.bk.remoteOn\'', panel)
    assert badge and {"max-w-full", "break-all", "whitespace-normal"} <= set(badge.group(1).split()), "a long name stays on one line"
