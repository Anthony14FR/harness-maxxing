// The voice message waiting in the message box: a chip beside the attached files (play / pause, its waveform, its
// length, upload progress, remove), and the live spectrum of the recorder row. Both are drawn without React state per
// frame: the spectrum moves its bars from a requestAnimationFrame loop (transform only), the chip's waveform only
// changes while it plays.
import * as React from 'react'
import { Pause, Play, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useT } from '@/i18n'
import { fileRawUrl } from '@/lib/queries/files'
import { reducedMotion } from '@/lib/presence'
import type { Att } from '@/features/composer/AttachmentChip'
import { fmtClock } from './recorder'

const STEP_MS = 90 // a new bar enters every STEP_MS
const PITCH = 5 // bar (3 px) + gap (2 px)

/** The level of the microphone as a small spectrum scrolling to the left (newest bar on the right). `level`: read
 *  each frame (useRecorder's `levelRef`). Narrow width: the box clips the oldest bars. */
export function LiveSpectrum({ level, bars = 40, className }: { level: React.RefObject<number>; bars?: number; className?: string }) {
  const strip = React.useRef<HTMLSpanElement>(null)
  React.useEffect(() => {
    const el = strip.current
    if (!el) return
    const nodes = Array.from(el.children) as HTMLElement[]
    const vals = new Array<number>(nodes.length).fill(0)
    const still = reducedMotion()
    const draw = (i: number, v: number) => (nodes[i].style.transform = `scaleY(${Math.max(0.12, Math.min(1, v))})`)
    nodes.forEach((_, i) => draw(i, 0))
    let last = performance.now()
    let peak = 0
    let raf = 0
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick)
      peak = Math.max(peak, level.current ?? 0)
      // reduced motion: no sliding, and the bars change only 4 times a second
      const step = still ? 250 : STEP_MS
      if (now - last >= step) {
        last = now - Math.min(step, now - last - step) // keeps the pace, never piles up after a pause
        vals.shift()
        vals.push(peak)
        peak = 0
        for (let i = 0; i < vals.length; i++) draw(i, vals[i])
      }
      if (still) return
      // the newest bar grows while it slides in: the strip moves one bar every STEP_MS, at display rate
      draw(vals.length - 1, Math.max(vals[vals.length - 1], peak))
      const phase = Math.min(1, (now - last) / STEP_MS)
      el.style.transform = `translateX(${((1 - phase) * PITCH).toFixed(2)}px)`
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [level, bars])
  return (
    <span className={cn('flex h-6 min-w-0 justify-end overflow-hidden', className)} aria-hidden data-voice-level>
      <span ref={strip} className="flex h-full shrink-0 items-center gap-[2px] will-change-transform">
        {Array.from({ length: bars + 1 }, (_, i) => (
          <span key={i} className="h-full w-[3px] origin-center rounded-full bg-primary/80" style={{ transform: 'scaleY(0.12)' }} />
        ))}
      </span>
    </span>
  )
}

/** A static waveform (the levels of a recording); `progress` 0..1 colors the part already played. */
export function Waveform({ levels, progress = 0, className }: { levels: number[]; progress?: number; className?: string }) {
  const n = levels.length
  return (
    <span className={cn('flex h-4 items-center gap-px', className)} aria-hidden>
      {levels.map((v, i) => (
        <span
          key={i}
          className={cn('w-[2px] shrink-0 rounded-full transition-colors', n && (i + 0.5) / n <= progress ? 'bg-primary' : 'bg-muted-foreground/50')}
          style={{ height: `${Math.max(15, Math.round(Math.min(1, v) * 100))}%` }}
        />
      ))}
    </span>
  )
}

/** The voice message of the message being written (an attachment with `voice`): played from the recording while it
 *  uploads, then from the server. Same shell as the other attachment chips. */
export function VoiceChip({ att, onRemove }: { att: Att; onRemove: () => void }) {
  const t = useT()
  const audio = React.useRef<HTMLAudioElement>(null)
  const [playing, setPlaying] = React.useState(false)
  const [at, setAt] = React.useState(0)
  const meta = att.voice!
  // the uploaded file first: the recording in the page (`preview`) may have been let go since (another page, a send)
  // ...but a recording being heard keeps its own source until the pause or the end: changing `src` mid-play makes the
  // browser drop the sound and reset it (`emptied`, no `pause`). The copy in the page is let go only at the send.
  const want = att.path ? fileRawUrl(att.path) : att.preview || undefined
  const kept = React.useRef(want)
  if (!playing || !kept.current) kept.current = want
  const src = kept.current
  const done = !!att.path
  const toggle = () => {
    const a = audio.current
    if (!a) return
    if (a.paused) void a.play().catch(() => setPlaying(false))
    else a.pause()
  }
  const known = audio.current?.duration
  const dur = meta.dur || (known && Number.isFinite(known) ? known : 0) // a WebM being played may say Infinity
  return (
    <div
      className={cn(
        'mx-chip-in group relative flex h-12 items-center gap-2 overflow-hidden rounded-lg border bg-background pr-7 pl-1 pointer-coarse:pr-10',
        att.error && 'border-destructive/50',
      )}
      data-testid="voice-chip"
    >
      <button
        type="button"
        onClick={toggle}
        disabled={!src}
        aria-label={playing ? t('voice.pause') : t('voice.listen')}
        className={cn(
          'flex size-10 shrink-0 items-center justify-center rounded-md bg-primary/15 text-primary transition-colors hover:bg-primary/25 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:opacity-60',
          playing && 'bg-primary text-primary-foreground hover:bg-primary/90',
        )}
      >
        {playing ? <Pause className="size-4 fill-current" /> : <Play className="size-4 fill-current" />}
      </button>
      {src && (
        <audio
          ref={audio}
          src={src}
          preload="none"
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onEmptied={() => {
            setPlaying(false)
            setAt(0)
          }}
          onTimeUpdate={(e) => setAt(e.currentTarget.currentTime)}
          onEnded={() => {
            setPlaying(false)
            setAt(0)
          }}
        />
      )}
      <span className="pointer-events-none grid min-w-0 gap-0.5 text-xs leading-tight">
        <Waveform levels={meta.levels} progress={dur ? at / dur : 0} />
        <span className={cn('truncate text-[11px] tabular-nums', att.error ? 'text-destructive' : 'text-muted-foreground')}>
          {att.error
            ? t('common.failed')
            : playing || at
              ? `${fmtClock(at)} / ${fmtClock(dur)}`
              : done || att.progress < 0
                ? fmtClock(dur)
                : `${fmtClock(dur)} · ${Math.round(att.progress * 100)} %`}
        </span>
      </span>
      {!done && !att.error && att.progress >= 0 && (
        <span className="absolute bottom-0 left-0 h-0.5 bg-primary transition-[width]" style={{ width: `${Math.round(att.progress * 100)}%` }} />
      )}
      <button
        type="button"
        onClick={onRemove}
        aria-label={t('common.remove')}
        className="absolute top-1 right-1 z-10 flex size-5 items-center justify-center rounded-md text-muted-foreground pointer-coarse:top-0 pointer-coarse:right-0 pointer-coarse:h-full pointer-coarse:w-10 pointer-coarse:rounded-none before:absolute before:-inset-2.5 before:content-[''] hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        <X className="size-3.5" />
      </button>
    </div>
  )
}
