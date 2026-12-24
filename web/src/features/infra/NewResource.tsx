// Infra -> New (?new=<kind>&from=<source>): put something on this server from a short form, without the chat. First the
// gallery (a site, an app of the catalogue: one tile each), then the form of the tile: a name, an address, Create. What
// has a good default (project, branch, build) waits under Options. The form starts a background job
// (server/maxxing/infra/hosting.py), followed in the page; when it is done, a button opens the new resource.
import * as React from 'react'
import {
  BarChart3, Boxes, ChevronDown, Code2, Container, Database, ExternalLink, FileText, FolderGit2, FolderOpen, FolderPlus, HardDrive, Newspaper, Plug, Plus,
  ShieldCheck, Sparkles, StickyNote, Workflow, Activity,
} from 'lucide-react'
import { useInfraCreate, useInfraHosting, type CatalogApp, type CreateSpec, type InfraJob } from '@/lib/queries'
import { errorMessage } from '@/lib/api'
import { cn } from '@/lib/utils'
import { tDyn, useT } from '@/i18n'
import { Button, Card, Checkbox, FormField, Input, Segmented, Select, Sensitive, Skeleton, Textarea, useMask } from '@/components/ui'
import { JobView } from './JobView'
import { AskClaude } from './AskClaude'
import { DomainForm, ServerForm } from './ServerConnect'
import { Fold } from './shared'
import { startOnce } from './hostingLogic'

export type NewKind = 'site' | 'app' | 'database' | 'bucket' | 'domain' | 'server'
export const NEW_KINDS: NewKind[] = ['site', 'app', 'database', 'bucket', 'domain', 'server']
type Icon = React.ComponentType<{ className?: string }>
export type SiteSource = 'empty' | 'git' | 'folder' | 'port'
const SITE_SOURCES: { id: SiteSource; icon: Icon }[] = [
  { id: 'empty', icon: FolderPlus },
  { id: 'git', icon: FolderGit2 },
  { id: 'folder', icon: FolderOpen },
  { id: 'port', icon: Plug },
]
const COMPOSE = 'compose'
const CATEGORY_ICON: Record<string, Icon> = {
  automation: Workflow, monitoring: Activity, security: ShieldCheck, analytics: BarChart3, dev: Code2, website: Newspaper, files: HardDrive, notes: StickyNote,
}

function Tile({ icon: Icon, title, desc, onClick, testid }: { icon: Icon; title: string; desc: string; onClick: () => void; testid: string }) {
  return (
    <li>
      <button type="button" onClick={onClick} className="flex h-full w-full items-start gap-3 rounded-xl border bg-card p-3.5 text-left transition-colors hover:border-primary/50 hover:bg-fill-1" data-testid={testid}>
        <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary">
          <Icon className="size-4.5" />
        </span>
        <span className="grid min-w-0 gap-0.5">
          <span className="text-sm font-medium">{title}</span>
          <span className="text-[13px] leading-snug text-muted-foreground">{desc}</span>
        </span>
      </button>
    </li>
  )
}

/** What to put online: a site or a ready-made app, one tile each. Also what the Sites tab shows when it is empty. */
export function Gallery({ onPick }: { onPick: (kind: 'site' | 'app', from: string) => void }) {
  const t = useT()
  const { data: h, isLoading } = useInfraHosting()
  const grid = 'grid grid-cols-[repeat(auto-fill,minmax(13rem,1fr))] gap-2.5'
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6" data-testid="infra-gallery">
      <section className="grid gap-2.5">
        <h2 className="text-sm font-semibold">{t('infra.new.sites')}</h2>
        <ul className={grid}>
          {SITE_SOURCES.map((x) => (
            <Tile key={x.id} icon={x.icon} title={t(`infra.new.src_${x.id}`)} desc={t(`infra.new.src_${x.id}Desc`)} onClick={() => onPick('site', x.id)} testid={`infra-new-site-${x.id}`} />
          ))}
        </ul>
      </section>
      <section className="grid gap-2.5">
        <h2 className="text-sm font-semibold">{t('infra.new.apps')}</h2>
        {isLoading ? (
          <Skeleton className="h-40 rounded-xl" />
        ) : (
          <ul className={grid}>
            {(h?.catalog || []).map((a) => (
              <Tile key={a.id} icon={CATEGORY_ICON[a.category] || Container} title={a.name} desc={tDyn(t, `infra.cat.${a.id}`, a.summary)} onClick={() => onPick('app', a.id)} testid={`infra-catalog-${a.id}`} />
            ))}
            <Tile icon={FileText} title={t('infra.new.compose')} desc={t('infra.new.composeDesc')} onClick={() => onPick('app', COMPOSE)} testid="infra-catalog-compose" />
          </ul>
        )}
      </section>
      <Ask kind="app" />
    </div>
  )
}

/** Anything the forms do not do: Claude, folded until asked. */
function Ask({ kind }: { kind: 'app' | 'database' | 'bucket' }) {
  const t = useT()
  return (
    <Card className="overflow-hidden">
      <Fold icon={Sparkles} title={t('infra.new.askTitle')} hint={t('infra.ask')} testid="infra-new-ask">
        <p className="text-[13px] text-muted-foreground">{t(`infra.new.ask_${kind}`)}</p>
        <AskClaude title={t('infra.new.title')} context={`On this server (Infra, skill maxxing-infra): create ${kind === 'app' ? 'a site or an app' : `a ${kind}`} the standard way.`} placeholder={t(`infra.new.askPh_${kind}`)} />
      </Fold>
    </Card>
  )
}

/** What has a good default, out of the way. */
function Options({ children }: { children: React.ReactNode }) {
  const t = useT()
  const [open, setOpen] = React.useState(false)
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <button type="button" onClick={() => setOpen((x) => !x)} aria-expanded={open} className="flex items-center gap-1.5 justify-self-start text-[13px] text-muted-foreground hover:text-foreground pointer-coarse:min-h-10" data-testid="infra-new-options">
        <ChevronDown className={cn('size-4 transition-transform duration-200', !open && '-rotate-90')} /> {t('infra.new.options')}
      </button>
      {open && <div className="mx-unfold grid grid-cols-[minmax(0,1fr)] gap-3">{children}</div>}
    </div>
  )
}

function NameField({ name, onName, placeholder, hint, focus = true }: { name: string; onName: (v: string) => void; placeholder: string; hint?: string; focus?: boolean }) {
  const t = useT()
  return (
    <FormField label={t('infra.new.name')} hint={hint}>
      <Input value={name} onChange={(e) => onName(e.target.value.toLowerCase())} placeholder={placeholder} autoFocus={focus} required data-testid="infra-new-name" />
    </FormField>
  )
}

function ProjectField({ project, onProject, projects }: { project: string; onProject: (v: string) => void; projects: string[] }) {
  const t = useT()
  const mask = useMask()
  return (
    <FormField label={t('infra.project')}>
      <Select value={project || '_none'} onValueChange={(x) => onProject(x === '_none' ? '' : x)} options={[{ value: '_none', label: t('infra.noProject') }, ...projects.map((p) => ({ value: p, label: mask(p) }))]} />
    </FormField>
  )
}

/** Where a site or an app answers: on Harness's address (/name/), only on this server, or its own address. */
function Address({ mode, onMode, host, onHost, dns, onDns, name, domains, harnessHost, allowPath, allowLocal, required }: {
  mode: 'path' | 'local' | 'host'; onMode: (m: 'path' | 'local' | 'host') => void; host: string; onHost: (v: string) => void; dns: boolean; onDns: (v: boolean) => void
  name: string; domains: string[]; harnessHost: string | null; allowPath: boolean; allowLocal: boolean; required: boolean
}) {
  const t = useT()
  const options = [
    ...(allowPath && !required ? [{ value: 'path' as const, label: t('infra.new.addrPath') }] : []),
    ...(allowLocal && !required ? [{ value: 'local' as const, label: t('infra.new.addrLocal') }] : []),
    { value: 'host' as const, label: t('infra.new.addrHost') },
  ]
  return (
    <div className="grid gap-2">
      <span className="text-sm font-medium">{t('infra.new.address')}</span>
      {options.length > 1 && <Segmented value={mode} onChange={onMode} options={options} size="sm" aria-label={t('infra.new.address')} />}
      {mode === 'path' && <p className="text-[13px] text-muted-foreground">{t('infra.new.addrPathHint', { url: `https://${harnessHost || '…'}/${name || '<name>'}/` })}</p>}
      {mode === 'local' && <p className="text-[13px] text-muted-foreground">{t('infra.new.addrLocalHint')}</p>}
      {mode === 'host' && (
        <>
          <Input value={host} onChange={(e) => onHost(e.target.value.trim().toLowerCase())} placeholder={`${name || 'app'}.example.com`} required data-testid="infra-new-host" />
          {/* one click instead of typing: the name on a domain of the user */}
          {!!name && !host && domains.length > 0 && (
            <span className="flex flex-wrap gap-1.5">
              {domains.slice(0, 3).map((d) => (
                <Button key={d} type="button" variant="outline" size="sm" onClick={() => onHost(`${name.replace(/_/g, '-')}.${d}`)} data-testid="infra-new-suggest">
                  <Sensitive length={14}>{`${name.replace(/_/g, '-')}.${d}`}</Sensitive>
                </Button>
              ))}
            </span>
          )}
          <label className="flex items-center gap-2 text-[13px] text-muted-foreground">
            <Checkbox checked={dns} onCheckedChange={(x) => onDns(!!x)} /> {t('infra.new.dns')}
          </label>
          <p className="text-xs text-muted-foreground">{t('infra.new.hostHint')}</p>
        </>
      )}
    </div>
  )
}

function useCommon(first = '') {
  const [name, setName] = React.useState(first)
  const [project, setProject] = React.useState('')
  const [host, setHost] = React.useState('')
  const [dns, setDns] = React.useState(true)
  return { name, setName, project, setProject, host, setHost, dns, setDns }
}

function SiteForm({ busy, source, onSubmit, projects, domains, harnessHost, pathSites, sitesRoot }: { busy: boolean; source: SiteSource; onSubmit: (s: CreateSpec) => void; projects: string[]; domains: string[]; harnessHost: string | null; pathSites: boolean; sitesRoot: string }) {
  const t = useT()
  const c = useCommon()
  const [mode, setMode] = React.useState<'path' | 'local' | 'host'>(pathSites ? 'path' : 'host')
  const [f, setF] = React.useState({ repo: '', branch: 'main', build: '', output: '', dir: '', port: '' })
  // the name comes from the repository until it is typed
  const auto = React.useRef('')
  const repo = (v: string) => {
    setF({ ...f, repo: v })
    const name = (/([^/:]+?)(?:\.git)?\/?$/.exec(v.trim())?.[1] || '').toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '')
    if (/[/:]/.test(v) && (!c.name || c.name === auto.current)) c.setName((auto.current = name))
  }
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    onSubmit({
      kind: 'site', name: c.name, project: c.project || undefined, source, host: mode === 'host' ? c.host : undefined, dns: mode === 'host' && c.dns,
      ...(source === 'git' ? { repo: f.repo.trim(), branch: f.branch.trim() || 'main', build: f.build.trim(), output: f.output.trim() } : {}),
      ...(source === 'folder' ? { dir: f.dir.trim() } : {}),
      ...(source === 'port' ? { port: Number(f.port) || 0 } : {}),
    })
  }
  return (
    <form onSubmit={submit} className="grid gap-4" data-testid="infra-new-site-form">
      <p className="text-[13px] text-muted-foreground">{t(`infra.new.src_${source}Hint`, { dir: `${sitesRoot}/${c.name || '<name>'}` })}</p>
      {source === 'git' && (
        <FormField label={t('infra.new.repo')} hint={t('infra.new.repoHint')}>
          <Input value={f.repo} onChange={(e) => repo(e.target.value)} placeholder="https://github.com/acme/site.git" required autoFocus data-testid="infra-new-repo" />
        </FormField>
      )}
      {source === 'folder' && (
        <FormField label={t('infra.new.dir')}>
          <Input value={f.dir} onChange={(e) => setF({ ...f, dir: e.target.value })} placeholder="/srv/sites/blog" required className="font-mono text-xs" />
        </FormField>
      )}
      {source === 'port' && (
        <FormField label={t('infra.new.port')} hint={t('infra.new.portHint')}>
          <Input value={f.port} onChange={(e) => setF({ ...f, port: e.target.value.replace(/\D/g, '') })} inputMode="numeric" placeholder="3000" required className="w-32" />
        </FormField>
      )}
      <NameField name={c.name} onName={c.setName} placeholder="blog" hint={t('infra.new.nameHint')} focus={source !== 'git'} />
      <Address mode={mode} onMode={setMode} host={c.host} onHost={c.setHost} dns={c.dns} onDns={c.setDns} name={c.name} domains={domains} harnessHost={harnessHost} allowPath={pathSites} allowLocal={false} required={!pathSites} />
      <Options>
        {source === 'git' && (
          <div className="grid gap-3 sm:grid-cols-2">
            <FormField label={t('infra.new.branch')}>
              <Input value={f.branch} onChange={(e) => setF({ ...f, branch: e.target.value })} />
            </FormField>
            <FormField label={t('infra.new.output')} hint={t('infra.new.outputHint')}>
              <Input value={f.output} onChange={(e) => setF({ ...f, output: e.target.value })} placeholder="dist" />
            </FormField>
            <FormField label={t('infra.new.build')} hint={t('infra.new.buildHint')} className="sm:col-span-2">
              <Input value={f.build} onChange={(e) => setF({ ...f, build: e.target.value })} placeholder="npm ci && npm run build" className="font-mono text-xs" />
            </FormField>
          </div>
        )}
        <ProjectField project={c.project} onProject={c.setProject} projects={projects} />
      </Options>
      <Button type="submit" className="justify-self-start" disabled={!c.name || busy} data-testid="infra-new-submit">
        <Plus /> {t('infra.new.createSite')}
      </Button>
    </form>
  )
}

function AppForm({ busy, from, app, onSubmit, projects, domains, docker }: { busy: boolean; from: string; app: CatalogApp | undefined; onSubmit: (s: CreateSpec) => void; projects: string[]; domains: string[]; docker: boolean }) {
  const t = useT()
  const c = useCommon(app ? from : '')
  const [compose, setCompose] = React.useState('')
  const needsHost = !!app?.needs_host
  const [mode, setMode] = React.useState<'path' | 'local' | 'host'>('host')
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const own = needsHost || mode === 'host'
    onSubmit({ kind: 'app', name: c.name, project: c.project || undefined, host: own ? c.host : undefined, dns: own && c.dns, ...(app ? { catalog: from } : { compose }) })
  }
  return (
    <form onSubmit={submit} className="grid gap-4" data-testid="infra-new-app-form">
      <p className="text-[13px] text-muted-foreground">
        {app ? tDyn(t, `infra.cat.${app.id}`, app.summary) : t('infra.new.composeDesc')}{' '}
        {app && (
          <a href={app.web} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-primary hover:underline">
            {new URL(app.web).host} <ExternalLink className="size-3" />
          </a>
        )}
      </p>
      {!app && (
        <FormField label={t('infra.new.composeFile')} hint={t('infra.new.composeHint')}>
          <Textarea value={compose} onChange={(e) => setCompose(e.target.value)} rows={10} className="font-mono text-xs" placeholder={'services:\n  web:\n    image: nginx:1.27\n    ports: ["127.0.0.1:8080:80"]\n    volumes: ["./data/html:/usr/share/nginx/html"]'} required />
        </FormField>
      )}
      <NameField name={c.name} onName={c.setName} placeholder="my-app" hint={t('infra.new.appNameHint')} />
      <Address mode={needsHost ? 'host' : mode} onMode={setMode} host={c.host} onHost={c.setHost} dns={c.dns} onDns={c.setDns} name={c.name} domains={domains} harnessHost={null} allowPath={false} allowLocal required={needsHost} />
      <Options>
        <ProjectField project={c.project} onProject={c.setProject} projects={projects} />
      </Options>
      {(app?.mem || app?.login || !docker) && (
        <ul className="grid gap-1 text-xs text-muted-foreground">
          {app?.mem && <li>{t('infra.new.mem', { mem: app.mem })}</li>}
          {app?.login && <li>{t('infra.new.login', { login: app.login })}</li>}
          {!docker && <li>{t('infra.new.dockerFirst')}</li>}
        </ul>
      )}
      <Button type="submit" className="justify-self-start" disabled={!c.name || busy} data-testid="infra-new-submit">
        <Plus /> {t('infra.new.install')}
      </Button>
    </form>
  )
}

function DatabaseForm({ busy, engine, onSubmit, projects, postgres }: { busy: boolean; engine: 'postgres' | 'sqlite'; onSubmit: (s: CreateSpec) => void; projects: string[]; postgres: boolean }) {
  const t = useT()
  const c = useCommon()
  const [path, setPath] = React.useState('')
  return (
    <form
      className="grid gap-4"
      data-testid="infra-new-database-form"
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit(engine === 'postgres' ? { kind: 'database', engine, name: c.name, project: c.project || undefined } : { kind: 'database', engine, path: path.trim(), project: c.project || undefined })
      }}
    >
      {engine === 'postgres' ? (
        <>
          <p className="text-[13px] text-muted-foreground">{t(postgres ? 'infra.new.pgHint' : 'infra.new.pgInstall')}</p>
          <NameField name={c.name} onName={(v) => c.setName(v.replace(/-/g, '_'))} placeholder="shop" hint={t('infra.new.dbNameHint')} />
        </>
      ) : (
        <>
          <p className="text-[13px] text-muted-foreground">{t('infra.new.sqliteHint')}</p>
          <FormField label={t('infra.new.sqlitePath')}>
            <Input value={path} onChange={(e) => setPath(e.target.value)} placeholder="/srv/apps/blog/data/app.db" required className="font-mono text-xs" />
          </FormField>
        </>
      )}
      <Options>
        <ProjectField project={c.project} onProject={c.setProject} projects={projects} />
      </Options>
      <Button type="submit" className="justify-self-start" disabled={busy || (engine === 'postgres' ? !c.name : !path.trim())} data-testid="infra-new-submit">
        <Plus /> {t(engine === 'postgres' ? 'infra.new.createDb' : 'infra.new.addSqlite')}
      </Button>
    </form>
  )
}

function BucketForm({ busy, onSubmit, projects, garage, harnessHost }: { busy: boolean; onSubmit: (s: CreateSpec) => void; projects: string[]; garage: boolean; harnessHost: string | null }) {
  const t = useT()
  const c = useCommon()
  const [pub, setPub] = React.useState(false)
  return (
    <form
      className="grid gap-4"
      data-testid="infra-new-bucket-form"
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit({ kind: 'bucket', name: c.name, public: pub, project: c.project || undefined })
      }}
    >
      <p className="text-[13px] text-muted-foreground">{t(garage ? 'infra.new.bucketHint' : 'infra.new.bucketInstall')}</p>
      <NameField name={c.name} onName={c.setName} placeholder="uploads" hint={t('infra.new.bucketNameHint')} />
      <label className="flex items-center gap-2 text-[13px]">
        <Checkbox checked={pub} onCheckedChange={(x) => setPub(!!x)} /> {t('infra.new.public', { url: `https://${harnessHost || '…'}/${c.name || '<name>'}/` })}
      </label>
      <Options>
        <ProjectField project={c.project} onProject={c.setProject} projects={projects} />
      </Options>
      <Button type="submit" className="justify-self-start" disabled={!c.name || busy} data-testid="infra-new-submit">
        <Plus /> {t('infra.new.createBucket')}
      </Button>
    </form>
  )
}

/** The title of the New page (its header): the thing itself once it is picked. */
export function useNewTitle(kind: NewKind | null, from: string | null): string {
  const t = useT()
  const { data: h } = useInfraHosting(kind === 'app')
  if (kind === 'site' && from) return tDyn(t, `infra.new.src_${from}`, t('infra.new.site'))
  if (kind === 'app' && from) return from === COMPOSE ? t('infra.new.compose') : h?.catalog.find((a) => a.id === from)?.name || from
  if (kind === 'database' || kind === 'bucket') return t('infra.new.data')
  if (kind === 'domain' || kind === 'server') return t(`infra.new.${kind}`)
  return t('infra.new.what')
}

/** The New page of Infra: the gallery, or the form of what was picked, then the job it started. */
export function NewResource({ kind, from, onPick, onOpen, onDomain, onServer, projects, domains }: {
  kind: NewKind | null; from: string | null; onPick: (k: NewKind, from?: string) => void; onOpen: (id: string) => void
  onDomain: (name: string) => void; onServer: () => void; projects: string[]; domains: string[]
}) {
  const t = useT()
  const { data: h, isLoading, error } = useInfraHosting()
  const create = useInfraCreate()
  const [job, setJob] = React.useState<string | null>(null)
  const gate = React.useRef(false)
  React.useEffect(() => {
    setJob(null)
    gate.current = false
    create.reset()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, from])
  // one creation at a time: a second click or Enter before the render would hide the job the first one started
  const submit = (s: CreateSpec) => startOnce(gate, (release) => create.mutate(s, { onSuccess: (r) => setJob(r.job), onError: release }))
  const done = (j: InfraJob) => {
    const id = j.result?.id as string | undefined
    return id ? (
      <Button size="sm" className="justify-self-start" onClick={() => onOpen(id)} data-testid="infra-job-open">
        {t('infra.new.open')}
      </Button>
    ) : null
  }
  const source = SITE_SOURCES.find((x) => x.id === from)?.id
  const app = h?.catalog.find((a) => a.id === from)
  if (!kind || (kind === 'site' && !source) || (kind === 'app' && (!from || (!!h && !app && from !== COMPOSE)))) return <Gallery onPick={onPick} />
  const data = kind === 'database' || kind === 'bucket'
  const choice = kind === 'bucket' ? 'bucket' : from === 'sqlite' ? 'sqlite' : 'postgres'
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4" data-testid={`infra-new-${kind}-page`}>
      <Card className="grid gap-4 p-4 md:p-5">
        {data && !job && (
          <Segmented
            value={choice}
            onChange={(x) => (x === 'bucket' ? onPick('bucket') : onPick('database', x === 'sqlite' ? 'sqlite' : undefined))}
            options={[
              { value: 'postgres', label: 'PostgreSQL', icon: <Database /> },
              { value: 'sqlite', label: t('infra.new.sqlite'), icon: <FileText /> },
              { value: 'bucket', label: t('infra.new.storage'), icon: <Boxes /> },
            ]}
            size="sm"
            aria-label={t('infra.new.data')}
          />
        )}
        {kind === 'domain' ? (
          <DomainForm onDone={onDomain} />
        ) : kind === 'server' ? (
          <ServerForm onDone={onServer} />
        ) : isLoading || !h ? (
          error ? <p className="text-sm text-destructive">{errorMessage(error)}</p> : <Skeleton className="h-40" />
        ) : job ? null : kind === 'site' ? (
          <SiteForm busy={create.isPending} key={source} source={source!} onSubmit={submit} projects={projects} domains={domains} harnessHost={h.harness_host} pathSites={h.path_sites} sitesRoot={h.sites_root} />
        ) : kind === 'app' ? (
          <AppForm busy={create.isPending} key={from} from={from!} app={app} onSubmit={submit} projects={projects} domains={domains} docker={h.installed.docker} />
        ) : kind === 'database' ? (
          <DatabaseForm busy={create.isPending} key={choice} engine={choice === 'sqlite' ? 'sqlite' : 'postgres'} onSubmit={submit} projects={projects} postgres={h.installed.postgres} />
        ) : (
          <BucketForm busy={create.isPending} onSubmit={submit} projects={projects} garage={h.installed.garage} harnessHost={h.harness_host} />
        )}
        {create.error && <p className="text-[13px] whitespace-pre-wrap text-destructive" data-testid="infra-new-error">{errorMessage(create.error)}</p>}
        {job && <JobView id={job} done={done} onClose={() => { gate.current = false; setJob(null) }} />}
      </Card>
      {data && !job && <Ask kind={kind} />}
    </div>
  )
}
