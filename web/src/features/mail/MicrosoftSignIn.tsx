// Sign-in with Microsoft (Outlook.com, Hotmail, Microsoft 365): a code to type at microsoft.com/devicelogin, polled
// until the owner finished; adds the mailbox (address) or signs an existing one in again (accountId). The steps follow
// each other in the same card: the button, the code, then a check (Fold: the dialog grows and shrinks smoothly).
import * as React from 'react'
import { Link } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { Check, ExternalLink, KeyRound } from 'lucide-react'
import { Button, CopyButton, Spinner } from '@/components/ui'
import { Callout } from '@/features/common'
import { api, ApiError, errorMessage } from '@/lib/api'
import type { MailAccount, MailTest } from '@/lib/types'
import { mailKeys } from '@/lib/queries/mail'
import { copyText } from '@/lib/utils'
import { useT } from '@/i18n'
import { Fold } from './Fold'

type Started = { flow: string; user_code: string; verification_uri: string; expires_in: number; interval: number }
type Polled = { state: 'pending' } | { state: 'done'; account: MailAccount; test: MailTest }

const DEVICE_LOGIN = 'https://microsoft.com/devicelogin'
const DONE_MS = 1100 // the check is seen before the dialog goes on

/** Only an https:// link is opened; anything else (missing, javascript:...) falls back to Microsoft's page. */
function verifyUrl(uri: unknown): string {
  return typeof uri === 'string' && /^https:\/\/[^\s]+$/i.test(uri) ? uri : DEVICE_LOGIN
}

/** Microsoft's four squares, in its colors (its rules for a sign-in button). */
function MicrosoftLogo() {
  return (
    <svg viewBox="0 0 21 21" aria-hidden="true">
      <path fill="#f25022" d="M1 1h9v9H1z" />
      <path fill="#7fba00" d="M11 1h9v9h-9z" />
      <path fill="#00a4ef" d="M1 11h9v9H1z" />
      <path fill="#ffb900" d="M11 11h9v9h-9z" />
    </svg>
  )
}

export function MicrosoftSignIn({
  address,
  accountId,
  label,
  name,
  again,
  explain = true,
  onDone,
}: {
  address?: string
  accountId?: string
  label?: string
  name?: string
  /** the mailbox already signs in this way */
  again?: boolean
  /** says that Microsoft no longer takes a password (true of a personal mailbox only) */
  explain?: boolean
  onDone: (a: MailAccount, test: MailTest) => void
}) {
  const t = useT()
  const qc = useQueryClient()
  const [started, setStarted] = React.useState<Started | null>(null)
  const [left, setLeft] = React.useState(0)
  const [ok, setOk] = React.useState(false)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<{ setup: boolean; text: string } | null>(null)
  const latest = React.useRef({ onDone, label, name })
  latest.current = { onDone, label, name }
  const fail = (e: unknown) => setError({ setup: e instanceof ApiError && e.code === 'microsoft_setup', text: errorMessage(e) })

  const start = async () => {
    setBusy(true)
    setError(null)
    try {
      const s = await api.post<Started>('/api/mail/microsoft/start', accountId ? { account: accountId } : { address: (address || '').trim(), label: label || '' })
      setLeft(s.expires_in)
      setStarted(s)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  // another address: the code shown was asked for the previous one
  React.useEffect(() => {
    setStarted(null)
    setError(null)
  }, [address, accountId])

  React.useEffect(() => {
    if (!started) return
    const until = Date.now() + started.expires_in * 1000
    const id = window.setInterval(() => setLeft(Math.max(0, Math.round((until - Date.now()) / 1000))), 1000)
    return () => window.clearInterval(id)
  }, [started])

  React.useEffect(() => {
    if (!started) return
    let stop = false
    const tick = async () => {
      if (stop) return
      try {
        const r = await api.post<Polled>('/api/mail/microsoft/poll', { flow: started.flow, label: latest.current.label || '', name: latest.current.name || '' })
        const refresh = () => void qc.invalidateQueries({ queryKey: mailKeys.all })
        if (stop) {
          if (r.state === 'done') refresh() // added while the dialog was being closed
          return
        }
        if (r.state === 'done') {
          setStarted(null)
          setOk(true)
          // the list is read again after the check: with a first mailbox, the page changes and its dialog goes with it
          window.setTimeout(() => {
            setOk(false)
            if (alive.current) latest.current.onDone(r.account, r.test)
            refresh()
          }, DONE_MS)
          return
        }
        timer = window.setTimeout(tick, Math.max(2, started.interval) * 1000)
      } catch (e) {
        if (!stop) {
          setStarted(null)
          fail(e)
        }
      }
    }
    let timer = window.setTimeout(tick, Math.max(2, started.interval) * 1000)
    return () => {
      stop = true
      window.clearTimeout(timer)
    }
  }, [started, qc])
  const alive = React.useRef(true)
  React.useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const url = verifyUrl(started?.verification_uri)
  return (
    <div className="rounded-lg border bg-card p-3.5" data-testid="mail-microsoft-signin">
      <Fold open={!started && !ok} className="grid gap-3">
        {!again && explain && <p className="text-[13px] text-muted-foreground">{t('mail.ms.desc')}</p>}
        <Button
          type="button"
          variant="outline"
          className="w-full"
          loading={busy}
          onClick={() => void start()}
          disabled={!accountId && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test((address || '').trim())}
        >
          <MicrosoftLogo /> {t(again ? 'mail.ms.again' : 'mail.ms.signIn')}
        </Button>
      </Fold>
      <Fold open={!!started} className="grid gap-3">
        {started && (
          <>
            <p className="text-sm">{t('mail.ms.step')}</p>
            <div className="mx-rise flex min-w-0 items-center gap-2 rounded-md border bg-muted py-1.5 pr-1.5 pl-3">
              <code className="min-w-0 flex-1 truncate font-mono text-xl tracking-widest select-all" data-testid="mail-microsoft-code">
                {started.user_code}
              </code>
              <CopyButton text={started.user_code} />
            </div>
            <Button className="w-full" asChild>
              <a href={url} title={url} target="_blank" rel="noreferrer" onClick={() => void copyText(started.user_code)}>
                <ExternalLink /> {t('mail.ms.open')}
              </a>
            </Button>
            <p className="flex items-center gap-2 text-xs text-muted-foreground" role="status">
              <Spinner className="size-3.5 text-primary" />
              <span className="min-w-0 flex-1">{t('mail.ms.waiting')}</span>
              <span className="tabular-nums" aria-hidden="true">{`${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`}</span>
            </p>
          </>
        )}
      </Fold>
      <Fold open={ok}>
        <p className="flex items-center gap-2.5 text-sm font-medium" role="status">
          <span className="mx-pop flex size-6 shrink-0 items-center justify-center rounded-full bg-success/15 text-success">
            <Check className="size-4" />
          </span>
          {t('mail.ms.done')}
        </p>
      </Fold>
      <Fold open={!!error} className="pt-3">
        {error?.setup ? (
          <Callout
            tone="info"
            icon={KeyRound}
            action={
              <Button type="button" size="sm" variant="outline" asChild>
                <Link to="/settings/keys">{t('mail.ms.keys')}</Link>
              </Button>
            }
          >
            {t('mail.ms.setup')}
          </Callout>
        ) : (
          error && <Callout tone="error">{error.text}</Callout>
        )}
      </Fold>
    </div>
  )
}
