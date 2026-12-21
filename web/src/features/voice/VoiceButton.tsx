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
import { Button, Spinner, Tooltip, TooltipContent, TooltipRoot, TooltipTrigger, toast } from '@/components/ui'
import { transcribe, useVoice } from './api'
import { MicError, fmtClock, micUnavailable, useRecorder } from './recorder'
import { LiveSpectrum } from './VoiceChip'
import { waveOf, type VoiceMeta } from './meta'
import { reducedMotion } from '@/lib/presence'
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
  onVoiceMessage?: (file: File, meta: VoiceMeta) => void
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
  const mounted = React.useRef(true)
  React.useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  // The box went away (another page) while recording: the recording is transcribed into its draft, not lost.
  const keepKey = React.useRef(draftKey)
  keepKey.current = draftKey
  const rec = useRecorder({
    maxSeconds: voice?.max_seconds ?? 900,
    onLimit: () => finishRef.current(),
    onUnmount: draftKey ? (blob) => void toDraft(blob, keepKey.current!, t) : undefined,
  })
  const active = rec.state !== 'idle' || phase === 'transcribing'
  const onActiveRef = React.useRef(onActive)
  onActiveRef.current = onActive
  React.useEffect(() => onActiveRef.current?.(active), [active])
  // the row stays a moment after the end, fading out (no jump back to the bar)
  const [leaving, setLeaving] = React.useState(false)
  const was = React.useRef(active)
  React.useEffect(() => {
    if (was.current === active) return
    was.current = active
    if (active || reducedMotion()) return setLeaving(false)
    setLeaving(true)
    const id = setTimeout(() => setLeaving(false), 140)
    return () => clearTimeout(id)
  }, [active])
  const asMessage = !!onVoiceMessage && voice?.settings.direct !== false
  const taken = asMessage && !!voiceTaken && !active
  // the time shown while the row fades out (the recorder is back at 0 by then)
  const shownElapsed = React.useRef(0)
  if (active) shownElapsed.current = rec.elapsed

  const finish = React.useCallback(async () => {
    setPtt(false)
    setSlide(0)
    const levels = rec.levels()
    const blob = await rec.stop()
    if (!blob) return
    if (blob.size < 1200) {
      toast.info(t('voice.tooShort'))
      return
    }
    if (onVoiceMessage && voice?.settings.direct !== false) {
      onVoiceMessage(voiceFile(blob), { dur: Math.round(Math.max(shownElapsed.current, levels.length / 10) * 10) / 10, levels: waveOf(levels) })
      return
    }
    setPhase('transcribing')
    const ctrl = new AbortController()
    abort.current = ctrl
    try {
      const out = await transcribe(blob, { signal: ctrl.signal })
      const text = out.text.trim()
      if (!text) toast.info(t('voice.noSpeech'))
      else if (!mounted.current && draftKey) saveDictation(draftKey, text, t) // the box is gone: into its draft
      else onTranscript(text, !!voice?.settings.auto_send)
    } catch (e) {
      if ((e as Error)?.name !== 'AbortError') toast.error(t('voice.failed'), micErrorText(t, e))
    } finally {
      abort.current = null
      setPhase('idle')
    }
  }, [rec, onTranscript, onVoiceMessage, voice?.settings.auto_send, voice?.settings.direct, t])
  finishRef.current = finish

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
      if (e.key === 'Escape') {
        e.preventDefault()
        cancel()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active, cancel])

  const begin = async () => {
    try {
      await rec.start()
    } catch (e) {
      press.current = null
      setPtt(false)
      toast.error(t('voice.micError'), micErrorText(t, e))
    }
  }

  // Engine off / not ready: muted button that leads to the settings.
  // Settings -> Voice -> "Mic button" off: hidden (a recording under way ends first)
  if (!voice || (voice.settings.mic === false && !active)) return null
  if (!voice.ready) {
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
    press.current = null
    if (!p) {
      if (rec.state === 'recording') void finish() // tap mode: second tap stops
      return
    }
    if (p.id !== e.pointerId) return
    const held = performance.now() - p.at
    if (held > HOLD_MS && rec.state === 'recording')
      void finish() // push-to-talk release
    else setPtt(false) // short tap: keep recording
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
            className={cn(
              'touch-none select-none [-webkit-touch-callout:none] max-md:size-11 max-md:rounded-full max-md:bg-accent max-md:[&_svg]:size-5 max-md:@max-md:size-10!',
              rec.state === 'recording' && 'text-destructive',
              taken && 'opacity-50',
            )}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={() => ptt && cancel()}
            onContextMenu={(e) => e.preventDefault()}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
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
      {(active || leaving) && (
        <RecordingBar
          transcribing={phase === 'transcribing'}
          starting={rec.state === 'starting'}
          leaving={!active}
          asMessage={asMessage}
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

/** The recorder row: over the bottom bar of the box while recording / transcribing (same height, same padding: the
 *  ✓ sits where Send is), the files, quotes and text above stay in view. */
function RecordingBar({
  transcribing,
  starting,
  leaving,
  asMessage,
  elapsed,
  level,
  ptt,
  slide,
  onCancel,
  onStop,
}: {
  transcribing: boolean
  starting: boolean
  leaving: boolean
  asMessage: boolean
  elapsed: number
  level: React.RefObject<number>
  ptt: boolean
  slide: number
  onCancel: () => void
  onStop: () => void
}) {
  const t = useT()
  const stopLabel = asMessage ? t('vchip.finish') : t('voice.stop')
  return (
    <div
      role="status"
      aria-live="polite"
      data-voice-overlay
      className={cn('absolute inset-0 z-10 flex items-center gap-2 rounded-[inherit] bg-card px-1.5 pb-1.5', leaving ? 'mx-rec-out pointer-events-none' : 'mx-rec-in')}
      style={ptt && slide ? { transform: `translateX(${Math.max(slide, -60) / 3}px)` } : undefined}
    >
      <Tooltip content={t('voice.cancel')}>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t('voice.cancel')}
          onClick={onCancel}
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
        <>
          <span className={cn('size-2.5 shrink-0 rounded-full', starting ? 'bg-muted-foreground/40' : 'mx-rec-dot bg-destructive')} aria-hidden />
          <span className="w-11 shrink-0 text-sm font-medium tabular-nums" data-voice-timer>
            {starting ? '…' : fmtClock(elapsed)}
          </span>
          {/* the spectrum takes the room left (the oldest bars are clipped on a phone), the hint only on a wide box */}
          <LiveSpectrum level={level} className="max-w-52 flex-1" />
          <span className="min-w-0 flex-1 truncate text-[12px] text-muted-foreground @max-lg:hidden">
            {starting ? t('voice.allowMic') : ptt ? (asMessage ? t('vchip.releaseHint') : t('voice.releaseHint')) : t('voice.tapHint')}
          </span>
        </>
      )}
      {!transcribing && (
        <Tooltip content={stopLabel}>
          <Button
            size="icon-sm"
            className="ml-auto shrink-0 rounded-lg max-md:size-11 max-md:rounded-full max-md:[&_svg]:size-5 max-md:@max-md:size-10!"
            aria-label={stopLabel}
            onClick={onStop}
            disabled={starting}
            data-voice-finish
          >
            <Check />
          </Button>
        </Tooltip>
      )}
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
