// Settings -> Attachments: how long the files sent in sessions are kept (server/maxxing/attachments.py, settings
// `attachments_*`), what is always done (the same file kept once, files never sent), and the space they take,
// folder by folder (GET /api/attachments).
import { Link } from 'react-router'
import { Paperclip } from 'lucide-react'
import { useAttachmentsInfo, useSaveSettings, useSettings } from '@/lib/queries'
import { useLang, useT } from '@/i18n'
import { fmtBytes, fmtRelative } from '@/lib/format'
import type { Settings } from '@/lib/types'
import { ProgressBar, Select, Sensitive, Skeleton, Switch } from '@/components/ui'
import { SettingRow } from '@/features/common'
import { SettingsCard, SectionStack } from './ui'

const VOICE_HOURS = [0, 1, 24, 168]
const IMAGE_HOURS = [24, 72, 168, 720]
const BIG_DAYS = [7, 14, 30, 90]
const BIG_MB = [10, 20, 50, 100, 500]

/** The choices, with the saved value among them when it was set by hand. */
const withValue = (list: number[], v: number) => (list.includes(v) ? list : [...list, v].sort((a, b) => a - b))

function RulesCard() {
  const t = useT()
  const { data: s } = useSettings()
  const save = useSaveSettings()
  const on = !!s?.attachments_cleanup
  const pick = (key: keyof Settings, value: number, list: number[], label: (n: number) => string, id: string) => (
    <Select
      value={String(value)}
      onValueChange={(x) => save.mutate({ [key]: Number(x) } as Partial<Settings>)}
      options={withValue(list, value).map((n) => ({ value: String(n), label: label(n) }))}
      aria-label={t(`attach.${id}` as 'attach.voice')}
      className="w-48 max-sm:w-full"
      disabled={!s || !on}
      data-testid={`attach-${id}`}
    />
  )
  const hours = (n: number) => (n % 24 === 0 && n >= 48 ? t('attach.days', { count: n / 24 }) : t('attach.hours', { count: n }))
  return (
    <SettingsCard title={t('attach.title')} description={t('attach.desc')}>
      {!s ? (
        <Skeleton className="h-40" />
      ) : (
        <div className="grid gap-5">
          <SettingRow label={t('attach.cleanup')} description={t('attach.cleanupDesc')} htmlFor="attach-cleanup">
            <Switch id="attach-cleanup" data-testid="attach-cleanup" checked={on} onCheckedChange={(v) => save.mutate({ attachments_cleanup: v })} />
          </SettingRow>
          <SettingRow label={t('attach.voice')} description={t('attach.voiceDesc')}>
            {pick('attachments_voice_hours', s.attachments_voice_hours ?? 0, VOICE_HOURS, (n) => (n ? hours(n) : t('attach.voiceNow')), 'voice')}
          </SettingRow>
          <SettingRow label={t('attach.pictures')} description={t('attach.picturesDesc')}>
            {pick('attachments_image_hours', s.attachments_image_hours ?? 24, IMAGE_HOURS, hours, 'pictures')}
          </SettingRow>
          <SettingRow label={t('attach.big')} description={t('attach.bigDesc')}>
            {pick('attachments_big_days', s.attachments_big_days ?? 7, BIG_DAYS, (n) => t('attach.days', { count: n }), 'big')}
          </SettingRow>
          <SettingRow label={t('attach.bigMb')} description={t('attach.bigMbDesc')}>
            {pick('attachments_big_mb', s.attachments_big_mb ?? 20, BIG_MB, (n) => t('attach.mb', { count: n }), 'bigMb')}
          </SettingRow>
          <p className="text-xs text-muted-foreground">
            {t('attach.trashHint')}{' '}
            <Link to="/settings/trash" className="underline underline-offset-2 hover:text-foreground">
              {t('settings.trash')}
            </Link>
          </p>
        </div>
      )}
    </SettingsCard>
  )
}

function HygieneCard() {
  const t = useT()
  return (
    <SettingsCard title={t('attach.hygiene')} description={t('attach.hygieneDesc')}>
      <ul className="grid list-disc gap-1 pl-5 text-[13px] text-muted-foreground">
        <li>{t('attach.hygieneSame')}</li>
        <li>{t('attach.hygieneUnsent')}</li>
      </ul>
    </SettingsCard>
  )
}

/** The size of the attachments of each project, topic, agent or group (biggest first). */
export function AttachmentsUsage({ limit = 12, total = true }: { limit?: number; total?: boolean }) {
  const t = useT()
  const lang = useLang()
  const { data } = useAttachmentsInfo()
  if (!data) return <Skeleton className="h-24" />
  const u = data.usage
  if (!u.files) return <p className="text-sm text-muted-foreground">{t('attach.none')}</p>
  const top = u.owners[0]?.bytes || 1
  return (
    <div className="grid gap-3" data-testid="attach-usage">
      {total && (
        <div className="flex items-center gap-2 text-sm">
          <Paperclip className="size-4 text-muted-foreground" />
          <Sensitive length={10}>{t('attach.total', { size: fmtBytes(u.total), count: u.files })}</Sensitive>
        </div>
      )}
      <ul className="grid gap-2">
        {u.owners.slice(0, limit).map((o) => (
          <li key={o.path} className="grid gap-1">
            <div className="flex items-baseline justify-between gap-3 text-xs">
              <span className="min-w-0 truncate font-mono">
                <Sensitive length={14}>{o.path || t('attach.root')}</Sensitive>
              </span>
              <span className="shrink-0 tabular-nums text-muted-foreground">
                {fmtBytes(o.bytes)} · {t('attach.files', { count: o.files })}
              </span>
            </div>
            <ProgressBar value={(o.bytes / top) * 100} label={o.path || t('attach.root')} />
          </li>
        ))}
      </ul>
      {data.last && (data.last.freed > 0 || data.last.unsent > 0) && (
        <p className="text-xs text-muted-foreground">{t('attach.lastPass', { when: fmtRelative(data.last.at, lang), size: fmtBytes(data.last.freed) })}</p>
      )}
    </div>
  )
}

export function AttachmentsSection() {
  const t = useT()
  return (
    <SectionStack>
      <RulesCard />
      <HygieneCard />
      <SettingsCard title={t('attach.usage')} description={t('attach.usageDesc')}>
        <AttachmentsUsage limit={30} />
      </SettingsCard>
    </SectionStack>
  )
}
