// Connecting Claude, for someone who has never opened a terminal: which computer, is Claude Code on it, then one
// command to paste there (never on the server) and the text it prints to bring back.
import * as React from 'react'
import { Check, ChevronRight, Copy, ExternalLink, KeyRound, Pencil, PlugZap, Smartphone, Terminal } from 'lucide-react'
import { useClaudeAuth } from '@/lib/queries'
import { errorMessage } from '@/lib/api'
import { cn, copyText } from '@/lib/utils'
import { useT, type TKey } from '@/i18n'
import { Badge, Button, FormField, SecretInput } from '@/components/ui'
import { Callout, Steps } from '../common'

type Os = 'windows' | 'mac' | 'linux'

const WindowsLogo = (p: React.SVGProps<SVGSVGElement>) => (
  <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden {...p}>
    <path d="M3 3h8.5v8.5H3zM12.5 3H21v8.5h-8.5zM3 12.5h8.5V21H3zM12.5 12.5H21V21h-8.5z" />
  </svg>
)
const AppleLogo = (p: React.SVGProps<SVGSVGElement>) => (
  <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden {...p}>
    <path d="M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701" />
  </svg>
)

// The program by its full path: right after the installation, a window that was already open does not know `claude` yet.
const SYSTEMS: Record<Os, { label: string; icon: React.ComponentType<{ className?: string }>; install: string; open: TKey; paste: TKey }> = {
  windows: {
    label: 'Windows',
    icon: WindowsLogo,
    install: 'irm https://claude.ai/install.ps1 | iex; & "$HOME\\.local\\bin\\claude.exe" setup-token',
    open: 'csign.openWindows',
    paste: 'csign.pasteWindows',
  },
  mac: {
    label: 'Mac',
    icon: AppleLogo,
    install: 'curl -fsSL https://claude.ai/install.sh | bash && ~/.local/bin/claude setup-token',
    open: 'csign.openMac',
    paste: 'csign.pasteMac',
  },
  linux: {
    label: 'Linux',
    icon: Terminal,
    install: 'curl -fsSL https://claude.ai/install.sh | bash && ~/.local/bin/claude setup-token',
    open: 'csign.openLinux',
    paste: 'csign.pasteLinux',
  },
}

function detect(): Os | 'phone' | null {
  const ua = navigator.userAgent
  if (/Android|iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return 'phone'
  if (/Windows/.test(ua)) return 'windows'
  if (/Macintosh/.test(ua)) return 'mac'
  return /Linux|X11/.test(ua) ? 'linux' : null
}

function Choice({ icon: Icon, title, desc, badge, onClick }: { icon?: React.ComponentType<{ className?: string }>; title: string; desc?: string; badge?: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'flex min-h-14 w-full items-center gap-3 rounded-lg border p-4 text-left transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
        badge && 'border-primary/60 bg-primary/5',
      )}
    >
      {Icon && <Icon className="size-6 shrink-0" />}
      <span className="grid min-w-0 flex-1 gap-0.5">
        <span className="flex flex-wrap items-center gap-2 text-[15px] font-medium">
          {title}
          {badge && <Badge variant="secondary">{badge}</Badge>}
        </span>
        {desc && <span className="text-[13px] text-muted-foreground">{desc}</span>}
      </span>
      <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
    </button>
  )
}

function Question({ n, title, desc, children }: { n: number; title: string; desc: string; children: React.ReactNode }) {
  const t = useT()
  return (
    <section className="grid gap-4">
      <div className="grid gap-1">
        <p className="text-[13px] text-muted-foreground">{t('csign.question', { n })}</p>
        <h2 className="text-lg font-semibold">{title}</h2>
        <p className="text-sm text-muted-foreground">{desc}</p>
      </div>
      <div className="grid gap-2.5">{children}</div>
    </section>
  )
}

function Command({ code }: { code: string }) {
  const t = useT()
  const [copied, setCopied] = React.useState<string | null>(null)   // the text that went to the clipboard, not just "something did"
  const done = copied === code
  return (
    <div className="grid gap-2.5 rounded-lg border bg-muted p-3">
      <code className="font-mono text-[13px] [overflow-wrap:anywhere] select-all">{code}</code>
      <Button
        type="button"
        size="sm"
        className="justify-self-start"
        onClick={async () => {
          if (!(await copyText(code))) return
          setCopied(code)
          setTimeout(() => setCopied((c) => (c === code ? null : c)), 1500)
        }}
      >
        {done ? <Check /> : <Copy />} {t(done ? 'csign.copied' : 'csign.copy')}
      </Button>
    </div>
  )
}

const Step = ({ title, children }: { title: string; children?: React.ReactNode }) => (
  <div className="grid gap-2">
    <span className="font-medium">{title}</span>
    {children}
  </div>
)
const Note = ({ children }: { children: React.ReactNode }) => <span className="text-[13px] text-muted-foreground">{children}</span>

/** The token of a Claude plan, made on the person's own computer, or an Anthropic API key; the server then tests it. */
export function ClaudeAuthForm({ onDone, subscriptionOnly }: { onDone?: () => void; subscriptionOnly?: boolean }) {
  const t = useT()
  const [here] = React.useState(detect)
  const [os, setOs] = React.useState<Os | null>(null)
  const [have, setHave] = React.useState<boolean | null>(null)
  const [key, setKey] = React.useState(false)
  const [value, setValue] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)
  const auth = useClaudeAuth()
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const v = value.replace(/\s+/g, '') // a terminal cuts the long token over two lines
    if (!v) return setError(t('claude.pasteFirst'))
    setError(null)
    auth.mutate(
      { kind: key ? 'api_key' : 'oauth_token', value: v },
      {
        onSuccess: (r) => {
          if (r.ok) {
            setValue('')
            onDone?.()
          } else setError(r.error || t('claude.authFailed'))
        },
        onError: (e) => setError(errorMessage(e)),
      },
    )
  }
  const toggleKey = (on: boolean) => {
    setKey(on)
    setValue('')
    setError(null)
  }
  const field = (
    <div className="grid gap-4">
      <FormField label={t(key ? 'claude.keyLabel' : 'csign.tokenLabel')} error={error || undefined} hint={t('csign.stored')}>
        <SecretInput value={value} onChange={(e) => setValue(e.target.value)} placeholder={key ? 'sk-ant-api03-…' : 'sk-ant-oat01-…'} />
      </FormField>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" loading={auth.isPending}>
          <PlugZap /> {t('csign.connect')}
        </Button>
        {auth.isPending && <Note>{t('claude.testing')}</Note>}
      </div>
    </div>
  )
  if (key)
    return (
      <form onSubmit={submit} className="grid gap-5" noValidate>
        <p className="text-sm text-muted-foreground">{t('claude.apiKeyIntro')}</p>
        <Steps
          items={[
            <span>
              {t('claude.apiStep1')}{' '}
              <a href="https://console.anthropic.com/settings/keys" target="_blank" rel="noopener noreferrer">
                console.anthropic.com
              </a>
            </span>,
            <Step title={t('claude.apiStep2')}>{field}</Step>,
          ]}
        />
        <Button type="button" variant="ghost" size="sm" className="justify-self-start" onClick={() => toggleKey(false)}>
          {t('csign.usePlan')}
        </Button>
      </form>
    )
  const sys = os && SYSTEMS[os]
  const app = os === 'windows' ? 'PowerShell' : t('csign.theTerminal')
  return (
    <form onSubmit={submit} className="grid gap-6" noValidate>
      {sys && (
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" size="sm" title={t('csign.change')} onClick={() => { setOs(null); setHave(null) }}>
            <sys.icon /> {sys.label} <Pencil className="text-muted-foreground" />
          </Button>
          {have !== null && (
            <Button type="button" variant="outline" size="sm" title={t('csign.change')} onClick={() => setHave(null)}>
              {t(have ? 'csign.sumYes' : 'csign.sumNo')} <Pencil className="text-muted-foreground" />
            </Button>
          )}
        </div>
      )}
      {!os || !sys ? (
        <>
          {here === 'phone' && (
            <Callout tone="warning" icon={Smartphone} title={t('csign.phone')}>
              {t('csign.phoneDesc', { host: window.location.host })}
            </Callout>
          )}
          <Question n={1} title={t('csign.osTitle')} desc={t('csign.osDesc')}>
            {(Object.keys(SYSTEMS) as Os[]).map((k) => (
              <Choice key={k} icon={SYSTEMS[k].icon} title={SYSTEMS[k].label} badge={k === here ? t('csign.detected') : undefined} onClick={() => setOs(k)} />
            ))}
          </Question>
        </>
      ) : have === null ? (
        <Question n={2} title={t('csign.haveTitle')} desc={t('csign.haveDesc')}>
          <Choice title={t('csign.no')} desc={t('csign.noDesc')} onClick={() => setHave(false)} />
          <Choice title={t('csign.yes')} desc={t('csign.yesDesc')} onClick={() => setHave(true)} />
        </Question>
      ) : (
        <Steps
          className="gap-6"
          items={[
            <Step title={t('csign.open', { app })}>
              <Note>{t(sys.open)}</Note>
            </Step>,
            <Step title={t('csign.runInstall')}>
              <Command code={have ? 'claude setup-token' : sys.install} />
              <Note>
                {t(sys.paste)} {t(have ? 'csign.runYesDesc' : 'csign.runInstallDesc')}
              </Note>
              {have && (
                <Note>
                  {t('csign.notFound')}{' '}
                  <button type="button" className="font-medium text-primary hover:underline" onClick={() => setHave(false)}>
                    {t('csign.notFoundGo')}
                  </button>
                </Note>
              )}
            </Step>,
            <Step title={t('csign.browser')}>
              <Note>{t('csign.browserDesc', { app })}</Note>
            </Step>,
            <Step title={t('csign.token', { app })}>{field}</Step>,
          ]}
        />
      )}
      {(!os || !subscriptionOnly) && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t pt-4 text-[13px] text-muted-foreground">
          {!os && (
            <span>
              {t('csign.intro')}{' '}
              <a href="https://claude.ai/upgrade" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-primary hover:underline">
                {t('csign.getPlan')} <ExternalLink className="size-3" />
              </a>
            </span>
          )}
          {!subscriptionOnly && (
            <Button type="button" variant="ghost" size="sm" className="-ml-2 sm:ml-auto" onClick={() => toggleKey(true)}>
              <KeyRound /> {t('csign.useKey')}
            </Button>
          )}
        </div>
      )}
    </form>
  )
}
