"""The Agents list's Mark all as read button (source checks, like test_web_mobile.py)."""
from __future__ import annotations

from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "src"


def test_the_agents_list_marks_every_unread_agent_and_group_read_at_once():
    listed = (WEB / "features" / "agents" / "AgentsList.tsx").read_text()
    # among what the topic and the search leave
    assert "<MarkAllRead agents={matching} groups={matchingRooms} />" in listed
    src = (WEB / "features" / "agents" / "filters.tsx").read_text()
    # only while something is unread (or a failed run not marked as read)
    assert "agents: agents.filter((a) => a.thread_unread || a.alerts || failedUnseen(a))" in src
    assert "groups: groups.filter((g) => g.unread)" in src
    assert "if (!unread.agents.length && !unread.groups.length) return null" in src
    assert 'data-testid="agents-mark-all-read"' in src and "markAll.mutate(unread)" in src

    q = (WEB / "lib" / "queries" / "agentGroups.ts").read_text()
    hook = q[q.index("export function useMarkAllSeen") :]
    hook = hook[: hook.index("\n}\n")]
    # the same POST /seen as opening each one, the badges at 0 at once, then both lists refreshed
    assert "agentUrl(p, '/seen')" in hook and "groupUrl(p, '/seen')" in hook
    assert "invalidate: [agentKeys.list, groupKeys.list]" in hook
    assert "thread_unread: 0" in hook and "unread: 0" in hook
    # the agents' failed runs too (their red dot goes)
    assert "{ errors: true }" in hook and "failed_seen: true" in hook
    menu = (WEB / "features" / "agents" / "AgentMenu.tsx").read_text()
    assert 'data-testid="agent-menu-read"' in menu and "seen.mutate({ path: a.path, errors: true })" in menu

    for lang in ("en", "fr"):
        assert "'agents.side.markAllRead':" in (WEB / "i18n" / f"{lang}.ts").read_text()


def test_the_agents_list_folds_or_unfolds_every_project_in_one_click():
    src = (WEB / "features" / "agents" / "AgentsList.tsx").read_text()
    # as the Sessions tree's fold button: something open -> fold all (only the projects left), all folded -> unfold all
    assert "shownProjects.length > 0 && shownProjects.every((p) => s.folded[p])" in src
    assert 'data-testid="agents-fold-all"' in src and "foldAll(shownProjects, !allFolded)" in src
    # hidden while a filter, a search or a topic narrows the list: every match is shown unfolded then
    assert "{groups.length > 0 && !narrowing && (" in src and "narrowing={narrowing}" in src
    store = src[src.index("const useAgentsFold = create<") :]
    store = store[: store.index("\n)\n")]
    # only the projects listed change; the fold of the others (another project in focus) is kept
    assert "folded: { ...s.folded, ...Object.fromEntries(projects.map((p) => [p, folded])) }" in store
    for lang in ("en", "fr"):
        text = (WEB / "i18n" / f"{lang}.ts").read_text()
        assert "'agents.side.expandAll':" in text and "'agents.side.collapseAll':" in text
