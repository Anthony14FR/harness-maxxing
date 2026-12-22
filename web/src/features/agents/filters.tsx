// The state filter of the agents and "Mark all as read", shared by the list (AgentsList.tsx) and, on a phone, by the
// Overview (AgentsPage.tsx), where the list is behind the ☰.
import { CheckCheck } from 'lucide-react'
import { ListChips } from '@/components/shell/PageList'
import { useT, type TFn } from '@/i18n'
import { useMarkAllSeen } from '@/lib/queries'
import type { Agent, AgentGroup } from '@/lib/types'
import { Button, StatusDot, type DotTone } from '@/components/ui'
import { agentState, failedUnseen, type AgentState } from './agentState'

/** The state filter: waiting for you, to read, running, active (failed included), off. */
export type StateFilter = 'waiting' | 'unread' | 'running' | 'active' | 'off'
const STATE_GROUPS: { id: StateFilter; tone: DotTone; label: (t: TFn) => string; has: (s: AgentState) => boolean }[] = [
  { id: 'waiting', tone: 'warn', label: (t) => t('agents.side.waiting'), has: (s) => s === 'waiting' },
  { id: 'unread', tone: 'unread', label: (t) => t('agents.side.toRead'), has: (s) => s === 'unread' },
  { id: 'running', tone: 'running', label: (t) => t('agents.side.running'), has: (s) => s === 'running' },
  { id: 'active', tone: 'ok', label: (t) => t('agents.side.active'), has: (s) => s === 'active' || s === 'failed' },
  { id: 'off', tone: 'idle', label: (t) => t('agents.side.off'), has: (s) => s === 'off' },
]

/** The agents a filter keeps (none picked: all of them). */
export function byState(agents: Agent[], filter: StateFilter | null): Agent[] {
  const g = STATE_GROUPS.find((x) => x.id === filter)
  return g ? agents.filter((a) => g.has(agentState(a))) : agents
}

/** The chips: All, then each state an agent of `agents` is in, with its count. */
export function StateChips({ agents, filter, onFilter, className }: { agents: Agent[]; filter: StateFilter | null; onFilter: (f: StateFilter | null) => void; className?: string }) {
  const t = useT()
  const states = agents.map(agentState)
  return (
    <ListChips<StateFilter | 'all'>
      label={t('agents.side.filter')}
      value={filter ?? 'all'}
      onChange={(k) => onFilter(k === 'all' || k === filter ? null : k)}
      items={[
        { key: 'all', label: t('agents.side.all') },
        ...STATE_GROUPS.map((g) => ({ g, count: states.filter(g.has).length }))
          .filter(({ g, count }) => count > 0 || filter === g.id)
          .map(({ g, count }) => ({
            key: g.id,
            label: g.label(t),
            count,
            dot: <StatusDot tone={g.tone} pulse={g.id === 'waiting' || g.id === 'running'} className="size-1.5 shrink-0" />,
            testid: `agents-filter-${g.id}`,
          })),
      ]}
      className={className}
    />
  )
}

/** Mark as read everything unread in `agents` (failed runs and alerts too) and `groups`; nothing unread: no button. */
export function MarkAllRead({ agents, groups }: { agents: Agent[]; groups: AgentGroup[] }) {
  const t = useT()
  const markAll = useMarkAllSeen()
  const unread = {
    agents: agents.filter((a) => a.thread_unread || a.alerts || failedUnseen(a)).map((a) => a.path),
    groups: groups.filter((g) => g.unread).map((g) => g.path),
  }
  if (!unread.agents.length && !unread.groups.length) return null
  return (
    <Button variant="ghost" size="icon-sm" className="shrink-0" onClick={() => markAll.mutate(unread)} disabled={markAll.isPending}
      aria-label={t('agents.side.markAllRead')} title={t('agents.side.markAllRead')} data-testid="agents-mark-all-read">
      <CheckCheck />
    </Button>
  )
}
