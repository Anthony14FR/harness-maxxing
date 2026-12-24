// What acts on this server from a resource's page (server/maxxing/infra/hosting.py, backups.py): the buttons of a site
// (deploy, restart its service), then lines that open - its logs, its deployment, the backups of a resource, the copy of
// backups off the server and the last actions (on this server's page), the removal.
// Every long action starts a job, followed in place (JobView).
import * as React from 'react'
import { Archive, CheckCircle2, CircleAlert, CloudUpload, FileText, GitBranch, History, Loader2, Rocket, RotateCw, Trash2, Undo2 } from 'lucide-react'
import {
  useInfraBackupRun, useInfraBackups, useInfraHosting, useInfraNightly, useInfraRemote, useInfraRemoteTest, useInfraRemovable, useInfraRemove,
  useInfraRestore, useSiteAutodeploy, useSiteDeploy, useSiteGit, useUnitLogs, useUnitRestart,
} from '@/lib/queries'
import type { InfraResource } from '@/lib/types'
import { errorMessage } from '@/lib/api'
import { fmtBytes, fmtRelative } from '@/lib/format'
import { tDyn, useLang, useT } from '@/i18n'
import { Badge, Button, Checkbox, CopyButton, FormField, Input, Select, Switch, confirm } from '@/components/ui'
import { JobView } from './JobView'
import { recordTest, remoteGone, startOnce, type RemoteTest } from './hostingLogic'
import { Fold } from './shared'

type Git = { repo: string; branch: string; build: string; output: string; commit?: string; deployed?: number; hook?: string | null }
const gitOf = (r: InfraResource) => (r.location === 'local' ? (r.details.recipe?.git as Git | undefined) : undefined)
/** The systemd services the probe found behind a site of this server. */
const unitsOf = (r: InfraResource) =>
  r.location === 'local' ? [...new Set(((r.details.services || []) as { unit?: string }[]).map((s) => s.unit).filter((u): u is string => !!u && u.endsWith('.service')))] : []
export const hasSiteActions = (r: InfraResource) => r.kind === 'site' && (!!gitOf(r) || unitsOf(r).length > 0)

/** The buttons of a site, at the top of its page: deploy it again (Git), restart the service behind it. */
export function SiteActions({ r }: { r: InfraResource }) {
  const t = useT()
  const lang = useLang()
  const git = gitOf(r)
  const units = unitsOf(r)
  const deploy = useSiteDeploy()
  const restart = useUnitRestart()
  const [job, setJob] = React.useState<string | null>(null)
  const gate = React.useRef(false)
  return (
    <div className="grid gap-3" data-testid="infra-site-actions">
      <div className="flex flex-wrap items-center gap-2">
        {git && (
          <Button size="sm" loading={deploy.isPending} disabled={!!job} onClick={() => startOnce(gate, (release) => deploy.mutate({ id: r.id }, { onSuccess: (x) => setJob(x.job), onError: release }))} data-testid="infra-deploy">
            <Rocket /> {t('infra.git.deploy')}
          </Button>
        )}
        {units.map((u) => (
          <Button
            key={u}
            size="sm"
            variant="outline"
            title={u}
            loading={restart.isPending && restart.variables?.unit === u}
            onClick={async () => (await confirm({ title: t('infra.svc.restartTitle', { unit: u }), description: t('infra.svc.restartDesc'), confirmText: t('infra.app.restart') })) && restart.mutate({ unit: u })}
          >
            <RotateCw /> {t('infra.app.restart')}
            {units.length > 1 && <span className="font-mono text-xs">{u.replace(/\.service$/, '')}</span>}
          </Button>
        ))}
        {git && <span className="text-xs text-muted-foreground">{git.commit ? t('infra.git.last', { commit: git.commit, when: git.deployed ? fmtRelative(git.deployed, lang) : '' }) : t('infra.git.first')}</span>}
      </div>
      {restart.data && <p className="text-xs text-muted-foreground">{t('infra.svc.active', { unit: restart.data.unit, state: restart.data.active })}</p>}
      {job && <JobView id={job} onClose={() => { gate.current = false; setJob(null) }} />}
    </div>
  )
}

/** The lines of a site under its buttons: the logs of its service, how it is deployed. */
export function SiteFolds({ r }: { r: InfraResource }) {
  const t = useT()
  const git = gitOf(r)
  const units = unitsOf(r)
  return (
    <>
      {units.length > 0 && (
        <Fold icon={FileText} title={t('infra.app.logs')} testid="infra-site-logs">
          {units.map((u) => (
            <div key={u} className="grid gap-1.5">
              {units.length > 1 && <code className="font-mono text-xs text-muted-foreground">{u}</code>}
              <UnitLogs unit={u} />
            </div>
          ))}
        </Fold>
      )}
      {git && <GitSite r={r} git={git} />}
    </>
  )
}

/** How a site made from a Git repository is deployed: branch, build command, deploy on each push. */
function GitSite({ r, git }: { r: InfraResource; git: Git }) {
  const t = useT()
  const save = useSiteGit()
  const auto = useSiteAutodeploy()
  const [f, setF] = React.useState({ branch: git.branch || 'main', build: git.build || '' })
  React.useEffect(() => setF({ branch: git.branch || 'main', build: git.build || '' }), [git.branch, git.build])
  const changed = f.branch !== git.branch || f.build !== (git.build || '')
  const hook = auto.data
  return (
    <Fold icon={GitBranch} title={t('infra.git.title')} hint={git.repo.replace(/^https?:\/\//, '').replace(/\.git$/, '')} testid="infra-git-site">
      <div className="grid gap-2 sm:grid-cols-[10rem_1fr]">
        <FormField label={t('infra.new.branch')}>
          <Input value={f.branch} onChange={(e) => setF({ ...f, branch: e.target.value })} className="h-8 text-xs" />
        </FormField>
        <FormField label={t('infra.new.build')}>
          <Input value={f.build} onChange={(e) => setF({ ...f, build: e.target.value })} placeholder="npm ci && npm run build" className="h-8 font-mono text-xs" />
        </FormField>
      </div>
      {changed && (
        <Button size="sm" variant="outline" className="justify-self-start" loading={save.isPending} onClick={() => save.mutate({ id: r.id, branch: f.branch, build: f.build })}>
          {t('common.save')}
        </Button>
      )}
      <label className="flex items-center justify-between gap-3 border-t pt-3 text-[13px]">
        <span className="grid gap-0.5">
          <span className="font-medium">{t('infra.git.auto')}</span>
          <span className="text-xs text-muted-foreground">{t('infra.git.autoHint')}</span>
        </span>
        <Switch checked={!!git.hook} disabled={auto.isPending} onCheckedChange={(on) => auto.mutate({ id: r.id, on })} />
      </label>
      {hook?.secret && hook.url && (
        <div className="grid gap-1.5 rounded-lg border border-primary/30 bg-primary/5 p-2.5 text-[13px]" data-testid="infra-git-hook">
          <p>{t('infra.git.hookSteps')}</p>
          <span className="text-xs text-muted-foreground">{t('infra.git.payloadUrl')}</span>
          <div className="flex items-center gap-1.5">
            <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 font-mono text-[11px]">{hook.url}</code>
            <CopyButton text={hook.url} />
          </div>
          <span className="text-xs text-muted-foreground">{t('infra.git.secret')}</span>
          <div className="flex items-center gap-1.5">
            <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 font-mono text-[11px]">{hook.secret}</code>
            <CopyButton text={hook.secret} />
          </div>
          <p className="text-xs text-muted-foreground">{t('infra.git.secretOnce')}</p>
        </div>
      )}
    </Fold>
  )
}

function UnitLogs({ unit }: { unit: string }) {
  const t = useT()
  const { data, error, isLoading } = useUnitLogs(unit, true)
  const pre = React.useRef<HTMLPreElement>(null)
  React.useEffect(() => {
    if (pre.current) pre.current.scrollTop = pre.current.scrollHeight
  }, [data?.logs])
  return error ? (
    <p className="text-sm text-destructive">{errorMessage(error)}</p>
  ) : (
    <pre ref={pre} className="max-h-[50vh] min-h-32 overflow-auto rounded-lg bg-muted p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-all">
      {isLoading ? '…' : data?.logs || t('infra.app.noLogs')}
    </pre>
  )
}

/** The id of what this page may back up or remove: made on this server, an app only when Harness installed it. */
const ownId = (r: InfraResource) =>
  r.location === 'local' && ['site', 'app', 'database', 'bucket'].includes(r.kind) && (r.kind !== 'app' || r.details.recipe?.type === 'docker-app') ? r.id : null

/** Backups of one resource: the copies kept here, back up now, restore one, every night (apps). */
export function Backups({ r, onServer }: { r: InfraResource; onServer: () => void }) {
  const t = useT()
  const lang = useLang()
  const { data: b, error } = useInfraBackups(ownId(r))
  const run = useInfraBackupRun()
  const restore = useInfraRestore()
  const nightly = useInfraNightly()
  const [job, setJob] = React.useState<string | null>(null)
  const gate = React.useRef(false)
  if (!b || error) return null
  const ask = async (file: string) => {
    const ok = await confirm({ title: t('infra.bk.restoreTitle'), description: t(`infra.bk.restoreDesc_${b.kind}`), destructive: true, confirmText: t('infra.bk.restore'), typeToConfirm: file })
    if (ok) startOnce(gate, (release) => restore.mutate({ id: r.id, file, confirm: file }, { onSuccess: (x) => setJob(x.job), onError: release }))
  }
  return (
    <Fold icon={Archive} title={t('infra.sec.backups')} hint={b.files[0] ? t('infra.bk.last', { when: fmtRelative(b.files[0].at, lang) }) : t('infra.bk.noneShort')} defaultOpen={r.kind === 'database'} testid="infra-backups">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" loading={run.isPending} disabled={!!job} onClick={() => startOnce(gate, (release) => run.mutate({ id: r.id }, { onSuccess: (x) => setJob(x.job), onError: release }))} data-testid="infra-backup-now">
          <Archive /> {t('infra.bk.now')}
        </Button>
        {b.kind === 'app' ? (
          <label className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
            {t('infra.bk.nightly')}
            <Switch checked={b.nightly} disabled={nightly.isPending} onCheckedChange={(on) => nightly.mutate({ id: r.id, on })} />
          </label>
        ) : (
          <span className="ml-auto text-xs text-muted-foreground">{t('infra.bk.nightlyOn')}</span>
        )}
      </div>
      {b.kind === 'app' && <p className="text-xs text-muted-foreground">{t('infra.bk.appStops')}</p>}
      {job && <JobView id={job} onClose={() => { gate.current = false; setJob(null) }} />}
      {b.files.length ? (
        <ul className="grid divide-y rounded-lg border">
          {b.files.map((f) => (
            <li key={f.name} className="flex items-center gap-2 px-2.5 py-1.5 text-[13px]">
              <History className="size-3.5 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate" title={f.name}>
                {fmtRelative(f.at, lang)}
              </span>
              <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{fmtBytes(f.size)}</span>
              <Button size="sm" variant="ghost" disabled={!!job} onClick={() => ask(f.name)} data-testid="infra-restore">
                <Undo2 /> {t('infra.bk.restore')}
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-[13px] text-muted-foreground">{t('infra.bk.none')}</p>
      )}
      <button type="button" onClick={onServer} className="flex items-center gap-1.5 justify-self-start text-xs text-muted-foreground hover:text-foreground">
        <CloudUpload className="size-3.5" /> {b.remote ? t('infra.bk.remoteOn', { name: b.remote }) : t('infra.bk.remoteOff')}
      </button>
    </Fold>
  )
}

/** On this server's page: what Infra did last here (creations, updates, backups). */
export function LastActions({ onOpen }: { onOpen: (id: string) => void }) {
  const t = useT()
  const lang = useLang()
  const { data: h } = useInfraHosting()
  const jobs = (h?.jobs || []).slice(0, 12)
  if (!jobs.length) return null
  return (
    <Fold icon={History} title={t('infra.home.jobs')} hint={`${jobs[0].title} · ${fmtRelative(jobs[0].started, lang)}`}>
      <ul className="-mx-1.5 grid gap-0.5">
        {jobs.map((j) => (
          <li key={j.id}>
            <button type="button" onClick={() => onOpen(j.target)} className="flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left text-[13px] hover:bg-muted pointer-coarse:min-h-10">
              {j.status === 'running' ? <Loader2 className="size-3.5 animate-spin text-muted-foreground" /> : j.status === 'done' ? <CheckCircle2 className="size-3.5 text-success" /> : <CircleAlert className="size-3.5 text-destructive" />}
              <span className="min-w-0 flex-1 truncate">{j.title}</span>
              <span className="shrink-0 text-xs text-muted-foreground">{fmtRelative(j.started, lang)}</span>
            </button>
          </li>
        ))}
      </ul>
    </Fold>
  )
}

/** On this server's page: send every backup to a bucket elsewhere too (a set of S3 keys of the vault). */
export function RemoteBackups() {
  const t = useT()
  const { data: h } = useInfraHosting()
  const set = useInfraRemote()
  const test = useInfraRemoteTest()
  // the result belongs to the destination that was tested: a late answer for another one is kept under its own name
  const [tests, setTests] = React.useState<Record<string, RemoteTest | undefined>>({})
  const runTest = (name: string) => {
    setTests((x) => recordTest(x, name, null))
    test.mutate({ name }, { onSuccess: (r) => setTests((x) => recordTest(x, name, { key: r.key })), onError: (error) => setTests((x) => recordTest(x, name, { error })) })
  }
  const [pick, setPick] = React.useState<string>('')
  React.useEffect(() => setPick(h?.remote || ''), [h?.remote])
  if (!h) return null
  const gone = remoteGone(h.remote, h.remotes)
  const shown = pick ? tests[pick] : undefined
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-2.5" data-testid="infra-remote-backups">
      <p className="text-[13px] text-muted-foreground">{t('infra.bk.remoteDesc')}</p>
      {h.remotes.length ? (
        <div className="flex flex-wrap items-center gap-2">
          <Select value={pick || '_none'} onValueChange={(x) => setPick(x === '_none' ? '' : x)} options={[{ value: '_none', label: t('infra.bk.remoteNone') }, ...h.remotes.map((n) => ({ value: n, label: n }))]} className="h-8 w-auto max-w-full min-w-44 text-xs" aria-label={t('infra.bk.remoteTitle')} />
          {pick && (
            <Button size="sm" variant="outline" loading={test.isPending && test.variables?.name === pick} onClick={() => runTest(pick)}>
              {t('infra.bk.test')}
            </Button>
          )}
          {pick !== (h.remote || '') && (
            <Button size="sm" loading={set.isPending} onClick={() => set.mutate({ name: pick })}>
              {t('common.save')}
            </Button>
          )}
        </div>
      ) : (
        <p className="rounded-lg bg-muted p-2.5 text-xs text-muted-foreground">{t('infra.bk.remoteHowTo')}</p>
      )}
      {shown?.key && <p className="text-xs text-success">{t('infra.bk.testOk', { key: shown.key })}</p>}
      {(shown?.error || set.error) && <p className="text-xs text-destructive">{errorMessage(shown?.error || set.error)}</p>}
      {gone && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg bg-destructive/10 p-2.5 text-xs text-destructive" role="alert" data-testid="infra-remote-gone">
          <span className="min-w-0 flex-1 break-words">{t('infra.bk.remoteGone', { name: h.remote || '' })}</span>
          <Button size="sm" variant="outline" loading={set.isPending} onClick={() => set.mutate({ name: '' })} data-testid="infra-remote-local">
            {t('infra.bk.remoteNone')}
          </Button>
        </div>
      )}
      {h.remote && !gone && <Badge variant="muted" className="max-w-full justify-self-start break-all whitespace-normal">{t('infra.bk.remoteOn', { name: h.remote })}</Badge>}
    </div>
  )
}

/** Remove a resource made here: what happens, keep or delete its data, a backup first, the name typed to confirm. */
export function DangerZone({ r, onGone }: { r: InfraResource; onGone: () => void }) {
  const t = useT()
  const { data: info, error } = useInfraRemovable(ownId(r))
  const remove = useInfraRemove()
  const [purge, setPurge] = React.useState(false)
  const [job, setJob] = React.useState<string | null>(null)
  const gate = React.useRef(false)
  if (!info || error) return null
  const go = async () => {
    const ok = await confirm({
      title: t('infra.rm.title', { name: info.name }),
      description: tDyn(t, `infra.rm.desc_${info.kind}${info.forget ? '_forget' : ''}`, '') + (info.backup ? ' ' + t('infra.rm.backupFirst') : ''),
      destructive: true,
      confirmText: t('infra.rm.remove'),
      typeToConfirm: info.name,
    })
    if (ok) startOnce(gate, (release) => remove.mutate({ id: r.id, confirm: info.name, purge }, { onSuccess: (x) => setJob(x.job), onError: release }))
  }
  return (
    <Fold icon={Trash2} title={t('infra.sec.danger')} testid="infra-danger">
      <p className="text-[13px] text-muted-foreground">{tDyn(t, `infra.rm.desc_${info.kind}${info.forget ? '_forget' : ''}`, '')}</p>
      {info.data && (
        <label className="flex items-center gap-2 text-[13px]">
          <Checkbox checked={purge} onCheckedChange={(x) => setPurge(!!x)} /> {t('infra.rm.purge', { dir: info.data })}
        </label>
      )}
      <Button size="sm" variant="outline" className="justify-self-start border-destructive/40 text-destructive hover:bg-destructive/10" disabled={!!job} loading={remove.isPending} onClick={go} data-testid="infra-remove">
        <Trash2 /> {t('infra.rm.remove')}
      </Button>
      {job && <JobView id={job} onDone={(j) => j.status === 'done' && setTimeout(onGone, 1200)} onClose={() => { gate.current = false; setJob(null) }} />}
    </Fold>
  )
}
