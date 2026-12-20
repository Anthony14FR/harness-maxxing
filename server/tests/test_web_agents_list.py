"""The Agents list's Mark all as read button (source checks, like test_web_mobile.py)."""
from __future__ import annotations

from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "src"


def test_the_agents_list_marks_every_unread_agent_and_group_read_at_once():
    src = (WEB / "features" / "agents" / "AgentsList.tsx").read_text()
    # only while something is unread (or a failed run not marked as read), among what the topic and the search leave
    assert "agents: matching.filter((a) => a.thread_unread || a.alerts || failedUnseen(a))" in src
    assert "groups: matchingRooms.filter((g) => g.unread)" in src
    assert "unread.agents.length + unread.groups.length > 0 &&" in src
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


def test_the_agents_list_keeps_its_state_filter_when_the_page_is_left_and_opened_again():
    src = (WEB / "features" / "agents" / "AgentsList.tsx").read_text()
    # a useState in the list reset the chip to All each time the list was mounted again (another page, an agent
    # opened full screen on a phone, the desktop and phone layouts swapping)
    assert "React.useState<StateFilter | null>" not in src
    store = src[src.index("const useAgentsFilter = create<") :]
    store = store[: store.index("\n)\n")]
    assert "persist(" in store and "name: 'mx-agents-filter'" in store
    assert "partialize: (s) => ({ filter: s.filter })" in store
    # what the browser kept is checked against the chips: an unknown value shows every agent
    assert "const filter = STATE_GROUPS.some((g) => g.id === saved) ? saved : null" in src
    assert "onChange={(k) => setFilter(k === 'all' || k === filter ? null : k)}" in src
