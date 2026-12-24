// The counters of the Sessions entry, one per state: running, finished (unread), ended in error (unread). Each one shows
// when it is above 0, so three states at once are three counters: a failure never hides nor colors the others.
// Used by the sidebar (numbers; dots when folded), the dock of the desktop (dots) and the tab bar of a phone (numbers).
import { cn } from '@/lib/utils'
import { useT } from '@/i18n'
import { CountBadge, CountDot } from '@/components/ui'
import { useShowSessions } from '@/features/notify/showSessions'
import { useSessionBadge } from './nav'

const COUNTERS = [
  { key: 'running', tone: 'running', show: 'running', title: 'sessions.showRunning' },
  { key: 'finished', tone: 'unread', show: 'unread', title: 'sessions.showUnread' },
  { key: 'errors', tone: 'error', show: 'error', title: 'sessions.showErrors' },
] as const

/** Numbers. `tab`: over the icon of the tab bar (smaller, the tab itself takes the tap). */
export function SessionCounters({ tab }: { tab?: boolean }) {
  const t = useT()
  const badge = useSessionBadge()
  const showSessions = useShowSessions()
  return (
    <span className={cn('flex items-center', tab ? 'gap-px rounded-full bg-background p-px empty:hidden' : 'gap-1')} data-testid={tab ? 'tab-session-counters' : 'session-counters'}>
      {COUNTERS.map((c) =>
        tab ? (
          <CountBadge key={c.key} count={badge[c.key]} tone={c.tone} title={t(c.title, { count: badge[c.key] })} className="h-4 min-w-4 px-[3px] text-[10px]" />
        ) : (
          <span key={c.key} data-badge onClick={showSessions(c.show)} className="cursor-pointer rounded-full transition-transform empty:hidden hover:scale-110">
            <CountBadge count={badge[c.key]} tone={c.tone} title={t(c.title, { count: badge[c.key] })} />
          </span>
        ),
      )}
    </span>
  )
}

/** Dots, one under the other in the corner of a folded entry. `pick`: a click on a dot shows those sessions. */
export function SessionDots({ pick }: { pick?: boolean }) {
  const t = useT()
  const badge = useSessionBadge()
  const showSessions = useShowSessions()
  const on = COUNTERS.filter((c) => badge[c.key] > 0)
  if (!on.length) return null
  return (
    <span className="absolute top-1 right-0.5 flex w-3 flex-col items-center gap-[3px] py-0.5" data-testid="session-dots">
      {on.map((c) => (
        <span key={c.key} {...(pick ? { 'data-badge': true, onClick: showSessions(c.show), title: t(c.title, { count: badge[c.key] }), className: 'cursor-pointer' } : {})}>
          <CountDot tone={c.tone} className={cn('block', on.length > 1 && 'size-1.5', on.length > 1 && c.tone !== 'running' && 'ring-1')} />
        </span>
      ))}
    </span>
  )
}
