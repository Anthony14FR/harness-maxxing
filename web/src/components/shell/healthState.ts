import { useEffect, useState } from 'react'
import { useHealth } from '@/lib/queries'
import type { Health, HealthCheck } from '@/lib/types'

/** The health dot's colour, the same in every layout (sidebar folded or not, touch tab bar, desktop top bar):
 *  ok = green (recent successful checks), warn = yellow (a degradation), error = red (a real failure),
 *  idle = grey (loading, stale after a lost connection, never verified, or not measured). */
export type HealthTone = 'ok' | 'warn' | 'error' | 'idle'

const RANK: Record<HealthTone, number> = { ok: 0, idle: 1, warn: 2, error: 3 }
export const worstTone = (a: HealthTone, b: HealthTone): HealthTone => (RANK[b] > RANK[a] ? b : a)

/** No successful answer for this long (two missed 60 s refreshes and a margin): the figures shown are not news. */
export const STALE_MS = 150_000

const fromCheck = (s: HealthCheck['status'] | undefined): HealthTone => (s === 'error' ? 'error' : s === 'warn' ? 'warn' : s === 'ok' ? 'ok' : 'idle')

/** The severity of every problem still there: an issue marked as seen keeps its colour (seen only quiets the
 *  notifications), then the server's own verdict (`status`, the worst of its enabled checks). */
export function healthSeverity(h: Health | undefined, stale = false): HealthTone {
  if (!h) return 'idle'
  let tone: HealthTone = h.issues.some((i) => i.level === 'error') ? 'error' : h.issues.some((i) => i.level === 'warn') ? 'warn' : 'ok'
  if (h.status) tone = worstTone(tone, fromCheck(h.status))
  else if (!h.ok) tone = worstTone(tone, 'warn') // an older server: not ok without a listed issue
  // old figures after a lost connection: never green (a known problem keeps its colour)
  return stale && tone === 'ok' ? 'idle' : tone
}

/** A meter's colour from the server's check (its own thresholds: CPU = programs waiting, RAM = memory available,
 *  disk = 90 / 97 %), not from the raw percentage. */
export function checkTone(h: Health, key: 'cpu' | 'memory' | 'disk'): 'warn' | 'error' | undefined {
  const c = h.checks?.[key]
  if (c) return c.status === 'error' ? 'error' : c.status === 'warn' ? 'warn' : undefined
  // an older server without `checks`: the same rules from the figures
  if (key === 'cpu') return h.cpu_waiting ? 'warn' : undefined
  if (key === 'memory') return h.mem.total && h.mem.avail < 500 * 1024 * 1024 ? 'warn' : undefined
  return h.disk.pct >= 97 ? 'error' : h.disk.pct >= 90 ? 'warn' : undefined
}

/** The health, its tone and whether it is stale (the last refresh failed, or no answer for STALE_MS while the page is
 *  shown: the query refreshes every 60 s). */
export function useHealthState() {
  const q = useHealth()
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => document.visibilityState === 'visible' && setNow(Date.now()), 30_000)
    return () => window.clearInterval(id)
  }, [])
  const stale = !!q.data && (q.isError || (q.dataUpdatedAt > 0 && now - q.dataUpdatedAt > STALE_MS && q.fetchStatus === 'idle'))
  return { h: q.data, stale, tone: healthSeverity(q.data, stale) }
}
