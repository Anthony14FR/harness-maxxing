// Pure rules of the update card (Settings -> Updates), kept apart from React so a test can run them.
import type { Preflight } from './types'

/** What the plan shows: the last valid answer stays on screen when a later check fails. */
export function planView(data: Preflight | undefined, isError: boolean, isPending: boolean) {
  if (isPending && !data) return { kind: 'loading' as const, delayed: false }
  if (!data || !data.ok) return { kind: 'plain' as const, delayed: false }
  return { kind: 'plan' as const, delayed: isError }
}
/** 'unverified': a customization could not be simulated, so nothing is promised about the update. */
export function planVerdict(p: Pick<Preflight, 'verdict' | 'customs'>): 'adapt' | 'unverified' | 'simple' {
  if (p.verdict === 'adapt') return 'adapt'
  return p.customs.some((c) => c.status === 'unknown') ? 'unverified' : 'simple'
}
