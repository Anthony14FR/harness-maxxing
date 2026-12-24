// Composer mic button. Tap = start, tap again (or ✓) = stop; long-press = push-to-talk (release to stop,
// slide left to cancel); Esc / ✕ cancels. With the "send right away" setting (default) the recording goes to
// `onVoiceMessage` as it is: a voice chip in the box, sent with the message (the server transcribes it); otherwise
// it is transcribed here and the transcript is handed to `onTranscript` (inserted at the cursor for review, or sent
// with "send automatically"). While recording/transcribing, the recorder row covers the bottom bar of the box only
// (MessageBox: the bar is `relative`): the files, quotes and text stay in view.
import * as React from 'react'
import { useNavigate } from 'react-router'
import { Check, Mic, X } from 'lucide-react'
import { cn, copyText } from '@/lib/utils'
import { useT, type TFn } from '@/i18n'
import { errorMessage, isApiError } from '@/lib/api'
import { appendDraft } from '@/lib/drafts'
import { sendsAll, voiceEnd, type VoiceEnd } from './end'
import { Button, Spinner, Tooltip, TooltipContent, TooltipRoot, TooltipTrigger, toast } from '@/components/ui'
import { transcribe, useVoice } from './api'
import { MicError, fmtClock, micUnavailable, useRecorder } from './recorder'
import { LiveSpectrum } from './VoiceChip'
import { waveOf, type VoiceMeta } from './meta'
import { busyEnd, busyStart } from '@/lib/busy'
import { currentZone } from '@/lib/useWorkspaceTime'
import { fileStamp } from '@/lib/workspaceTime'

const HOLD_MS = 350 // a press longer than this is push-to-talk
const CANCEL_SLIDE_PX = 80 // slide left while holding = cancel

/** The recording as a file named like a voice note (voice-YYYYMMDD-HHMMSS.webm), in the topic's attachments. */
function voiceFile(blob: Blob): File {
  const type = blob.type || 'audio/webm'
  const ext = type.includes('mp4') || type.includes('aac') ? 'm4a' : type.includes('ogg') ? 'ogg' : type.includes('wav') ? 'wav' : 'webm'
  const stamp = fileStamp(Date.now() / 1000, currentZone()) // the time of the workspace zone, as every file of the workspace
  return new File([blob], `voice-${stamp}.${ext}`, { type: type.split(';')[0] })
}

export function micErrorText(t: TFn, e: unknown): string {
  if (e instanceof MicError) {
    if (e.kind === 'insecure') return t('voice.err.insecure')
    if (e.kind === 'unsupported') return t('voice.err.unsupported')
    if (e.kind === 'denied') return t('voice.err.denied')
    if (e.kind === 'no_device') return t('voice.err.noDevice')
    return t('voice.err.mic')
  }
  if (isApiError(e, 'empty_audio')) return t('voice.err.empty')
  if (isApiError(e, 'too_long')) return t('voice.err.tooLong')
  return errorMessage(e)
}

/** Adds a dictation to the draft of `key`; the browser cannot keep it (storage full): shown, with Copy, not lost. */
function saveDictation(key: string, text: string, t: TFn) {
  if (appendDraft(key, text)) return
  toast.action(t('voice.draftNotSaved'), text, { label: t('common.copy'), onClick: () => void copyText(text) }, Infinity)
}

/** A recording whose box went away: transcribed, then added to the box's draft. */
async function toDraft(blob: Blob, key: string, t: TFn) {
  if (blob.size < 1200) return
  try {
    const text = (await transcribe(blob)).text.trim()
    if (text) saveDictation(key, text, t)
  } catch (e) {
    toast.error(t('voice.failed'), micErrorText(t, e))
  }
}

export function VoiceButton({
  onTranscript,
  onVoiceMessage,
  disabled,
  draftKey,
  voiceTaken,
  onActive,
}: {
  onTranscript: (text: string, autoSend: boolean) => void
  /** The recording as a voice message (a chip of the box, sent with the message). */
  onVoiceMessage?: (file: File, meta: VoiceMeta, instant: boolean) => void
  disabled?: boolean
  /** The box already holds a voice message (one per message): a new recording would have nowhere to go, the mic waits. */
  voiceTaken?: boolean
  /** Recording or transcribing (the box does not send meanwhile). */
  onActive?: (on: boolean) => void
  /** The draft of the box (`mx-draft:<key>`): a dictation that ends once the box is gone (another page) lands there. */
  draftKey?: string
}) {
  const t = useT()
  const navigate = useNavigate()
  const { data: voice } = useVoice()
  const [phase, setPhase] = React.useState<'idle' | 'transcribing'>('idle')
  const [ptt, setPtt] = React.useState(false)
  const [slide, setSlide] = React.useState(0)
  const abort = React.useRef<AbortController | null>(null)
  const press = React.useRef<{ at: number; x: number; id: number } | null>(null)
  const finishRef = React.useRef<() => void>(() => {})
  const bar = React.useRef<HTMLDivElement>(null)
  const mounted = React.useRef(true)
  React.useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  // the latest callbacks of the box: a transcript or a recording that ends later goes to the box as it is THEN
  const live = React.useRef({ onTranscript, onVoiceMessage })
  live.current = { onTranscript, onVoiceMessage }
  const asMessage = !!onVoiceMessage && voice?.settings.direct !== false
  // what this recording becomes, decided when it starts (a settings change meanwhile does not change it)
  const mode = React.useRef(asMessage)
  const end = React.useRef<VoiceEnd>(voiceEnd(asMessage, voice?.settings))
  const instant = React.useRef(false)
  const keepKey = React.useRef(draftKey)
  keepKey.current = draftKey
  /** A recording that ended: a voice chip (direct mode), else transcribed (into the box, or its draft once it is gone). */
  const deliver = (blob: Blob, levels: number[], dur: number, confirmed = false) => {
    if (blob.size < 1200) {
      if (mounted.current) toast.info(t('voice.tooShort'))
      return false
    }
    const send = live.current.onVoiceMessage
    if (mode.current && send) {
      send(voiceFile(blob), { dur: Math.round(Math.max(dur, levels.length / 10) * 10) / 10, levels: waveOf(levels) }, confirmed && instant.current && mounted.current)
      return false
    }
    return true // to transcribe
  }
  const rec = useRecorder({
    maxSeconds: voice?.max_seconds ?? 900,
    onLimit: () => finishRef.current(),
    // The box went away (another page) while recording: a voice chip lands in its draft, a dictation is transcribed
    // into it - never lost.
    onUnmount: draftKey ? (blob) => void (deliver(blob, rec.levels(), shownElapsed.current) && toDraft(blob, keepKey.current!, t)) : undefined,
    // the browser stopped it (microphone gone): what was recorded is kept as if ✓ was pressed
    onInterrupt: (blob) => void after(blob, rec.levels(), shownElapsed.current),
  })
  const active = rec.state !== 'idle' || phase === 'transcribing'
  const onActiveRef = React.useRef(onActive)
  onActiveRef.current = onActive
  React.useEffect(() => onActiveRef.current?.(active), [active])
  // Recording: the page is busy (an update does not reload it), and the wake word lets the microphone go.
  React.useEffect(() => {
    if (!active) return
    busyStart()
    let on = true
    let held = false
    void import('./call/wake').then((w) => {
      if (!on) return
      held = true
      w.holdWake()
    })
    return () => {
      busyEnd()
      on = false
      if (held) void import('./call/wake').then((w) => w.releaseWake())
    }
  }, [active])
  // The row stays a moment after the end, as it last was (no jump back to the bar, no click falling on Send).
  const [leaving, setLeaving] = React.useState(false)
  const was = React.useRef(active)
  const shown = React.useRef({ transcribing: false, starting: false, mode: asMessage, end: end.current })
  if (active) shown.current = { transcribing: phase === 'transcribing', starting: rec.state === 'starting', mode: mode.current, end: end.current }
  React.useEffect(() => {
    if (was.current === active) return
    was.current = active
    if (active) return setLeaving(false)
    setLeaving(true)
    const id = setTimeout(() => setLeaving(false), 140)
    return () => clearTimeout(id)
  }, [active])
  const taken = asMessage && !!voiceTaken && !active
  // the time shown while the row fades out (the recorder is back at 0 by then)
  const shownElapsed = React.useRef(0)
  if (active) shownElapsed.current = rec.elapsed

  // Transcribes a dictation (direct mode off) into the box, or its draft once the box is gone.
  const after = async (blob: Blob, levels: number[], dur: number, confirmed = false) => {
    if (!deliver(blob, levels, dur, confirmed)) return
    setPhase('transcribing')
    const ctrl = new AbortController()
    abort.current = ctrl
    try {
      const out = await transcribe(blob, { signal: ctrl.signal })
      const text = out.text.trim()
      if (!text) toast.info(t('voice.noSpeech'))
      else if (!mounted.current && draftKey) saveDictation(draftKey, text, t) // the box is gone: into its draft
      else live.current.onTranscript(text, end.current === 'text')
    } catch (e) {
      if ((e as Error)?.name !== 'AbortError') toast.error(t('voice.failed'), micErrorText(t, e))
    } finally {
      abort.current = null
      setPhase('idle')
    }
  }
  // ✓, a push-to-talk release, the limit: one finish per recording (a second one would get nothing)
  const finishing = React.useRef(false)
  const finish = async () => {
    if (finishing.current) return
    finishing.current = true
    setPtt(false)
    setSlide(0)
    try {
      const levels = rec.levels()
      const dur = rec.elapsedNow()
      const blob = await rec.stop()
      if (blob) await after(blob, levels, dur, true)
    } finally {
      finishing.current = false
    }
  }
  finishRef.current = () => void finish()

  const cancel = React.useCallback(() => {
    press.current = null
    setPtt(false)
    setSlide(0)
    abort.current?.abort()
    rec.cancel()
  }, [rec])

  React.useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      // the recorder in sight only (a hidden column keeps its own), once
      if (e.key !== 'Escape' || e.defaultPrevented || bar.current?.checkVisibility?.() === false) return
      e.preventDefault()
      cancel()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active, cancel])

  // While the row covers the bar, the controls under it are out of reach of Tab and screen readers (the mic stays:
  // it holds the push-to-talk pointer).
  React.useEffect(() => {
    const row = bar.current?.parentElement?.closest('.\\@container')
    if (!active || !row) return
    const hidden = Array.from(row.querySelectorAll<HTMLElement>('button, a[href], input, select, [tabindex]')).filter((el) => !bar.current?.contains(el) && !el.hasAttribute('data-voice-button') && !el.inert)
    hidden.forEach((el) => (el.inert = true))
    return () => hidden.forEach((el) => (el.inert = false))
  }, [active])

  const begin = async () => {
    mode.current = asMessage
    end.current = voiceEnd(asMessage, voice?.settings)
    instant.current = voice?.settings.send_recording === true
    try {
      await rec.start()
    } catch (e) {
      press.current = null
      setPtt(false)
      toast.error(t('voice.micError'), micErrorText(t, e))
    }
  }

  // Engine off / not ready: muted button that leads to the settings (a recording under way keeps its controls).
  // Settings -> Voice -> "Mic button" off: hidden (a recording under way ends first)
  if (!voice || (voice.settings.mic === false && !active)) return null
  if (!voice.ready && !active) {
    const hint = voice.reason === 'off' ? t('voice.offHint') : t('voice.notReadyHint')
    return (
      <Tooltip content={hint}>
        <Button variant="ghost" size="icon-sm" aria-label={hint} className="text-muted-foreground/60" onClick={() => navigate('/settings/voice')}>
          <Mic />
        </Button>
      </Tooltip>
    )
  }

  const onPointerDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (e.button !== 0 || disabled || phase === 'transcribing') return
    if (taken) {
      toast.info(t('vchip.oneVoice'))
      return
    }
    if (rec.state === 'recording') return // second tap → handled on pointerup
    const problem = micUnavailable()
    if (problem) {
      toast.error(t('voice.micError'), micErrorText(t, new MicError(problem)))
      return
    }
    e.currentTarget.setPointerCapture?.(e.pointerId)
    press.current = { at: performance.now(), x: e.clientX, id: e.pointerId }
    void begin()
  }
  const onPointerMove = (e: React.PointerEvent) => {
    const p = press.current
    if (!p || p.id !== e.pointerId) return
    if (!ptt && performance.now() - p.at > HOLD_MS) setPtt(true)
    const dx = Math.min(0, e.clientX - p.x)
    setSlide(dx)
    if (dx < -CANCEL_SLIDE_PX) cancel()
  }
  const onPointerUp = (e: React.PointerEvent) => {
    const p = press.current
    if (p && p.id !== e.pointerId) return // another finger: the press goes on
    press.current = null
    if (!p) {
      if (rec.state === 'recording') void finish() // tap mode: second tap stops
      return
    }
    const held = performance.now() - p.at
    if (held > HOLD_MS && rec.state === 'recording') void finish() // push-to-talk release
    else if (held > HOLD_MS && rec.state === 'starting') cancel() // released before the microphone came: nothing records
    else setPtt(false) // short tap: keep recording
  }
  const onPointerCancel = (e: React.PointerEvent) => {
    // the press was taken away (scroll, another app, the system): a hold ends with nothing recorded
    if (press.current?.id === e.pointerId || ptt) cancel()
  }

  return (
    <>
      {/* Same element for the whole press (a remount would lose the pointer capture of push-to-talk). */}
      <TooltipRoot open={active ? false : undefined}>
        <TooltipTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label={rec.state === 'recording' ? t('voice.stop') : taken ? t('vchip.oneVoice') : t('voice.record')}
            aria-pressed={rec.state === 'recording'}
            disabled={disabled}
            aria-disabled={taken || undefined}
            data-voice-button
            data-own-swipe=""
            className={cn(
              'touch-none select-none [-webkit-touch-callout:none] max-md:size-11 max-md:rounded-full max-md:bg-accent max-md:[&_svg]:size-5 max-md:@max-md:size-10!',
              rec.state === 'recording' && 'text-destructive',
              taken && 'opacity-50',
            )}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerCancel}
            onContextMenu={(e) => e.preventDefault()}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                if (e.repeat) return // a key held down starts or stops once
                if (rec.state === 'recording') void finish()
                else if (rec.state === 'idle' && phase === 'idle' && !taken) void begin()
              }
            }}
          >
            <Mic />
          </Button>
        </TooltipTrigger>
        <TooltipContent>{taken ? t('vchip.oneVoice') : t('voice.record')}</TooltipContent>
      </TooltipRoot>
      {(active || leaving || was.current) && (
        <RecordingBar
          barRef={bar}
          transcribing={shown.current.transcribing}
          starting={shown.current.starting}
          leaving={!active}
          end={shown.current.end}
          elapsed={active ? rec.elapsed : shownElapsed.current}
          level={rec.levelRef}
          ptt={ptt}
          slide={slide}
          onCancel={cancel}
          onStop={() => void finish()}
        />
      )}
    </>
  )
}

/** The recorder row: over the bottom bar of the box while recording / transcribing, its controls on the bar's last
 *  line (same height, same padding: the ✓ sits where Send is), the files, quotes and text above stay in view. */
function RecordingBar({
  barRef,
  transcribing,
  starting,
  leaving,
  end,
  elapsed,
  level,
  ptt,
  slide,
  onCancel,
  onStop,
}: {
  barRef: React.Ref<HTMLDivElement>
  transcribing: boolean
  starting: boolean
  leaving: boolean
  end: VoiceEnd
  elapsed: number
  level: React.RefObject<number>
  ptt: boolean
  slide: number
  onCancel: () => void
  onStop: () => void
}) {
  const t = useT()
  const stopLabel = sendsAll(end) ? t('voice.stopSend') : end === 'attach' ? t('vchip.finish') : t('voice.stop')
  return (
    <div
      ref={barRef}
      role="status"
      aria-live="polite"
      data-voice-overlay
      data-own-swipe=""
      // while it fades out it still takes the clicks: a second click on ✓ never lands on Send under it
      className={cn('absolute inset-0 z-10 flex items-end rounded-[inherit] bg-card px-1.5 pb-1.5', leaving ? 'mx-rec-out' : 'mx-rec-in')}
    >
      <div className="flex h-8 w-full min-w-0 items-center gap-2 max-md:h-11 max-md:@max-md:h-10">
        <Tooltip content={t('voice.cancel')}>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t('voice.cancel')}
            onClick={leaving ? undefined : onCancel}
            className="shrink-0 max-md:size-11 max-md:rounded-full max-md:[&_svg]:size-5 max-md:@max-md:size-10!"
          >
            <X />
          </Button>
        </Tooltip>
        {transcribing ? (
          <span className="flex min-w-0 flex-1 items-center gap-2 text-sm text-muted-foreground">
            <Spinner className="size-4" /> {t('voice.transcribing')}
          </span>
        ) : (
          // sliding to cancel moves only this part (the ✕ and ✓ stay where they are)
          <span className="flex min-w-0 flex-1 items-center gap-2" style={ptt && slide ? { transform: `translateX(${Math.max(slide, -60) / 3}px)` } : undefined}>
            <span className={cn('size-2.5 shrink-0 rounded-full', starting ? 'bg-muted-foreground/40' : 'mx-rec-dot bg-destructive')} aria-hidden />
            <span className="w-11 shrink-0 text-sm font-medium tabular-nums" data-voice-timer>
              {starting ? '…' : fmtClock(elapsed)}
            </span>
            {/* the spectrum takes the room left (the oldest bars are clipped on a phone), the hint only on a wide box */}
            <LiveSpectrum level={level} className="max-w-52 flex-1" />
            <span className="min-w-0 flex-1 truncate text-[12px] text-muted-foreground @max-lg:hidden">
              {starting ? t('voice.allowMic') : ptt ? (sendsAll(end) ? t('voice.releaseSend') : end === 'attach' ? t('vchip.releaseHint') : t('voice.releaseHint')) : t('voice.tapHint')}
            </span>
          </span>
        )}
        {!transcribing && (
          <Tooltip content={stopLabel}>
            <Button
              size="icon-sm"
              className="ml-auto shrink-0 rounded-lg max-md:size-11 max-md:rounded-full max-md:[&_svg]:size-5 max-md:@max-md:size-10!"
              aria-label={stopLabel}
              onClick={leaving ? undefined : onStop}
              disabled={starting}
              data-voice-finish
            >
              <Check />
            </Button>
          </Tooltip>
        )}
      </div>
    </div>
  )
}

const BARS = 12
export function LevelMeter({ level, className }: { level: number; className?: string }) {
  // Rolling history of levels → a small waveform.
  const hist = React.useRef<number[]>(Array(BARS).fill(0))
  hist.current = [...hist.current.slice(1), level]
  return (
    <span className={cn('flex h-6 shrink-0 items-center gap-[3px]', className)} aria-hidden data-voice-level={level.toFixed(2)}>
      {hist.current.map((v, i) => (
        <span key={i} className="w-[3px] rounded-full bg-primary/80 transition-[height] duration-75" style={{ height: `${Math.max(3, Math.round(v * 24))}px` }} />
      ))}
    </span>
  )
}
