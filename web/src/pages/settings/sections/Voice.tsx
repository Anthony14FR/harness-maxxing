import { useT } from '@/i18n'
import { Skeleton, Select, Switch } from '@/components/ui'
import { Callout, SettingRow } from '@/features/common'
import { useVoice, useVoiceSettings } from '@/features/voice/api'
import { EngineChoice, LocalEngine, RecordTest, VoiceOptions } from '@/features/voice/VoiceSetup'
import { SpeechSettings, VoiceCallSettings } from '@/features/voice/VoiceCallSettings'
import { SettingsCard, SectionStack } from './ui'

export function VoiceSection() {
  const t = useT()
  const { data: s } = useVoice()
  const save = useVoiceSettings()
  if (!s) return <Skeleton className="h-72 rounded-xl" />
  const engine = s.settings.engine
  return (
    <SectionStack>
      <SettingsCard title={t('voice.engine')} description={engine === 'local' || engine === 'off' ? undefined : t('voice.apiDesc')}>
        <EngineChoice status={s} />
        {!s.ffmpeg && engine !== 'off' && (
          <Callout tone="error" className="mt-4" title={t('voice.noFfmpeg')}>
            <code>apt-get install -y ffmpeg</code>
          </Callout>
        )}
      </SettingsCard>
      {engine === 'local' && (
        <SettingsCard title={t('voice.engine.local')} description={t('voice.localDesc')}>
          <LocalEngine status={s} />
        </SettingsCard>
      )}
      {engine !== 'off' && (
        <SettingsCard title={t('voice.options')}>
          <VoiceOptions status={s} />
          <details className="mt-3 border-t pt-3">
            <summary className="cursor-pointer text-sm font-medium">{t('voice.test')}</summary>
            <div className="pt-3"><RecordTest status={s} /></div>
          </details>
        </SettingsCard>
      )}
      <SettingsCard title={t('vmode.card')} description={t('vmode.cardDesc')}>
        <VoiceCallSettings />
      </SettingsCard>
      <SettingsCard title={t('listen.card')} description={t('listen.cardDesc')}>
        <SpeechSettings />
      </SettingsCard>
      <SettingsCard title={t('vmode.btn.card')} description={t('vmode.btn.cardDesc')}>
        <div className="grid gap-4">
          <SettingRow label={t('vmode.btn.mic')} description={t('vmode.btn.micDesc')} htmlFor="mx-voice-mic">
            <Switch id="mx-voice-mic" checked={s.settings.mic !== false} onCheckedChange={(v) => save.mutate({ mic: v })} />
          </SettingRow>
          <SettingRow label={t('vmode.btn.call')} description={t('vmode.btn.callDesc')} htmlFor="mx-voice-call">
            <Switch id="mx-voice-call" checked={s.settings.call !== false} onCheckedChange={(v) => save.mutate({ call: v })} />
          </SettingRow>
          <SettingRow label={t('listen.setting')} description={t('listen.settingDesc')} htmlFor="mx-voice-listen">
            <Switch id="mx-voice-listen" checked={s.settings.listen !== false} onCheckedChange={(v) => save.mutate({ listen: v })} />
          </SettingRow>
          <SettingRow label={t('listen.tg')} description={t('listen.tgDesc')} htmlFor="mx-voice-tg">
            <Select
              id="mx-voice-tg"
              className="w-auto min-w-56 max-w-full"
              value={s.settings.telegram_reply ?? 'off'}
              onValueChange={(v) => save.mutate({ telegram_reply: v as 'off' | 'voice' | 'all' })}
              options={[
                { value: 'off', label: t('listen.tg.off') },
                { value: 'voice', label: t('listen.tg.voice') },
                { value: 'all', label: t('listen.tg.all') },
              ]}
            />
          </SettingRow>
        </div>
      </SettingsCard>
    </SectionStack>
  )
}
