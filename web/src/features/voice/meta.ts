// A voice message waiting in the message box (a chip beside the attached files, sent with the message as `voice`):
// its length and a small waveform of the levels recorded, kept with the draft (localStorage) like its file.

/** `dur`: seconds; `levels`: 0..1, one per bar of the chip's waveform. */
export type VoiceMeta = { dur: number; levels: number[] }

/** Bars of the chip's waveform. */
export const WAVE_BARS = 28

/** The levels of a recording (one every ~100 ms) brought to `n` bars (the loudest of each slice), 2 decimals. */
export function waveOf(levels: number[], n = WAVE_BARS): number[] {
  if (!levels.length) return Array(n).fill(0)
  const out: number[] = []
  for (let i = 0; i < n; i++) {
    const a = Math.floor((i * levels.length) / n)
    const b = Math.max(a + 1, Math.floor(((i + 1) * levels.length) / n))
    let m = 0
    for (let j = a; j < b && j < levels.length; j++) m = Math.max(m, levels[j])
    out.push(Math.round(Math.min(1, m) * 100) / 100)
  }
  return out
}

/** A stored meta (another version, edited by hand): typed again, or undefined. */
export function readVoiceMeta(v: unknown): VoiceMeta | undefined {
  if (!v || typeof v !== 'object') return undefined
  const m = v as { dur?: unknown; levels?: unknown }
  if (typeof m.dur !== 'number' || !Number.isFinite(m.dur) || m.dur < 0) return undefined
  const levels = Array.isArray(m.levels)
    ? m.levels
        .filter((x): x is number => typeof x === 'number' && Number.isFinite(x))
        .slice(0, 64)
        .map((x) => Math.max(0, Math.min(1, x)))
    : []
  return { dur: m.dur, levels }
}
