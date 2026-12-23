import * as React from 'react'
import { useAppInvite, useConnectedApps, useRevokeApp, type AppInvite } from '@/lib/queries'
import { fmtRelative } from '@/lib/format'
import { useLang, useT } from '@/i18n'
import { Button, Sensitive, Skeleton } from '@/components/ui'
import { LoadFailed } from '@/features/common'

/** Apps paired with an app token (a game mod, a shortcut...): one line each, Revoke, and "Connect an app" (a one-time
 * code to type in the app). */
export function ConnectedApps() {
  const t = useT()
  const lang = useLang()
  const { data, error, refetch, isFetching } = useConnectedApps()
  const invite = useAppInvite()
  const revoke = useRevokeApp()
  const [code, setCode] = React.useState<AppInvite | null>(null)
  const [now, setNow] = React.useState(() => Date.now() / 1000)
  React.useEffect(() => {
    if (!code) return
    const id = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(id)
  }, [code])
  React.useEffect(() => {
    if (code && now >= code.expires_at) setCode(null)
  }, [code, now])
  React.useEffect(() => {        // the list refreshes while a code waits: the new app shows up once it pairs
    if (!code) return
    const id = window.setInterval(() => void refetch(), 3000)
    return () => window.clearInterval(id)
  }, [code, refetch])
  if (!data && error) return <LoadFailed error={error} onRetry={() => void refetch()} busy={isFetching} />
  if (!data) return <Skeleton className="h-16 w-full" />
  const left = code ? Math.max(0, Math.round(code.expires_at - now)) : 0
  return (
    <div className="grid gap-4">
      {data.apps.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {data.apps.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3">
              <div className="grid min-w-0 gap-0.5">
                <span className="text-sm font-medium [overflow-wrap:anywhere]">{a.name}</span>
                <span className="text-[13px] text-muted-foreground">
                  {a.last_used ? t('security.connAppsUsed', { when: fmtRelative(a.last_used, lang) }) : t('security.connAppsNever')}
                  {a.ip && (
                    <>
                      {' · '}
                      <Sensitive>{a.ip}</Sensitive>
                    </>
                  )}
                </span>
              </div>
              <Button variant="outline" size="sm" loading={revoke.isPending && revoke.variables === a.id} onClick={() => revoke.mutate(a.id)}>
                {t('security.connAppsRevoke')}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {code ? (
        <div className="grid gap-1 rounded-lg border px-4 py-3" data-testid="app-code">
          <span className="font-mono text-2xl tracking-[0.2em] select-all">{code.code}</span>
          <span className="text-[13px] text-muted-foreground">{t('security.connAppsCodeHint', { min: Math.floor(left / 60), sec: String(left % 60).padStart(2, '0') })}</span>
        </div>
      ) : (
        <div>
          <Button variant="outline" loading={invite.isPending} onClick={() => invite.mutate('', { onSuccess: (r) => { setNow(Date.now() / 1000); setCode(r) } })}>
            {t('security.connAppsConnect')}
          </Button>
        </div>
      )}
    </div>
  )
}
