// Workspace time: every date the interface shows or computes is read in the workspace time zone (the `timezone`
// setting, Settings -> General), never in the browser's. Pure functions, no runtime import (tested by Node on this
// source): the hook useWorkspaceTime() (lib/useWorkspaceTime.ts) gives them the zone and the language.
//
// Two kinds of dates never mix: an instant (Unix seconds) is read in a zone; a civil date ("YYYY-MM-DD", a task's due
// day, a day of a usage chart) is the same day everywhere and is never converted through a midnight.

/** The browser's zone: only used before the settings have loaded. */
export function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
}

// Intl formatters are slow to build: one per language + zone + options, reused.
const formatters = new Map<string, Intl.DateTimeFormat>()
/** A formatter of `lang` in `tz`; a zone this browser does not know (e.g. Factory) reads in UTC, as the server does. */
export function formatter(lang: string, tz: string, opts: Intl.DateTimeFormatOptions = {}): Intl.DateTimeFormat {
  const key = `${lang}|${tz}|${JSON.stringify(opts)}`
  let f = formatters.get(key)
  if (!f) {
    try {
      f = new Intl.DateTimeFormat(lang, { ...opts, timeZone: tz || 'UTC' })
    } catch {
      f = new Intl.DateTimeFormat(lang, { ...opts, timeZone: 'UTC' })
    }
    if (formatters.size > 300) formatters.clear()
    formatters.set(key, f)
  }
  return f
}

/** `at` (Unix seconds) shown in `tz`; '' for a damaged date rather than a crash. */
export function formatIn(at: number, lang: string, tz: string, opts: Intl.DateTimeFormatOptions = { dateStyle: 'medium', timeStyle: 'short' }): string {
  const d = new Date(at * 1000)
  if (Number.isNaN(d.getTime())) return ''
  return formatter(lang, tz, opts).format(d)
}

export type ZonedParts = { year: number; month: number; day: number; hour: number; minute: number; second: number; weekday: number }
const PARTS: Intl.DateTimeFormatOptions = {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  weekday: 'short',
  hourCycle: 'h23',
}
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
/** The wall clock of `at` in `tz` (month 1-12, weekday 0 = Sunday). */
export function partsIn(at: number, tz: string): ZonedParts {
  const d = new Date(Number.isFinite(at) ? at * 1000 : 0)
  const p: Record<string, string> = {}
  for (const x of formatter('en-US', tz, PARTS).formatToParts(Number.isNaN(d.getTime()) ? new Date(0) : d)) p[x.type] = x.value
  return {
    year: Number(p.year),
    month: Number(p.month),
    day: Number(p.day),
    hour: Number(p.hour) % 24, // some engines still write midnight "24"
    minute: Number(p.minute),
    second: Number(p.second),
    weekday: WEEKDAYS.indexOf(p.weekday),
  }
}

const pad = (n: number, w = 2) => String(n).padStart(w, '0')
const ymd = (p: Pick<ZonedParts, 'year' | 'month' | 'day'>) => `${pad(p.year, 4)}-${pad(p.month)}-${pad(p.day)}`

/** "YYYY-MM-DD" of the day `at` falls on in `tz`: the key to group by day. */
export const dayKey = (at: number, tz: string) => ymd(partsIn(at, tz))

/** The civil date `n` days after `iso` (calendar arithmetic: a day of 23 or 25 hours is still one day). */
export function addDays(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`)
  if (Number.isNaN(d.getTime())) return iso
  d.setUTCDate(d.getUTCDate() + n)
  return d.toISOString().slice(0, 10)
}

/** Today in `tz`, and the day before / after it by calendar (never "now - 86400 s"). */
export const todayIn = (tz: string, now = Date.now() / 1000) => dayKey(now, tz)
export const yesterdayIn = (tz: string, now = Date.now() / 1000) => addDays(todayIn(tz, now), -1)

/** Minutes `tz` is ahead of UTC at `at` (Paris in summer: 120, Kathmandu: 345). */
export function offsetIn(at: number, tz: string): number {
  const p = partsIn(at, tz)
  return Math.round((Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000 - Math.floor(at)) / 60)
}

/** Unix seconds of the first instant of the civil date `iso` in `tz` (01:00 where the clocks skip midnight). */
export function startOfDay(iso: string, tz: string): number {
  const guess = Date.parse(`${iso}T00:00:00Z`) / 1000
  if (!Number.isFinite(guess)) return NaN
  const t1 = guess - offsetIn(guess, tz) * 60
  const t2 = guess - offsetIn(t1, tz) * 60
  const inDay = [t1, t2].filter((t) => dayKey(t, tz) === iso)
  return inDay.length ? Math.min(...inDay) : Math.max(t1, t2)
}

/** Unix seconds of the next midnight in `tz` after `now`: when "today" changes. */
export const nextMidnight = (tz: string, now = Date.now() / 1000) => startOfDay(addDays(todayIn(tz, now), 1), tz)

/** "YYYYMMDD-HHMMSS" of `at` in `tz`, for the name of a file made now (voice note, screenshot). */
export function fileStamp(at: number, tz: string): string {
  const p = partsIn(at, tz)
  return `${pad(p.year, 4)}${pad(p.month)}${pad(p.day)}-${pad(p.hour)}${pad(p.minute)}${pad(p.second)}`
}

/** A civil date ("YYYY-MM-DD") shown as is, the same day in every zone (read at noon UTC); '' if not a date. */
export function formatCivil(iso: string, lang: string, opts: Intl.DateTimeFormatOptions = { dateStyle: 'medium' }): string {
  const d = new Date(`${iso.slice(0, 10)}T12:00:00Z`)
  if (Number.isNaN(d.getTime())) return ''
  return formatter(lang, 'UTC', opts).format(d)
}

/** "Today", "Yesterday" or the day of `at` in `tz` (with its year when not this year): the label of a day separator. */
export function dayLabel(at: number, lang: string, tz: string, words: { today: string; yesterday: string }, now = Date.now() / 1000): string {
  const key = dayKey(at, tz)
  const today = todayIn(tz, now)
  if (key === today) return words.today
  if (key === addDays(today, -1)) return words.yesterday
  const sameYear = key.slice(0, 4) === today.slice(0, 4)
  return formatIn(at, lang, tz, { weekday: 'long', day: 'numeric', month: 'long', ...(sameYear ? {} : { year: 'numeric' }) })
}
