// Formatting helpers. Dates: in the workspace time zone (useWorkspaceTime(), lib/workspaceTime.ts), never the browser's.

/** The first `n` UTF-16 units of `s`, never ending on half of an emoji (a lone surrogate shows a broken character and
 *  makes encodeURIComponent throw). */
export function clip(s: string, n: number): string {
  const c = s.slice(0, n)
  const last = c.charCodeAt(c.length - 1)
  return last >= 0xd800 && last <= 0xdbff ? c.slice(0, -1) : c
}

/** `s` with any lone half of an emoji replaced by U+FFFD: encodeURIComponent throws on it. */
export const wellFormed = (s: string) => s.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, '\uFFFD')

export function fmtBytes(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = n
  // The unit follows the shown (rounded) value: 1023.6 KB would read "1024 KB"; a negative size converts too.
  while (Math.round(Math.abs(v)) >= 1024 && i < u.length - 1) {
    v /= 1024
    i++
  }
  // Whole from 10 up, judged on the shown value too: 9.96 KB would read "10.0 KB".
  return `${Math.round(Math.abs(v) * 10) >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${u[i]}`
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds)) return '–'
  const s = Math.round(seconds)
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60 ? `${s % 60}s` : ''}`.trim()
  const h = Math.floor(m / 60)
  if (h < 48) return `${h}h ${m % 60 ? `${m % 60}m` : ''}`.trim()
  return `${Math.floor(h / 24)}d ${h % 24 ? `${h % 24}h` : ''}`.trim()
}

// Intl formatters are slow to build (a long thread formats hundreds of dates and numbers): one per
// language + options, reused. Same output as building a new one each time.
const formatters = new Map<string, Intl.NumberFormat | Intl.DateTimeFormat | Intl.RelativeTimeFormat>()
function cached<T extends Intl.NumberFormat | Intl.DateTimeFormat | Intl.RelativeTimeFormat>(kind: string, lang: string, opts: object | undefined, make: () => T): T {
  const key = `${kind}|${lang}|${opts ? JSON.stringify(opts) : ''}`
  let f = formatters.get(key) as T | undefined
  if (!f) {
    f = make()
    if (formatters.size > 200) formatters.clear()
    formatters.set(key, f)
  }
  return f
}

export function fmtNumber(n: number, lang: string, opts?: Intl.NumberFormatOptions) {
  return cached('n', lang, opts, () => new Intl.NumberFormat(lang, opts)).format(n)
}

// The workspace time zone (Settings -> General), fed by useSettings() as soon as the settings are read: fmtDate without
// an explicit zone reads in it. Before the settings have loaded (first paint only): the browser's zone.
let workspaceTz: string | undefined
export function setWorkspaceZone(tz: string | undefined) {
  if (tz) workspaceTz = tz
}
/** The workspace zone, or undefined while the settings have not loaded (Intl then uses the browser's). */
export const workspaceZone = () => workspaceTz

/** `at` (Unix seconds) shown in `tz`, by default the workspace zone; a zone this browser does not know reads in UTC. */
export function fmtDate(at: number, lang: string, tz?: string, opts?: Intl.DateTimeFormatOptions) {
  const o: Intl.DateTimeFormatOptions = { dateStyle: 'medium', timeStyle: 'short', ...opts, timeZone: opts?.timeZone || tz || workspaceTz || undefined }
  const d = new Date(at * 1000)
  if (Number.isNaN(d.getTime())) return ''          // out of the Date range: format() would throw
  return cached('d', lang, o, () => {
    try {
      return new Intl.DateTimeFormat(lang, o)
    } catch {                                       // a zone this browser does not know (e.g. Factory): UTC, as the
      return new Intl.DateTimeFormat(lang, { ...o, timeZone: 'UTC' })   // server reads it; kept under the asked key
    }
  }).format(d)
}

/** When a quota reading was taken: weekday and time, plus the date past six days (the weekday alone would repeat). */
export function fmtSeen(at: number, lang: string, tz?: string, now = Date.now() / 1000) {
  const when: Intl.DateTimeFormatOptions = { dateStyle: undefined, timeStyle: undefined, weekday: 'short', hour: '2-digit', minute: '2-digit' }
  return fmtDate(at, lang, tz, now - at > 6 * 86400 ? { ...when, month: 'short', day: 'numeric' } : when)
}

/** The length of a quota window in the unit that keeps it exact: whole days, else whole hours, else minutes. */
export function windowSpan(minutes: number): { unit: 'day' | 'hour' | 'minute'; n: number } {
  if (minutes % 1440 === 0) return { unit: 'day', n: minutes / 1440 }
  if (minutes % 60 === 0) return { unit: 'hour', n: minutes / 60 }
  return { unit: 'minute', n: minutes }
}

/** The calendar day of `at` in the workspace zone (the browser's while unset; UTC for a zone it does not know), as a day number. */
function dayNumber(at: number): number {
  const o: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'numeric', day: 'numeric', timeZone: workspaceTz || undefined }
  const f = cached('D', 'en-US', o, () => {
    try {
      return new Intl.DateTimeFormat('en-US', o)
    } catch {
      return new Intl.DateTimeFormat('en-US', { ...o, timeZone: 'UTC' })
    }
  })
  const p = Object.fromEntries(f.formatToParts(new Date(at * 1000)).map((x) => [x.type, x.value]))
  return Date.UTC(+p.year, +p.month - 1, +p.day) / 86400000
}

/** "3 min ago" / "in 2 h" — `at` in Unix seconds. Days count calendar days of the workspace zone (yesterday, tomorrow). */
export function fmtRelative(at: number, lang: string, now = Date.now() / 1000): string {
  if (typeof at !== 'number' || !Number.isFinite(at)) return ''   // a damaged date: nothing rather than a crash
  const diff = at - now
  const abs = Math.abs(diff)
  const rtf = cached('r', lang, undefined, () => new Intl.RelativeTimeFormat(lang, { numeric: 'auto', style: 'short' }))
  if (abs < 45) return rtf.format(0, 'second')
  // Each unit is chosen on the rounded value: 59 min 50 s is "1 h", not "60 min".
  const sign = diff < 0 ? -1 : 1
  const units: [number, number, Intl.RelativeTimeFormatUnit][] = [
    [60, 60, 'minute'], [3600, 24, 'hour'], [86400, 30, 'day'], [86400 * 30, 12, 'month']]
  for (const [size, max, unit] of units) {
    const k = Math.round(abs / size)
    if (k < max) {
      if (unit === 'day' && Number.isFinite(new Date(at * 1000).getTime()) && Number.isFinite(new Date(now * 1000).getTime())) {
        const days = dayNumber(at) - dayNumber(now)
        if (days !== 0) return rtf.format(days, 'day')
        return rtf.format(sign * Math.round(abs / 3600), 'hour')   // a full day away but still today: hours
      }
      return rtf.format(sign * k, unit)
    }
  }
  return rtf.format(sign * Math.round(abs / (86400 * 365)), 'year')
}

/** A credit amount, two decimals. More (up to six) only when two would mislead: a small amount that would read 0.00,
 *  or one that rounds across an alert threshold in `marks` (4.999 against an alert at 5 would read 5.00, like 5). */
export function fmtCredit(value: number, lang: string, marks: number[] = []) {
  const r = Math.round(value * 100) / 100
  const misleading = (value !== 0 && r === 0) || marks.some((m) => (value < m) !== (r < m) || (value <= m) !== (r <= m))
  return value.toLocaleString(lang, { minimumFractionDigits: 2, maximumFractionDigits: misleading ? 6 : 2 })
}
