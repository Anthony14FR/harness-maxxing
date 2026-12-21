// Microphone recorder: MediaRecorder (opus/webm, mp4 on Safari) + live level + timer. The level is NOT React state:
// it is read each frame from `levelRef` (LiveSpectrum draws it without re-rendering), and kept every ~100 ms for the
// waveform of the voice chip (`levels()`).
import * as React from 'react'
import { openMic } from './mic'

type RecorderState = 'idle' | 'starting' | 'recording'
type MicProblem = 'insecure' | 'unsupported' | 'denied' | 'no_device' | 'failed'

export class MicError extends Error {
  kind: MicProblem
  constructor(kind: MicProblem, message?: string) {
    super(message || kind)
    this.kind = kind
  }
}

/** Why recording cannot work in this browser (null = it can). */
export function micUnavailable(): MicProblem | null {
  if (typeof window === 'undefined') return 'unsupported'
  if (!window.isSecureContext) return 'insecure'
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') return 'unsupported'
  return null
}

/** What a refused `getUserMedia` means for the user. */
export function toMicError(e: unknown): MicError {
  const name = (e as Error)?.name
  return new MicError(name === 'NotAllowedError' || name === 'SecurityError' ? 'denied' : name === 'NotFoundError' ? 'no_device' : 'failed', (e as Error)?.message)
}

function pickMime(): string {
  const prefs = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4;codecs=mp4a.40.2', 'audio/mp4', 'audio/aac']
  for (const m of prefs) {
    try {
      if (MediaRecorder.isTypeSupported(m)) return m
    } catch {
      /* old Safari throws */
    }
  }
  return ''
}

/**
 * useRecorder({maxSeconds}) → {state, elapsed, levelRef, levels, start, stop, cancel}.
 * `stop()` resolves to the recorded Blob (null if nothing was captured); `cancel()` discards it.
 * Reaching `maxSeconds` (less a second of margin) calls `onLimit` once (the caller usually stops and transcribes).
 * `onInterrupt`: the browser stopped the recording by itself (microphone unplugged...): what was recorded.
 */
export function useRecorder({
  maxSeconds = 900,
  onLimit,
  onUnmount,
  onInterrupt,
}: { maxSeconds?: number; onLimit?: () => void; onUnmount?: (blob: Blob) => void; onInterrupt?: (blob: Blob) => void } = {}) {
  const [state, setState] = React.useState<RecorderState>('idle')
  const [elapsed, setElapsed] = React.useState(0)
  // the live level (0..1), written each frame while recording; `hist`: one value every LEVEL_STEP_MS (the loudest)
  const levelRef = React.useRef(0)
  const hist = React.useRef<number[]>([])
  const rec = React.useRef<MediaRecorder | null>(null)
  const stream = React.useRef<MediaStream | null>(null)
  const chunks = React.useRef<Blob[]>([])
  const ctx = React.useRef<AudioContext | null>(null)
  const raf = React.useRef(0)
  const timer = React.useRef(0)
  const started = React.useRef(0)
  const onLimitRef = React.useRef(onLimit)
  onLimitRef.current = onLimit
  const onUnmountRef = React.useRef(onUnmount)
  onUnmountRef.current = onUnmount
  const onInterruptRef = React.useRef(onInterrupt)
  onInterruptRef.current = onInterrupt
  const stopResolve = React.useRef<((b: Blob | null) => void) | null>(null)
  // the stop under way: a second stop (✓ twice, ✓ then release, the limit) gets the same recording
  const stopping = React.useRef<Promise<Blob | null> | null>(null)
  const cancelled = React.useRef(false)
  // each start() has a number: one still waiting for the permission when a newer one began gives its mic back
  const runs = React.useRef(0)

  const cleanup = React.useCallback(() => {
    cancelAnimationFrame(raf.current)
    window.clearInterval(timer.current)
    stream.current?.getTracks().forEach((tr) => tr.stop())
    stream.current = null
    ctx.current?.close().catch(() => {})
    ctx.current = null
    rec.current = null
    levelRef.current = 0
    setElapsed(0)
    setState('idle')
  }, [])

  // The box goes away while recording (another page): the recording goes to `onUnmount` when it is given (kept, not
  // thrown away), else it is dropped.
  React.useEffect(
    () => () => {
      if (stopping.current) return // a stop under way finishes and hands its recording over (✓ then another page)
      const r = rec.current
      const keep = onUnmountRef.current
      if (keep && r && r.state !== 'inactive') {
        stopResolve.current = (b) => b && keep(b)
        try {
          r.requestData()
        } catch {
          /* ignore */
        }
        try {
          r.stop()
        } catch {
          stopResolve.current = null
          cleanup()
        }
        return
      }
      cancelled.current = true
      try {
        r?.stop()
      } catch {
        /* ignore */
      }
      cleanup()
    },
    [cleanup],
  )

  const start = React.useCallback(async () => {
    const problem = micUnavailable()
    if (problem) throw new MicError(problem)
    if (rec.current) return
    const run = ++runs.current
    setState('starting')
    cancelled.current = false
    let s: MediaStream
    try {
      s = await openMic()
    } catch (e) {
      if (run !== runs.current) return // a newer start() owns the state
      setState('idle')
      throw toMicError(e)
    }
    if (run !== runs.current) {
      s.getTracks().forEach((tr) => tr.stop()) // cancelled then started again: the newer one records, not this one
      return
    }
    if (cancelled.current) {
      s.getTracks().forEach((tr) => tr.stop())
      setState('idle')
      return
    }
    stream.current = s
    const mime = pickMime()
    let r: MediaRecorder
    try {
      r = new MediaRecorder(s, mime ? { mimeType: mime, audioBitsPerSecond: 32000 } : undefined)
    } catch (e) {
      cleanup()
      throw new MicError('failed', (e as Error)?.message)
    }
    chunks.current = []
    hist.current = []
    r.ondataavailable = (ev) => {
      if (ev.data && ev.data.size) chunks.current.push(ev.data)
    }
    r.onstop = () => {
      const type = r.mimeType || mime || 'audio/webm'
      const blob = chunks.current.length ? new Blob(chunks.current, { type }) : null
      chunks.current = []
      const res = stopResolve.current
      stopResolve.current = null
      stopping.current = null
      cleanup()
      if (res) res(cancelled.current ? null : blob)
      else if (!cancelled.current && blob) onInterruptRef.current?.(blob) // stopped by the browser, not by us
    }
    rec.current = r
    try {
      r.start(250)
    } catch (e) {
      cleanup()
      throw new MicError('failed', (e as Error)?.message)
    }
    started.current = performance.now()
    setElapsed(0)
    setState('recording')
    let limited = false
    timer.current = window.setInterval(() => {
      const sec = (performance.now() - started.current) / 1000
      setElapsed(sec)
      // once, a second early: the encoded file stays under the server's limit
      if (sec >= Math.max(1, maxSeconds - 1) && !limited) {
        limited = true
        onLimitRef.current?.()
      }
    }, 200)
    // Live level (RMS of the waveform), each frame, smoothed (fast rise, slow fall); the loudest of each step kept.
    try {
      const AC = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      const ac = new AC()
      ctx.current = ac
      const an = ac.createAnalyser()
      an.fftSize = 512
      ac.createMediaStreamSource(s).connect(an)
      const buf = new Uint8Array(an.fftSize)
      let last = performance.now()
      let peak = 0
      const tick = (now: number) => {
        raf.current = requestAnimationFrame(tick)
        an.getByteTimeDomainData(buf)
        let sum = 0
        for (let i = 0; i < buf.length; i++) {
          const v = (buf[i] - 128) / 128
          sum += v * v
        }
        const v = Math.min(1, Math.sqrt(sum / buf.length) * 4)
        const level = Math.max(v, levelRef.current * 0.88)
        levelRef.current = level
        peak = Math.max(peak, v)
        // a hidden tab gets no frames: the steps missed take the level of the next one
        while (now - last >= LEVEL_STEP_MS) {
          hist.current.push(Math.round(peak * 100) / 100)
          last += LEVEL_STEP_MS
          if (now - last < LEVEL_STEP_MS) peak = 0
        }
      }
      raf.current = requestAnimationFrame(tick)
    } catch {
      /* no meter: recording still works */
    }
  }, [cleanup, maxSeconds])

  const stop = React.useCallback((): Promise<Blob | null> => {
    if (stopping.current) return stopping.current
    const r = rec.current
    if (!r || r.state === 'inactive') {
      cancelled.current = true // a start() still waiting for permission is aborted
      cleanup()
      return Promise.resolve(null)
    }
    const p = new Promise<Blob | null>((resolve) => {
      stopResolve.current = resolve
      try {
        r.requestData()
      } catch {
        /* ignore */
      }
      try {
        r.stop()
      } catch {
        stopResolve.current = null
        stopping.current = null
        cleanup()
        resolve(null)
      }
    })
    if (stopResolve.current) stopping.current = p
    return p
  }, [cleanup])
  /** Seconds since the recording started, now (the shown `elapsed` lags up to 200 ms). */
  const elapsedNow = React.useCallback(() => (rec.current ? (performance.now() - started.current) / 1000 : 0), [])

  const cancel = React.useCallback(() => {
    cancelled.current = true
    const r = rec.current
    if (r && r.state !== 'inactive') r.stop()
    else cleanup()
  }, [cleanup])

  /** The levels kept so far (one every LEVEL_STEP_MS): read at stop, for the waveform of the voice chip. */
  const levels = React.useCallback(() => hist.current.slice(), [])

  return { state, elapsed, elapsedNow, levelRef, levels, start, stop, cancel }
}

const LEVEL_STEP_MS = 100

export function fmtClock(sec: number): string {
  const s = Math.floor(sec)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
