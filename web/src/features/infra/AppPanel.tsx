// What can be done on a Docker app on its Infra page, for an app installed by Infra or `maxxing infra app add`: its
// buttons (start / stop / restart, update), then its logs, its settings and its page in Harness, each one a line that
// opens (Fold). Other containers are read-only.
import * as React from 'react'
import { useNavigate } from 'react-router'
import { AppWindow, ArrowUpCircle, FileText, Play, RotateCw, SlidersHorizontal, Square, X } from 'lucide-react'
import { useAppEnv, useAppEnvSave, useAppUpdate, useInfraApp, useInfraAppAction, useInfraAppLogs } from '@/lib/queries'
import type { InfraResource } from '@/lib/types'
import { errorMessage } from '@/lib/api'
import { useT } from '@/i18n'
import { Button, Input } from '@/components/ui'
import { JobView } from './JobView'
import { Fold } from './shared'

/** The last lines of the app's logs, in the page (refreshed while shown). */
function Logs({ name }: { name: string }) {
  const t = useT()
  const { data, error, isLoading } = useInfraAppLogs(name, true)
  const pre = React.useRef<HTMLPreElement>(null)
  React.useEffect(() => {
    if (pre.current) pre.current.scrollTop = pre.current.scrollHeight
  }, [data?.logs])
  return error ? (
    <p className="text-sm text-destructive">{errorMessage(error)}</p>
  ) : (
    <pre ref={pre} className="max-h-[60vh] min-h-40 overflow-auto rounded-lg bg-muted p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-all" data-testid="infra-app-logs">
      {isLoading ? '…' : data?.logs || t('infra.app.noLogs')}
    </pre>
  )
}

/** The app's settings (its .env): edited here, the containers recreated; the generated passwords stay in the vault. */
function Settings({ name }: { name: string }) {
  const t = useT()
  const [job, setJob] = React.useState<string | null>(null)
  const { data, error, dataUpdatedAt } = useAppEnv(name)
  const save = useAppEnvSave()
  const [rows, setRows] = React.useState<{ key: string; value: string }[] | null>(null)
  // The draft stays while the job runs and when it fails. After a success it is replaced by the values read again
  // once the job ended (`fresh`: the time it ended), unless something was typed since the save (`sent`: the rows it
  // carried); no second save starts before.
  const [running, setRunning] = React.useState(false)
  const [fresh, setFresh] = React.useState<number | null>(null)
  const sent = React.useRef<typeof rows>(null)
  React.useEffect(() => {
    if (data && rows === null) setRows(data.env)
  }, [data, rows])
  React.useEffect(() => {
    if (fresh !== null && data && dataUpdatedAt >= fresh) {
      if (rows === sent.current) setRows(data.env)
      setFresh(null)
    }
  }, [fresh, data, dataUpdatedAt, rows])
  if (error) return <p className="text-xs text-destructive">{errorMessage(error)}</p>
  if (!rows || !data) return null
  const set = (i: number, k: 'key' | 'value', v: string) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: k === 'key' ? v.toUpperCase().replace(/[^A-Z0-9_]/g, '_') : v } : r)))
  const changed = JSON.stringify(rows) !== JSON.stringify(data.env)
  return (
    <div className="grid gap-2" data-testid="infra-app-settings">
      {rows.map((r, i) => (
        <div key={i} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)_auto] gap-1.5">
          <Input value={r.key} onChange={(e) => set(i, 'key', e.target.value)} className="h-8 font-mono text-xs" placeholder="KEY" aria-label={t('infra.app.envKey')} />
          <Input value={r.value} onChange={(e) => set(i, 'value', e.target.value)} className="h-8 font-mono text-xs" aria-label={t('infra.app.envValue')} />
          <Button variant="ghost" size="icon-sm" onClick={() => setRows(rows.filter((_, j) => j !== i))} aria-label={t('common.remove')}>
            <X />
          </Button>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" onClick={() => setRows([...rows, { key: '', value: '' }])}>
          {t('infra.app.envAdd')}
        </Button>
        {changed && (
          <Button
            size="sm"
            className="ml-auto"
            loading={save.isPending}
            disabled={running || fresh !== null}
            onClick={() => {
              sent.current = rows
              save.mutate({ name, env: Object.fromEntries(rows.filter((r) => r.key).map((r) => [r.key, r.value])) }, { onSuccess: (x) => (setRunning(true), setJob(x.job)) })
            }}
          >
            {t('infra.app.envSave')}
          </Button>
        )}
      </div>
      {data.secrets.length > 0 && <p className="text-xs text-muted-foreground">{t('infra.app.envSecrets', { list: data.secrets.join(', ') })}</p>}
      {job && (
        <JobView
          key={job}
          id={job}
          onDone={(j) => {
            setRunning(false)
            if (j.status === 'done') setFresh(Date.now())
          }}
          onClose={() => (setJob(null), setRunning(false), setFresh(null))}
        />
      )}
    </div>
  )
}

/** The name of an app this page can act on; null for a container of somebody else. */
const managedName = (r: InfraResource) => (r.location === 'local' && r.details.recipe?.type === 'docker-app' ? r.id.split(':').slice(2).join(':') : null)

/** The buttons of the app, at the top of its page. */
export function AppActions({ r }: { r: InfraResource }) {
  const t = useT()
  const name = managedName(r)
  const { data: app, error } = useInfraApp(name)
  const act = useInfraAppAction()
  const update = useAppUpdate()
  const [job, setJob] = React.useState<string | null>(null)
  if (!name) return <p className="text-[13px] text-muted-foreground">{t('infra.app.unmanaged')}</p>
  const running = (app?.containers || []).some((c) => c.state === 'running')
  const busy = (verb: string) => act.isPending && act.variables?.verb === verb
  return (
    <div className="grid gap-3" data-testid="infra-app-panel">
      <div className="flex flex-wrap gap-2">
        {running ? (
          <>
            <Button size="sm" variant="outline" loading={busy('restart')} onClick={() => act.mutate({ name, verb: 'restart' })}>
              <RotateCw /> {t('infra.app.restart')}
            </Button>
            <Button size="sm" variant="outline" loading={busy('stop')} onClick={() => act.mutate({ name, verb: 'stop' })}>
              <Square /> {t('infra.app.stop')}
            </Button>
          </>
        ) : (
          <Button size="sm" loading={busy('start')} onClick={() => act.mutate({ name, verb: 'start' })}>
            <Play /> {t('infra.app.start')}
          </Button>
        )}
        <Button size="sm" variant="outline" loading={update.isPending} disabled={!!job} onClick={() => update.mutate({ name }, { onSuccess: (x) => setJob(x.job) })} title={t('infra.app.updateHint')} data-testid="infra-app-update">
          <ArrowUpCircle /> {t('infra.app.update')}
        </Button>
      </div>
      {job && <JobView id={job} onClose={() => setJob(null)} />}
      {(act.error || error) && <p className="text-xs text-destructive">{errorMessage(act.error || error)}</p>}
    </div>
  )
}

/** The lines of the app under its buttons: logs, settings, its page in Harness. */
export function AppFolds({ r }: { r: InfraResource }) {
  const t = useT()
  const navigate = useNavigate()
  const name = managedName(r)
  const { data: app } = useInfraApp(name)
  const act = useInfraAppAction()
  const [notes, setNotes] = React.useState<string[]>([])
  if (!name) return null
  const page = app ? app.page : r.details.recipe?.page
  const url = app ? app.url : r.details.recipe?.url
  const run = (verb: 'page' | 'unpage') =>
    act.mutate(
      { name, verb },
      {
        onSuccess: (res) => {
          setNotes(res?.notes || [])
          if (verb === 'page' && res?.route) navigate(res.route)
        },
      },
    )
  return (
    <>
      <Fold icon={FileText} title={t('infra.app.logs')} testid="infra-app-logs-fold">
        <Logs name={name} />
      </Fold>
      <Fold icon={SlidersHorizontal} title={t('infra.app.settings')} testid="infra-app-settings-fold">
        <Settings name={name} />
      </Fold>
      <Fold icon={AppWindow} title={t('infra.app.pageTitle')} hint={page ? t('infra.on') : t('infra.offShort')}>
        <p className="text-[13px] text-muted-foreground">{url ? t('infra.app.pageHint') : t('infra.app.pageNoUrl')}</p>
        <div className="flex flex-wrap gap-2">
          {page ? (
            <>
              <Button size="sm" onClick={() => navigate(`/x/${page}`)} data-testid="infra-app-open-page">
                <AppWindow /> {t('infra.app.openPage')}
              </Button>
              <Button size="sm" variant="ghost" loading={act.isPending} onClick={() => run('unpage')}>
                {t('infra.app.unpage')}
              </Button>
            </>
          ) : (
            <Button size="sm" variant="outline" disabled={!url} loading={act.isPending} onClick={() => run('page')} data-testid="infra-app-page">
              <AppWindow /> {t('infra.app.page')}
            </Button>
          )}
        </div>
        {notes.map((n) => (
          <p key={n} className="rounded-lg bg-warning/10 p-2 text-xs text-warning">
            {n}
          </p>
        ))}
        {act.error && <p className="text-xs text-destructive">{errorMessage(act.error)}</p>}
      </Fold>
    </>
  )
}
