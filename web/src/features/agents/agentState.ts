import type { Agent } from '@/lib/types'

// An agent's state, alone in its module: the sessions tree reads it without loading the Agents page's list.
export type AgentState = 'waiting' | 'unread' | 'running' | 'failed' | 'active' | 'off'
/** Its last run failed and that was not marked as read. */
export const failedUnseen = (a: Agent) => a.last_run?.kind === 'result' && a.last_run.ok === false && !a.failed_seen
/** One state per agent, the most pressing first. */
export function agentState(a: Agent): AgentState {
  if ((a.waiting || 0) > 0) return 'waiting'
  if ((a.thread_unread || 0) > 0) return 'unread'
  if ((a.running_now || 0) > 0) return 'running'
  if (!a.enabled) return 'off'
  if (failedUnseen(a)) return 'failed'
  return 'active'
}
