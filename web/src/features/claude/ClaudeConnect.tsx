import * as React from 'react'
import { PlugZap, RefreshCw, Trash2 } from 'lucide-react'
import { useClaudeAuthRemove, useClaudeStatus, useClaudeTest } from '@/lib/queries'
import { errorMessage } from '@/lib/api'
import { fmtRelative } from '@/lib/format'
import type { ClaudeAuthMethod, ClaudeTestResult } from '@/lib/types'
import { useLang, useT, type TKey } from '@/i18n'
import { Badge, Button, CodeBlock, Sensitive, Skeleton, confirm } from '@/components/ui'
import { Callout } from '../common'
import { ClaudeAuthForm } from './ClaudeSignIn'

const METHOD: Record<NonNullable<ClaudeAuthMethod>, TKey> = {
  oauth_token: 'claude.method.oauth_token',
  credentials: 'claude.method.credentials',
  api_key: 'claude.method.api_key',
}

/** Live status line + test button. */
function ClaudeStatusCard({ onReplace }: { onReplace?: () => void }) {
  const t = useT()
  const lang = useLang()
  const { data: s, isLoading } = useClaudeStatus()
  const test = useClaudeTest()
  const remove = useClaudeAuthRemove()
  const [result, setResult] = React.useState<ClaudeTestResult | null>(null)
  if (isLoading || !s) return <Skeleton className="h-[74px] rounded-lg" />
  if (!s.installed)
    return (
      <Callout tone="error" title={t('claude.notInstalled')}>
        {t('claude.notInstalledDesc')} <CodeBlock inline code="maxxing doctor" className="mt-2" />
      </Callout>
    )
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <Callout
        tone={s.auth.ok ? 'success' : 'warning'}
        title={s.auth.ok ? t('claude.connected') : s.auth.method ? t('claude.signInExpired') : t('claude.notConnected')}
        action={
          s.auth.ok ? (
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                loading={test.isPending}
                onClick={() =>
                  test.mutate(undefined, {
                    onSuccess: setResult,
                    onError: (e) => setResult({ ok: false, model: '', ms: 0, error: errorMessage(e) }),
                  })
                }
              >
                <PlugZap /> {t('claude.test')}
              </Button>
            </div>
          ) : undefined
        }
      >
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {s.auth.method && <Badge variant="outline">{t(METHOD[s.auth.method])}</Badge>}
          {s.version && <span>Claude Code {s.version}</span>}
          {s.auth.detail && (
            <span className="min-w-0 [overflow-wrap:anywhere]">
              · <Sensitive>{s.auth.detail}</Sensitive>
            </span>
          )}
          {s.auth.ok && s.auth.checked_at && (
            <span className="text-muted-foreground">· {t('claude.verified', { when: fmtRelative(s.auth.checked_at, lang) })}</span>
          )}
        </span>
      </Callout>
      {result && (
        <Callout tone={result.ok ? 'success' : 'error'} title={result.ok ? t('claude.testOk') : t('claude.testFailed')}>
          {result.ok ? t('claude.testOkDesc', { model: result.model, ms: Math.round(result.ms) }) : result.error}
        </Callout>
      )}
      {s.auth.ok && onReplace && (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={onReplace}>
            <RefreshCw /> {t('claude.replace')}
          </Button>
          {s.auth.method !== 'credentials' && (
            <Button
              variant="ghost"
              size="sm"
              className="h-auto min-h-8 max-w-full shrink py-1 text-left whitespace-normal text-destructive hover:text-destructive"
              loading={remove.isPending}
              onClick={async () => {
                if (await confirm({ title: t('claude.removeTitle'), description: t('claude.removeDesc'), destructive: true, confirmText: t('common.remove') })) remove.mutate()
              }}
            >
              <Trash2 /> {t('claude.remove')}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

/** Status + (form when not connected or when replacing). */
export function ClaudeConnect({ wizard }: { wizard?: boolean }) {
  const t = useT()
  const { data: s } = useClaudeStatus()
  const [replacing, setReplacing] = React.useState(false)
  const showForm = !!s && s.installed && (!s.auth.ok || replacing)
  // the installation: nothing to say about a sign-in that was never made, its first question comes at once
  const fresh = !!wizard && !!s && s.installed && !s.auth.ok && !s.auth.method
  return (
    <div className="grid gap-5">
      {!fresh && <ClaudeStatusCard onReplace={replacing ? undefined : () => setReplacing(true)} />}
      {showForm && (
        <div className="rounded-lg border p-4 md:p-5">
          <ClaudeAuthForm onDone={() => setReplacing(false)} />
          {replacing && (
            <Button variant="ghost" size="sm" className="mt-3" onClick={() => setReplacing(false)}>
              {t('common.cancel')}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
