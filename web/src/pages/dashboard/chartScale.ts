/** The value scale of a dashboard chart (charts.tsx): a round top, and a bottom under 0 only for real negatives. */
export function niceMax(v: number) {
  if (v <= 0) return 1
  const p = Number(`1e${Math.floor(Math.log10(v))}`) // 10 ** -4 is 0.00009999999999999999: the text is exact
  const n = v / p
  const r = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p
  // the ends of the float range: 1.7e308 rounds up to Infinity, 5e-324 has a power of ten of 0: the value itself
  return Number.isFinite(r) && r >= v ? r : v
}

/** A point's value as a number: a number, or a number written as text ("40", what a shell or jq extension often
 * sends); anything else (null, "", "abc") is NaN, a point without a value. */
export function chartValue(v: unknown): number {
  if (typeof v === 'number') return v
  if (typeof v === 'string' && v.trim() !== '') return Number(v)
  return NaN
}

/** A point's value in the tooltip: a dash for a point without a value (never 0 or NaN). */
export function tipValue(v: unknown, fmt: (n: number) => string): string {
  const n = chartValue(v)
  return Number.isFinite(n) ? fmt(n) : '–'
}

/** The abscissas of a chart: those of its longest series, so that no point is drawn past the plot (the first series
 * with points when several are as long). */
export function chartAxis<X>(series: { points: [X, unknown][] }[]): X[] {
  let best: { points: [X, unknown][] } | undefined
  for (const s of series) if (s.points.length > (best?.points.length ?? 0)) best = s
  return best ? best.points.map((p) => p[0]) : []
}

/** A number on a chart axis or in a tile: compact above 10 000, two significant digits under 1 (0.004 is not "0"),
 * never "-0". */
export function compact(v: number, lang: string) {
  const small = v !== 0 && Math.abs(v) < 1
  return new Intl.NumberFormat(lang, {
    notation: Math.abs(v) >= 10000 ? 'compact' : 'standard',
    ...(small ? { maximumSignificantDigits: 2 } : { maximumFractionDigits: Math.abs(v) < 10 ? 2 : 1 }),
    signDisplay: 'negative',
  }).format(v)
}

/** `plotH`: the height in px of the plot; a tick closer than 12 px to the 0 line is dropped (its label would sit on
 * the one of 0). Without it, no tick is dropped. */
export function chartScale(values: unknown[], plotH?: number): { min: number; max: number; ticks: number[] } {
  // a missing or text value is not drawn; a loop, not Math.max(...values): a long series overflows the call stack
  let hi = 0
  let lo = 0
  for (const raw of values) {
    const v = chartValue(raw)
    if (!Number.isFinite(v)) continue
    if (v > hi) hi = v
    if (v < lo) lo = v
  }
  // only negatives: the bars hang from 0, which is the top of the scale
  const onlyNeg = hi === 0 && lo < 0
  const max = onlyNeg ? 0 : niceMax(hi)
  // negative values: the scale goes below 0, the bars hang under it; a value just under 0 next to large ones (float
  // noise, -0.001 next to 50) keeps the scale at 0, where it is drawn: no "-0" label stacked on the "0" one
  const min = lo < 0 && (onlyNeg || -lo > max / 100) ? -niceMax(-lo) : 0
  const ticks = onlyNeg ? [min, min / 2, 0] : min < 0 ? [min, 0, max] : [0, max / 2, max]
  if (!plotH) return { min, max, ticks }
  const apart = (tk: number) => tk === 0 || (Math.abs(tk) / (max - min)) * plotH >= 12
  return { min, max, ticks: ticks.filter(apart) }
}
