// Pure rules of the update card (Settings -> Updates), kept apart from React so a test can run them.
import type { Preflight, VersionInfo } from './types'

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
/** The cache key of a plan: the remote target and the local revision (a saved customization moves it). */
export const preflightKeyPart = (target?: string | null, local?: string | null) => `${target ?? ''}|${local ?? ''}`
export type PendingKind = 'conflict' | 'rolled_back' | 'rollback_failed'
export function pendingKind(v: Pick<VersionInfo, 'pending' | 'custom'>): PendingKind {
  if (v.pending?.rollback_failed) return 'rollback_failed'
  return v.pending?.reason === 'conflict' || v.custom?.rebase ? 'conflict' : 'rolled_back'
}
/** A report of an older version is not the verdict of the running one. */
export const currentReport = (v: Pick<VersionInfo, 'report' | 'version'>) => (v.report && v.report.version === v.version ? v.report : null)
/** Just updated and the verification of this version has not arrived yet: the page asks again (10 min at most). */
export function awaitingReport(v: Pick<VersionInfo, 'report' | 'version' | 'after'> | undefined, nowMs: number): boolean {
  const a = v?.after
  return !!v && !!a && a.to === v.version && !currentReport(v) && nowMs - a.at * 1000 < 10 * 60_000
}
