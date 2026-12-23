// Sign-in with Microsoft (Outlook.com, Hotmail, Microsoft 365): a code to type at microsoft.com/devicelogin, polled
// until the owner finished; adds the mailbox (address) or signs an existing one in again (accountId).
import * as React from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Copy, ExternalLink } from 'lucide-react'
import { Button } from '@/components/ui'
import { api, errorMessage } from '@/lib/api'
import type { MailAccount, MailTest } from '@/lib/types'
import { mailKeys } from '@/lib/queries/mail'
import { useT } from '@/i18n'

type Started = { flow: string; user_code: string; verification_uri: string; expires_in: number; interval: number }
type Polled = { state: 'pending' } | { state: 'done'; account: MailAccount; test: MailTest }

const DEVICE_LOGIN = 'https://microsoft.com/devicelogin'

/** Only an https:// link is opened; anything else (missing, javascript:...) falls back to Microsoft's page. */
function verifyUrl(uri: unknown): string {
  return typeof uri === 'string' && /^https:\/\/[^\s]+$/i.test(uri) ? uri : DEVICE_LOGIN
}

export function MicrosoftSignIn({ address, accountId, label, onDone }: {
  address?: string
  accountId?: string
  label?: string
  onDone: (a: MailAccount, test: MailTest) => void
}) {
  const t = useT()
  const qc = useQueryClient()
  const [started, setStarted] = React.useState<Started | null>(null)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const done = React.useRef(onDone)
  done.current = onDone

  const start = async () => {
    setBusy(true)
    setError(null)
    try {
      setStarted(await api.post<Started>('/api/mail/microsoft/start', accountId ? { account: accountId } : { address: (address || '').trim(), label: label || '' }))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  React.useEffect(() => {
    if (!started) return
    let stop = false
    const tick = async () => {
      if (stop) return
      try {
        const r = await api.post<Polled>('/api/mail/microsoft/poll', { flow: started.flow })
        if (stop) return
        if (r.state === 'done') {
          setStarted(null)
          void qc.invalidateQueries({ queryKey: mailKeys.all })
          done.current(r.account, r.test)
          return
        }
        timer = window.setTimeout(tick, Math.max(2, started.interval) * 1000)
      } catch (e) {
        if (!stop) {
          setStarted(null)
          setError(errorMessage(e))
        }
      }
    }
    let timer = window.setTimeout(tick, Math.max(2, started.interval) * 1000)
    return () => {
      stop = true
      window.clearTimeout(timer)
    }
  }, [started, qc])

  return (
    <div className="grid gap-2 rounded-md border border-border px-3 py-2" data-testid="mail-microsoft-signin">
      {started ? (
        <>
          <p className="text-sm">{t('mail.ms.step')}</p>
          <div className="flex flex-wrap items-center gap-2">
            <code className="rounded bg-muted px-2 py-1 font-mono text-lg tracking-widest select-all">{started.user_code}</code>
            <Button type="button" size="sm" variant="outline" onClick={() => void navigator.clipboard?.writeText(started.user_code)}>
              <Copy /> {t('mail.ms.copy')}
            </Button>
            <Button type="button" size="sm" asChild>
              <a href={verifyUrl(started.verification_uri)} target="_blank" rel="noreferrer">
                <ExternalLink /> {verifyUrl(started.verification_uri).replace(/^https:\/\//, '')}
              </a>
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">{t('mail.ms.waiting')}</p>
        </>
      ) : (
        <Button type="button" variant="outline" className="justify-self-start" loading={busy} onClick={() => void start()}
          disabled={!accountId && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test((address || '').trim())}>
          {accountId ? t('mail.ms.again') : t('mail.ms.signIn')}
        </Button>
      )}
      {error && <p className="text-sm text-destructive">{error}</p>}
    </div>
  )
}
