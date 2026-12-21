// Voice settings blocks, shared by Settings → Voice and the onboarding (light version).
import * as React from 'react'
import { Link } from 'react-router'
import { Check, Cpu, Download, Mic, Square, Trash2, X } from 'lucide-react'
import { useT } from '@/i18n'
import { Badge, Button, ProgressBar, SecretInput, Select, Spinner, confirm, toast } from '@/components/ui'
import { Callout, SettingRow } from '@/features/common'
import {
  VOICE_LANGUAGES,
  transcribe,
  useSaveVoiceKey,
  useVoice,
  useTranscriptionModels,
  useVoiceDeleteModel,
  useVoiceInstall,
  useVoiceSettings,
  type Transcript,
  type VoiceEngine,
  type VoiceStatus,
} from './api'
import { micId, setMicId, useMics } from './mic'
import { fmtClock, micUnavailable, toMicError, useRecorder } from './recorder'
import { micErrorText } from './VoiceButton'
import { LiveSpectrum } from './VoiceChip'

export function EngineChoice({ status, compact }: { status: VoiceStatus; compact?: boolean }) {
  const t = useT()
  const save = useVoiceSettings()
  const install = useVoiceInstall()
  const engine = status.settings.engine
  const catalog = useTranscriptionModels(!!status.keys.openrouter)
  const providers = ['openrouter', 'openai', 'groq'] as const
  const missing = providers.filter((p) => !status.keys[p])
  const current = status.settings.openrouter_model || 'openai/gpt-4o-mini-transcribe'
  const models = new Map([
    ['openai/gpt-4o-mini-transcribe', 'GPT-4o Mini Transcribe'],
    ['openai/whisper-large-v3-turbo', 'Whisper Large V3 Turbo'],
  ])
  if (catalog.data?.length) models.clear()
  for (const m of catalog.data || []) models.set(m.id, m.name)
  if (engine === 'openrouter' && !models.has(current)) models.set(current, current)
  const options = [
    { value: 'off', label: t('voice.engine.off') },
    ...status.local.models.map((m) => ({
      value: m.id,
      label: `Whisper ${m.id} · ${t('voice.engine.local')} · ${m.present ? '✓' : m.size_mb + ' MB ↓'}`,
      disabled: status.install.state === 'running',
    })),
    ...providers.flatMap((p) => {
      if (!status.keys[p] && engine !== p) return []
      const suffix = status.keys[p] ? '' : ' · ' + t('vmode.set.noKey')
      if (p === 'openrouter')
        return Array.from(status.keys[p] ? models : new Map([[current, current]]), ([id, name]) => ({ value: id, label: `${name} · OpenRouter${suffix}`, disabled: !status.keys[p] }))
      return [{ value: p as string, label: (p === 'groq' ? 'Whisper Large V3 Turbo · Groq' : 'GPT-4o Mini Transcribe · OpenAI') + suffix, disabled: !status.keys[p] }]
    }),
  ]
  const pick = (value: string) => {
    const local = status.local.models.find((m) => m.id === value)
    const e = local ? 'local' : value.includes('/') ? 'openrouter' : value as VoiceEngine
    save.mutate(
      local ? { engine: 'local', model: local.id } : e === 'openrouter' ? { engine: e, openrouter_model: value } : { engine: e },
      {
        onSuccess: () => {
          // Local: install / download in the background right away (progress shown below).
          if (local && (!status.local.installed || !local.present) && status.install.state !== 'running')
            install.mutate(local.id)
        },
      },
    )
  }
  return (
    <div className="grid min-w-0 gap-3">
      <Select className="w-full min-w-0" aria-label={t('voice.engine')}
        value={engine === 'local' ? status.settings.model : engine === 'openrouter' ? current : engine} onValueChange={pick} options={options} />
      {!compact && missing.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-muted-foreground">{t('voice.addConnection')}</summary>
          {missing.map((p) => (
            <details key={p} className="mt-3 pl-3">
              <summary className="mb-2 cursor-pointer">{p === 'openrouter' ? 'OpenRouter' : t(`voice.engine.${p}`)}</summary>
              <ApiEngine status={status} engine={p} />
            </details>
          ))}
        </details>
      )}
    </div>
  )
}

/** Local engine: install state, model choice, download progress. */
export function LocalEngine({ status }: { status: VoiceStatus }) {
  const t = useT()
  const install = useVoiceInstall()
  const del = useVoiceDeleteModel()
  const job = status.install
  const running = job.state === 'running'
  const model = status.settings.model
  const present = status.local.models.find((m) => m.id === model)?.present
  return (
    <div className="grid gap-4">
      <p className="flex items-center gap-2 text-[13px] text-muted-foreground">
        <Cpu className="size-4" />{' '}
        {t('voice.server', {
          cpus: status.local.cpus,
          ram: status.local.ram_gb,
        })}
      </p>
      {running ? (
        <div className="grid gap-2 rounded-lg border p-3.5" data-voice-install>
          <div className="flex items-center gap-2 text-sm font-medium">
            <Spinner className="size-4" /> {job.step === 'deps' ? t('voice.installing') : t('voice.downloading', { model: job.model || model })}
          </div>
          {job.step === 'model' && job.progress != null ? (
            <ProgressBar value={job.progress * 100} label={t('voice.downloading', { model: job.model || model })} />
          ) : (
            <ProgressBar value={15} className="animate-pulse" />
          )}
          <p className="text-[12px] text-muted-foreground">{job.step === 'model' && job.progress != null ? `${Math.round(job.progress * 100)} %` : t('voice.installHint')}</p>
        </div>
      ) : !status.local.installed || !present ? (
        <Callout
          tone={job.state === 'error' ? 'error' : 'info'}
          title={!status.local.installed ? t('voice.notInstalled') : t('voice.modelMissing', { model })}
          action={
            <Button size="sm" onClick={() => install.mutate(undefined)} loading={install.isPending}>
              <Download /> {!status.local.installed ? t('voice.install') : t('voice.download')}
            </Button>
          }
        >
          {job.state === 'error' ? job.error : !status.local.installed ? t('voice.notInstalledDesc') : t('voice.modelMissingDesc')}
        </Callout>
      ) : (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <Check className="size-4 text-success" /> {t('voice.modelReady', { model })}
          <Button
            variant="ghost"
            size="sm"
            className="ml-auto text-muted-foreground"
            loading={del.isPending}
            onClick={async () => {
              if (
                await confirm({
                  title: t('voice.deleteModel', { model }),
                  description: t('voice.deleteModelDesc'),
                  destructive: true,
                  confirmText: t('common.delete'),
                })
              )
                del.mutate(model)
            }}
          >
            <Trash2 /> {t('voice.deleteModel', { model })}
          </Button>
        </div>
      )}
    </div>
  )
}

/** Groq / OpenAI: API key (stored in the Keys vault). */
export function ApiEngine({ status, engine }: { status: VoiceStatus; engine: 'groq' | 'openai' | 'openrouter' }) {
  const t = useT()
  const [value, setValue] = React.useState('')
  const saveKey = useSaveVoiceKey()
  const name = status.key_names[engine]
  const has = status.keys[engine]
  return (
    <div className="grid gap-3">
      <p className="text-[13px] text-muted-foreground">{engine === 'openrouter' ? 'OpenRouter · OPENROUTER_API_KEY' : t(`voice.${engine}.how` as 'voice.groq.how')}</p>
      {has && (
        <p className="flex items-center gap-2 text-sm">
          <Check className="size-4 text-success" /> {t('voice.keyFound', { name })}
        </p>
      )}
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (value.trim())
            saveKey.mutate(
              { name, value: value.trim() },
              {
                onSuccess: () => (setValue(''), toast.success(t('voice.keySaved', { name }))),
              },
            )
        }}
      >
        <SecretInput
          className="min-w-0 flex-1 basis-60"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={has ? t('voice.keyReplace', { name }) : name}
          aria-label={name}
        />
        <Button type="submit" variant={has ? 'outline' : 'default'} disabled={!value.trim()} loading={saveKey.isPending}>
          {t('common.save')}
        </Button>
      </form>
      <p className="text-[12px] text-muted-foreground">
        {t('voice.keyVault')}{' '}
        <Link to="/settings/keys" className="font-medium text-primary hover:underline">
          {t('settings.keys')}
        </Link>
      </p>
    </div>
  )
}

export function VoiceOptions({ status }: { status: VoiceStatus }) {
  const t = useT()
  const save = useVoiceSettings()
  const s = status.settings
  return (
    <div className="divide-y">
      <MicRow />
      <SettingRow label={t('voice.language')} description={t('voice.languageDesc')} htmlFor="voice-lang">
        <Select
          id="voice-lang"
          className="w-56"
          value={s.language}
          onValueChange={(v) => save.mutate({ language: v })}
          options={[{ value: 'auto', label: t('voice.languageAuto') }, ...VOICE_LANGUAGES.map((l) => ({ value: l.id, label: l.label }))]}
        />
      </SettingRow>
      <SettingRow label={t('voice.direct')} description={t('voice.directDesc')} htmlFor="voice-direct">
        <Select
          id="voice-direct"
          className="w-full sm:w-64"
          value={s.direct === false ? (s.auto_send ? 'text' : 'draft') : (s.send_recording ? 'send' : 'attach')}
          onValueChange={(v) => save.mutate({
            direct: v === 'send' || v === 'attach',
            send_recording: v === 'send',
            auto_send: v === 'text',
          })}
          options={[
            { value: 'draft', label: t('voice.keepText') },
            { value: 'send', label: t('voice.sendAudio') },
            { value: 'attach', label: t('voice.attachAudio') },
            { value: 'text', label: t('voice.sendText') },
          ]}
        />
      </SettingRow>
    </div>
  )
}

/** Which microphone records on this device (kept in this browser, see mic.ts). */
function MicRow() {
  const t = useT()
  const { mics, named, ask } = useMics()
  const [id, setId] = React.useState(micId)
  const [err, setErr] = React.useState<string | null>(null)
  if (micUnavailable()) return null
  const options = [{ value: 'default', label: t('voice.micDefault') }, ...mics.map((m, i) => ({ value: m.id, label: m.label || t('voice.micN', { n: i + 1 }) }))]
  // chosen, then unplugged: it stays the choice (the default one records meanwhile)
  if (id && !mics.some((m) => m.id === id)) options.push({ value: id, label: t('voice.micGone') })
  const pick = (v: string) => {
    const next = v === 'default' ? '' : v
    setMicId(next)
    setId(next)
  }
  return (
    <SettingRow label={t('voice.mic')} description={err ? <span className="text-destructive">{err}</span> : t('voice.micDesc')} htmlFor="voice-mic">
      {named ? (
        <Select id="voice-mic" className="w-56" value={id || 'default'} onValueChange={pick} options={options} />
      ) : (
        <Button
          id="voice-mic"
          variant="outline"
          onClick={() =>
            void ask().then(
              () => setErr(null),
              (e) => setErr(micErrorText(t, toMicError(e))),
            )
          }
        >
          <Mic /> {t('voice.micShow')}
        </Button>
      )}
    </SettingRow>
  )
}

/** Record a few seconds and show the transcript + timings. */
export function RecordTest({ status }: { status: VoiceStatus }) {
  const t = useT()
  const [busy, setBusy] = React.useState(false)
  const [res, setRes] = React.useState<Transcript | null>(null)
  const [err, setErr] = React.useState<string | null>(null)
  const stopRef = React.useRef<() => void>(() => {})
  const rec = useRecorder({ maxSeconds: 60, onLimit: () => stopRef.current() })
  const stop = async () => {
    const blob = await rec.stop()
    if (!blob) return
    setBusy(true)
    try {
      setRes(await transcribe(blob))
    } catch (e) {
      setErr(micErrorText(t, e))
    } finally {
      setBusy(false)
    }
  }
  stopRef.current = () => void stop()
  const start = async () => {
    setRes(null)
    setErr(null)
    try {
      await rec.start()
    } catch (e) {
      setErr(micErrorText(t, e))
    }
  }
  const recording = rec.state !== 'idle'
  return (
    <div className="grid gap-3" data-voice-test>
      <div className="flex flex-wrap items-center gap-3">
        {recording ? (
          <>
            <Button variant="destructive" onClick={() => void stop()} disabled={rec.state === 'starting'}>
              <Square className="fill-current" /> {t('voice.stopTest')}
            </Button>
            <Button variant="ghost" size="icon" aria-label={t('voice.cancel')} onClick={rec.cancel}>
              <X />
            </Button>
            <span className="text-sm font-medium tabular-nums">{fmtClock(rec.elapsed)}</span>
            <LiveSpectrum level={rec.levelRef} className="w-24" />
          </>
        ) : (
          <Button onClick={() => void start()} disabled={!status.ready || busy} loading={busy}>
            <Mic /> {busy ? t('voice.transcribing') : t('voice.startTest')}
          </Button>
        )}
        {!status.ready && !recording && <span className="text-[13px] text-muted-foreground">{t('voice.testNeedsEngine')}</span>}
      </div>
      {err && <Callout tone="error">{err}</Callout>}
      {res && (
        <div className="grid gap-2 rounded-lg border bg-fill-1 p-3.5" data-voice-result>
          <p className="text-sm whitespace-pre-wrap">{res.text || <span className="text-muted-foreground">{t('voice.noSpeech')}</span>}</p>
          <p className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted-foreground tabular-nums">
            <span>{t('voice.stat.audio', { s: res.duration_s.toFixed(1) })}</span>
            <span>{t('voice.stat.time', { s: (res.ms / 1000).toFixed(1) })}</span>
            {res.language && <span>{t('voice.stat.lang', { lang: res.language })}</span>}
            <span>
              {res.engine}
              {res.model ? ` · ${res.model}` : ''}
            </span>
          </p>
        </div>
      )}
    </div>
  )
}

/** Onboarding: one-line engine picker + status (everything else lives in Settings → Voice). */
export function VoiceQuickSetup() {
  const t = useT()
  const { data: s } = useVoice()
  if (!s) return null
  return (
    <div className="grid gap-3 rounded-lg border p-4" data-voice-quick>
      <div className="grid gap-1">
        <h3 className="flex items-center gap-2 text-sm font-semibold">
          <Mic className="size-4" /> {t('voice.onb.title')} <Badge variant="muted">{t('voice.optional')}</Badge>
        </h3>
        <p className="text-[13px] text-muted-foreground">{t('voice.onb.desc')}</p>
      </div>
      <EngineChoice status={s} compact />
      <p className="text-[12px] text-muted-foreground">
        {s.install.state === 'running'
          ? `${s.install.step === 'deps' ? t('voice.installing') : t('voice.downloading', { model: s.install.model || s.settings.model })}${s.install.progress != null ? ` ${Math.round(s.install.progress * 100)} %` : ''}`
          : s.settings.engine === 'off'
            ? t('voice.onb.offHint')
            : s.ready
              ? t('voice.onb.ready')
              : s.reason === 'no_key'
                ? t('voice.onb.needKey', {
                    name: s.key_names[s.settings.engine as 'groq' | 'openai'],
                  })
                : t('voice.notReadyHint')}{' '}
        <Link to="/settings/voice" className="font-medium text-primary hover:underline">
          {t('voice.onb.more')}
        </Link>
      </p>
    </div>
  )
}
