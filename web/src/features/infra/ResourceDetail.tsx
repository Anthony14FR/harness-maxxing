// The page of one resource of Infra (?id=<resource id>), in place of the lists: the page header carries its name, the way
// back and the link that opens it. Same order for every type: its state and its buttons, then one line per subject.
import * as React from 'react'
import { Link } from 'react-router'
import { ArrowUpRight, CloudUpload, FolderGit2, Link2, ListChecks, MessageSquarePlus, Settings2, Tags, Trash2 } from 'lucide-react'
import { useInfraAnnotate } from '@/lib/queries'
import type { InfraResource, InfraView } from '@/lib/types'
import { fmtBytes, fmtDate, fmtRelative } from '@/lib/format'
import { cn } from '@/lib/utils'
import { tDyn, useLang, useT, type TFn } from '@/i18n'
import { Button, Card, Input, Select, Sensitive, StatusDot, Switch, useMask, usePresentation } from '@/components/ui'
import { Fold, KIND_ICON, STATUS_TONE, TAB_KINDS, daysLeftShown, locationLabel, providerName, statusText, type Tab } from './shared'
import { PlaceName, frontsOf } from './ResourceList'
import { Meters } from './Servers'
import { isOn, placeKey, placesOf, serverKey } from './placeLogic'
import { placeInfo } from './places'
import { ConnectVps, RemoveDomain, ServerSettings } from './ServerConnect'
import { AppActions, AppFolds } from './AppPanel'
import { AskClaude } from './AskClaude'
import { Backups, DangerZone, LastActions, RemoteBackups, SiteActions, SiteFolds, hasSiteActions } from './HostingPanels'
import { useWorkspaceTime } from '@/lib/useWorkspaceTime'

function KV({ k, children }: { k: React.ReactNode; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{k}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}

function Details({ r, t, lang, tz }: { r: InfraResource; t: TFn; lang: string; tz: string }) {
  const d = r.details
  const rows: [React.ReactNode, React.ReactNode][] = []
  const add = (k: React.ReactNode, v: React.ReactNode) => v !== undefined && v !== null && v !== '' && rows.push([k, v])
  if (r.kind === 'site') {
    add(t('infra.d.type'), tDyn(t, `infra.siteKind.${d.kind}`, d.kind))
    add(t('infra.d.target'), (d.upstreams || []).join(', ') || d.root || d.redirect)
    for (const s of d.services || [])
      add(
        t('infra.d.service'),
        <span className="font-mono text-xs">
          :{s.port} {s.unit || (s.container ? `docker ${s.container}` : s.process)}
          {s.cwd && <span className="block text-muted-foreground">{s.cwd}</span>}
        </span>,
      )
    if (d.cert?.expires && daysLeftShown(d.cert.days_left) != null) add(t('infra.d.cert'), t('infra.certLeft', { count: d.cert.days_left, issuer: d.cert.issuer || '' }))
    if (d.dns?.length) add('DNS', d.dns.map((x: { type: string; content: string }) => `${x.type} ${x.content}`).join(', '))
  }
  if (r.kind === 'database' || r.kind === 'bucket') {
    add(t('infra.d.engine'), d.engine)
    add(t('infra.d.size'), d.size != null ? fmtBytes(d.size) : d.bytes != null ? fmtBytes(d.bytes) : null)
    add(t('infra.d.owner'), d.owner)
    add(t('infra.d.container'), d.container)
    add(t('infra.d.port'), d.port)
    add(t('infra.d.path'), d.path && <span className="font-mono text-xs">{d.path}</span>)
    add(t('infra.d.endpoint'), d.s3_endpoint)
    if (d.backup) add(t('infra.d.backup'), d.backup.ok ? fmtRelative(d.backup.at, lang) : <span className="text-destructive">{d.backup.error}</span>)
  }
  if (r.kind === 'domain') {
    add(t('infra.d.registrar'), providerName(d.registrar, t))
    add(t('infra.d.expires'), d.expires ? `${fmtDate(d.expires, lang, tz, { timeStyle: undefined })}${d.auto_renew ? ` · ${t('infra.autoRenew')}` : ''}` : null)
    add('DNS', providerName(d.dns, t))
    add(t('infra.d.ns'), (d.name_servers || []).join(', '))
    add(t('infra.d.hostedBy'), providerName(d.hosted_by, t))
    if (d.unused_zone) add(t('infra.d.unusedZone'), <span className="text-muted-foreground">{t('infra.unusedZone', { name: providerName(d.unused_zone, t) })}</span>)
    if (d.www_hosted_by && d.www_hosted_by !== d.hosted_by) add(<>www.<Sensitive>{r.name}</Sensitive></>, providerName(d.www_hosted_by, t))
    if (d.dns_error) add('DNS', <span className="text-warning">{tDyn(t, `infra.why.${d.dns_error}`, d.dns_error)}</span>)
    if (d.records?.length)
      add(
        t('infra.d.records'),
        <span className="grid grid-cols-[minmax(0,1fr)] gap-0.5 font-mono text-[11px] [overflow-wrap:anywhere]">
          {d.records.slice(0, 40).map((x: { type: string; name: string; content: string }, i: number) => (
            <span key={i}>
              {x.type} {x.name} → {x.content}
            </span>
          ))}
        </span>,
      )
  }
  if (r.kind === 'server') {
    add(t('infra.d.host'), d.host || d.hostname)
    add('IP', (d.ips || []).join(', '))
    add(t('infra.d.os'), d.os)
    add('CPU', d.cpus)
    add(t('infra.d.memory'), d.mem_total ? `${fmtBytes(d.mem_available)} / ${fmtBytes(d.mem_total)}` : null)
    add(t('infra.d.disk'), d.disk_total ? `${fmtBytes(d.disk_free)} / ${fmtBytes(d.disk_total)}` : null)
    add(t('infra.d.load'), d.load?.join(' '))
    add(t('infra.d.web'), (d.web_servers || []).join(', '))
    if (d.hostinger) add('Hostinger', `${d.hostinger.plan || ''} · ${d.hostinger.state || ''}`)
    if (d.not_connected) add('SSH', <span className="text-warning">{t('infra.notConnected')}</span>)
  }
  if (r.kind === 'app') {
    add(t('infra.d.folder'), d.compose_dir && <span className="font-mono text-xs">{d.compose_dir}</span>)
    for (const c of d.containers || [])
      add(
        c.service || t('infra.d.container'),
        <span className="grid text-xs">
          <span className="font-mono">{c.image}</span>
          <span className="text-muted-foreground">
            {[c.status, c.mem && `RAM ${c.mem}`, c.cpu_pct && `CPU ${c.cpu_pct}`].filter(Boolean).join(' · ')}
          </span>
        </span>,
      )
  }
  if (r.kind === 'worker') add(t('infra.d.routes'), (d.routes || []).join(', '))
  if (r.kind === 'pages') {
    add(t('infra.d.deployed'), d.deployed ? fmtRelative(d.deployed, lang) : null)
    add(t('infra.d.framework'), d.framework)
    add(t('infra.d.team'), d.team)
  }
  if (d.platform && r.kind === 'database') add(t('infra.d.region'), d.region)
  if (!rows.length) return null
  return (
    <dl className="grid grid-cols-[110px_minmax(0,1fr)] gap-x-3 sm:grid-cols-[150px_minmax(0,1fr)] gap-y-1.5 text-[13px]">
      {rows.map(([k, v], i) => (
        <KV key={i} k={k}>
          <Sensitive length={12}>{v}</Sensitive>
        </KV>
      ))}
    </dl>
  )
}

/** Links that leave the page: its repositories (Git page), the dashboard of its provider. */
function OutLinks({ r }: { r: InfraResource }) {
  const t = useT()
  const mask = useMask()
  const d = r.details
  const repos = [d.repo, ...(d.services || []).map((s: { repo?: unknown }) => s.repo)].filter((x: { git?: string } | undefined) => x?.git) as { git: string; github: string | null; path?: string }[]
  const dashboard = d.dashboard || d.hostinger_dashboard
  if (!repos.length && !dashboard) return null
  return (
    <>
      {repos.map((rp, i) => (
        <Button key={i} variant="ghost" size="sm" asChild>
          <Link to={`/git?repo=${encodeURIComponent(rp.git)}`}>
            <FolderGit2 /> {mask(rp.github || rp.path?.split('/').pop() || '')}
          </Link>
        </Button>
      ))}
      {dashboard && (
        <Button variant="ghost" size="sm" asChild>
          <a href={dashboard} target="_blank" rel="noopener noreferrer">
            {d.platform ? providerName(d.platform, t) : d.hostinger_dashboard && !d.dashboard ? 'Hostinger' : 'Cloudflare'} <ArrowUpRight />
          </a>
        </Button>
      )}
    </>
  )
}

/** The page of one resource: at the top what it is, whether it works and its buttons; under it, one line per subject
 *  (logs, backups, details...) that opens on a click. */
export function ResourceDetail({ r, v, all, byId, onOpen, onBack, onPlace, projects }: { r: InfraResource; v: InfraView; all: InfraResource[]; byId: Map<string, InfraResource>; onOpen: (id: string) => void; onBack: () => void; onPlace: (tab: Tab, at: string) => void; projects: string[] }) {
  const t = useT()
  const hide = usePresentation()
  const mask = useMask()
  const lang = useLang()
  const { timezone: tz } = useWorkspaceTime()
  const annotate = useInfraAnnotate()
  const [note, setNote] = React.useState(r.note)
  React.useEffect(() => setNote(r.note), [r.id, r.note])
  const root = React.useRef<HTMLDivElement>(null)
  // another resource opened from "Linked to": back to the top of the page
  React.useEffect(() => {
    let el = root.current?.parentElement
    while (el && !(el.scrollHeight > el.clientHeight && /auto|scroll/.test(getComputedStyle(el).overflowY))) el = el.parentElement
    el?.scrollTo({ top: 0 })
  }, [r.id])
  const d = r.details
  const fronts = frontsOf(r, byId)
  const urls = [...r.urls, ...fronts.flatMap((x) => x.urls)]
  const checks = [d.checks, ...fronts.map((x) => x.details.checks)].flat().filter(Boolean) as { url: string; code?: number; ms?: number; status: string }[]
  const server = r.kind === 'server'
  const loc = server ? (d.this ? 'local' : d.server) : null
  // a server is linked to all it runs: its counts say it, and open the lists; the others say where they run at the top
  const links = server ? [] : (r.links.map((id) => byId.get(id)).filter((x) => x && x.kind !== 'server') as InfraResource[])
  const here = loc ? all.filter((x) => isOn(x, loc) && !x.hidden && !x.details.system) : []
  const actions =
    r.kind === 'app' ? <AppActions r={r} />
    : hasSiteActions(r) ? <SiteActions r={r} />
    : server && d.not_connected ? <ConnectVps r={r} />
    : null
  // a plain function (no hooks): null when the type has no facts to show
  const facts = Details({ r, t, lang, tz })
  const down = r.status === 'down' || r.status === 'warn'
  return (
    <div ref={root} className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4" data-testid="infra-detail">
      {r.missing && <p className="rounded-lg border border-destructive/40 bg-destructive/10 p-2.5 text-[13px]">{t('infra.missingHint')}</p>}
      <Card className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4 p-4" data-testid="infra-detail-head">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
          <StatusDot tone={STATUS_TONE[r.status]} />
          <span className={cn('font-medium', down && (r.status === 'down' ? 'text-destructive' : 'text-warning'))}>{r.status === 'ok' ? t('infra.works') : statusText(r, t)}</span>
          <span className="text-muted-foreground">
            · {tDyn(t, `infra.kind.${r.kind}`, r.kind)}
            {!server && (
              <>
                {' '}· <PlaceName p={placeInfo(placeKey(r), v, t)} />
              </>
            )}
          </span>
          <span className="ml-auto flex flex-wrap items-center">
            <OutLinks r={r} />
          </span>
        </div>
        {urls.length > 0 && !hide && (
          <ul className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-1">
            {urls.map((u) => {
              const c = checks.find((x) => x.url === u)
              return (
                <li key={u}>
                  <a href={u} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1.5 text-sm text-primary hover:underline pointer-coarse:min-h-10">
                    <span className="truncate">{u}</span> <ArrowUpRight className="size-3.5 shrink-0" />
                    {c?.code && c.status !== 'ok' && <span className="shrink-0 text-xs text-muted-foreground">HTTP {c.code}</span>}
                  </a>
                </li>
              )
            })}
          </ul>
        )}
        {server && <Meters d={d} />}
        {here.length > 0 && loc && (
          <div className="flex flex-wrap gap-2">
            {(['sites', 'data', 'domains'] as const).map((x) => {
              const n = x === 'domains' ? all.filter((o) => o.kind === 'domain' && placesOf(o, byId).includes(serverKey(loc))).length : here.filter((o) => TAB_KINDS[x].includes(o.kind)).length
              return n ? (
                <Button key={x} variant="outline" size="sm" onClick={() => onPlace(x, serverKey(loc))}>
                  {t(`infra.tab.${x}`)} <span className="text-muted-foreground tabular-nums">{n}</span>
                </Button>
              ) : null
            })}
          </div>
        )}
        {actions}
      </Card>
      <Card className="min-w-0 divide-y overflow-hidden">
        {r.kind === 'app' && <AppFolds r={r} />}
        {r.kind === 'site' && <SiteFolds r={r} />}
        <Backups r={r} onServer={() => onOpen('server:local')} />
        {server && d.this && (
          <Fold icon={CloudUpload} title={t('infra.bk.remoteTitle')}>
            <RemoteBackups />
          </Fold>
        )}
        {server && d.this && <LastActions onOpen={(id) => byId.has(id) && onOpen(id)} />}
        {server && d.server && r.location !== 'local' && (
          <Fold icon={Settings2} title={t('infra.app.settings')}>
            <ServerSettings r={r} />
          </Fold>
        )}
        {facts && (
          <Fold icon={ListChecks} title={t('infra.sec.details')} defaultOpen={!actions && r.kind !== 'database' && !server}>
            {facts}
          </Fold>
        )}
        {links.length > 0 && (
          <Fold icon={Link2} title={t('infra.linked')} hint={hide ? links.length : links.map((l) => l.name).join(', ')}>
            <ul className="-mx-1.5 -my-1 grid min-w-0 grid-cols-[minmax(0,1fr)] gap-0.5">
              {links.map((l) => {
                const LIcon = KIND_ICON[l.kind]
                return (
                  <li key={l.id}>
                    <button type="button" onClick={() => onOpen(l.id)} className="flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1.5 text-left text-[13px] hover:bg-muted pointer-coarse:min-h-10">
                      <StatusDot tone={STATUS_TONE[l.status]} />
                      <LIcon className="size-3.5 shrink-0 text-muted-foreground" />
                      <span className="truncate">
                        <Sensitive length={12}>{l.name}</Sensitive>
                      </span>
                      <span className="ml-auto shrink-0 text-xs text-muted-foreground">{tDyn(t, `infra.kind.${l.kind}`, l.kind)}</span>
                    </button>
                  </li>
                )
              })}
            </ul>
          </Fold>
        )}
        <Fold icon={Tags} title={t('infra.sec.organize')} hint={r.project ? mask(r.project) : r.hidden ? t('infra.hidden') : ''}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-muted-foreground">{t('infra.project')}</span>
            <Select
              value={r.project || '_none'}
              onValueChange={(x) => annotate.mutate({ id: r.id, project: x === '_none' ? '' : x })}
              options={[{ value: '_none', label: t('infra.noProject') }, ...projects.map((p) => ({ value: p, label: mask(p) }))]}
              className="h-8 w-auto min-w-36 text-xs pointer-coarse:h-10"
              aria-label={t('infra.project')}
            />
            <label className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
              {t('infra.hide')}
              <Switch checked={r.hidden} onCheckedChange={(x) => annotate.mutate({ id: r.id, hidden: x })} />
            </label>
          </div>
          <Input
            value={hide ? mask(note) : note}
            readOnly={hide}
            onChange={(e) => setNote(e.target.value)}
            onBlur={() => note !== r.note && annotate.mutate({ id: r.id, note })}
            placeholder={t('infra.notePlaceholder')}
            className="h-8 text-xs"
          />
        </Fold>
        <Fold icon={MessageSquarePlus} title={t('infra.ask')}>
          <AskClaude
            key={r.id}
            project={r.project}
            title={r.name}
            context={[
              `Infra resource \`${r.id}\` (${r.kind} "${r.name}", ${locationLabel(r, t)}${r.urls[0] ? `, ${r.urls[0]}` : ''}).`,
              `Status: ${r.status}${r.status_detail ? ` (${r.status_detail})` : ''}. Details: \`maxxing infra list --json\` (skill maxxing-infra).`,
            ].join('\n')}
          />
        </Fold>
        {r.kind === 'domain' && d.added && (
          <Fold icon={Trash2} title={t('infra.dom.remove')}>
            <RemoveDomain name={r.name} />
          </Fold>
        )}
        <DangerZone key={r.id} r={r} onGone={onBack} />
      </Card>
    </div>
  )
}
