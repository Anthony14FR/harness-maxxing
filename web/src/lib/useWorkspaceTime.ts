import { useMemo, useSyncExternalStore } from 'react'
import { useLang } from '@/i18n'
import { workspaceZone } from './format'
import { useSettings } from './queries/settings'
import { addDays, browserZone, dayKey, fileStamp, formatIn, nextMidnight, partsIn, todayIn, type ZonedParts } from './workspaceTime'

// One timer for every screen: it wakes the subscribers at the next midnight of the workspace zone, and when the tab
// comes back (a laptop asleep overnight, a timer throttled in the background). Each subscriber then reads its own
// "today": React re-renders only those whose value changed.
const subs = new Set<() => void>()
let zone = 'UTC'
let timer: ReturnType<typeof setTimeout> | undefined
function wake() {
  for (const f of subs) f()
  arm()
}
function arm() {
  clearTimeout(timer)
  timer = undefined
  if (!subs.size) return
  // At most 6 h ahead: a clock changed by hand or a machine that slept still catches up.
  const ms = Math.min((nextMidnight(zone) - Date.now() / 1000) * 1000 + 500, 6 * 3600_000)
  timer = setTimeout(wake, Math.max(ms, 1000))
}
const onVisible = () => document.visibilityState === 'visible' && wake()
function subscribe(f: () => void) {
  if (!subs.size) document.addEventListener('visibilitychange', onVisible)
  subs.add(f)
  if (!timer) arm()
  return () => {
    subs.delete(f)
    if (!subs.size) {
      document.removeEventListener('visibilitychange', onVisible)
      clearTimeout(timer)
      timer = undefined
    }
  }
}

/** The workspace zone at this moment, outside React (a file named at a paste, a recording's end): the browser's
 *  only while the settings have not loaded. */
export const currentZone = () => workspaceZone() || browserZone()

export type WorkspaceTime = {
  /** The workspace zone (the browser's until the settings have loaded, see `ready`). */
  timezone: string
  /** The settings have loaded: an action that stores a date (a due day, a one-time job) waits for it. */
  ready: boolean
  /** `at` (Unix seconds) in the workspace zone, in the interface language. */
  format: (at: number, options?: Intl.DateTimeFormatOptions) => string
  /** "YYYY-MM-DD" of the day `at` falls on in the workspace zone. */
  dayKey: (at: number) => string
  /** The wall clock of `at` in the workspace zone. */
  parts: (at: number) => ZonedParts
  /** Today and yesterday ("YYYY-MM-DD") in the workspace zone, refreshed at its midnight. */
  today: string
  yesterday: string
  /** "YYYYMMDD-HHMMSS" of `at` in the workspace zone, for a file name. */
  fileStamp: (at: number) => string
}

/** The workspace clock: every date a screen shows or computes goes through it (or fmtDate, which reads the same zone). */
export function useWorkspaceTime(): WorkspaceTime {
  const lang = useLang()
  const { data } = useSettings()
  const timezone = data?.timezone || browserZone()
  if (zone !== timezone) {
    zone = timezone // the zone changed (or first read): the midnight timer follows it
    if (subs.size) arm()
  }
  const today = useSyncExternalStore(subscribe, () => todayIn(timezone))
  return useMemo(
    () => ({
      timezone,
      ready: !!data,
      format: (at, options) => formatIn(at, lang, timezone, options),
      dayKey: (at) => dayKey(at, timezone),
      parts: (at) => partsIn(at, timezone),
      today,
      yesterday: addDays(today, -1),
      fileStamp: (at) => fileStamp(at, timezone),
    }),
    [timezone, lang, today, !!data], // eslint-disable-line react-hooks/exhaustive-deps
  )
}
