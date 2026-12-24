// Feature page "Infra" (/infra, Settings -> Features -> infra_page): every site, app, database, bucket, domain and
// server - this server, the other servers read over SSH, Cloudflare, Hostinger - with its status and where it lives. On
// THIS server it is also a hosting panel. One level at a time: five tabs, each one list (Sites & apps is the way in);
// the second-level sidebar picks the PLACE (PlaceNav: everywhere, a server, an account), only when there are several, and
// the tabs keep it, less those with nothing there; a click opens the page of a resource, New (?new=) the gallery then a form, and both take the place of
// the tabs, with a way back in the header. Everything is in the URL (?tab=sites&at=<place>, ?id=<resource id>,
// ?new=<kind>&from=<source>, all with &at=), so a notification or a chat block can point to one.
import * as React from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { AlertTriangle, ArrowLeft, ArrowUpRight, BookOpen, Database, Globe, House, Link2, Loader2, Mail, MoreHorizontal, Network, Plus, RefreshCw, ServerCog, Settings2 } from 'lucide-react'
import { useInfra, useInfraRefresh, useSettings, useWorkspace } from '@/lib/queries'
import { useInfraMail } from '@/lib/queries/infraMail'
import type { InfraKind, InfraResource } from '@/lib/types'
import { errorMessage } from '@/lib/api'
import { fmtRelative } from '@/lib/format'
import { cn } from '@/lib/utils'
import { tDyn, useLang, useT } from '@/i18n'
import {
  Button, DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, EmptyState, Sensitive, Skeleton, toast, useMask, usePresentation,
} from '@/components/ui'
import { Page } from '@/components/shell/Page'
import { KIND_ICON, TAB_KINDS, rememberServers, tabOf, type Tab } from './shared'
import { ResourceList, linesOf, problemsOf, type ListFilter } from './ResourceList'
import { PlaceNav, type PlaceState } from './PlaceNav'
import { mailAt, placesOf, serverKey } from './placeLogic'
import { accountTrouble, sidePlaces } from './places'
import { ConnectVps } from './ServerConnect'
import { Connections, ServerCard } from './Servers'
import { MailInfra } from './MailInfra'
import { ResourceDetail } from './ResourceDetail'
import { Gallery, NEW_KINDS, NewResource, useNewTitle, type NewKind } from './NewResource'

// The mail server page, opened from the E-mail tab: its texts (group `mail`) come with it, not on their first key.

const TABS: { id: Tab; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'sites', icon: Globe },
  { id: 'data', icon: Database },
  { id: 'domains', icon: Link2 },
  { id: 'mail', icon: Mail },
  { id: 'servers', icon: ServerCog },
]
// the tabs of older links (?tab=)
const OLD_TABS: Record<string, Tab> = { docker: 'sites', apps: 'sites', databases: 'data', buckets: 'data' }
// what New creates from a tab: its form directly, or the choice
const NEW_OF: Partial<Record<Tab, NewKind>> = { data: 'database', domains: 'domain', servers: 'server' }

function InfraTabs({ tab, tabs, onTab, bad }: { tab: Tab; tabs: Tab[]; onTab: (t: Tab) => void; bad: (t: Tab) => { n: number; down: boolean } }) {
  const t = useT()
  const cur = React.useRef<HTMLButtonElement>(null)
  React.useEffect(() => {
    cur.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' })   // (recent browsers return a promise: not an effect's cleanup)
  }, [tab])
  return (
    <nav aria-label={t('infra.title')} className="-mx-4 flex gap-1 overflow-x-auto border-b pr-12 pl-4 [scrollbar-width:none] max-md:[mask-image:linear-gradient(to_right,black_calc(100%-3rem),transparent)] md:mx-0 md:px-0" data-testid="infra-nav">
      {TABS.filter((x) => tabs.includes(x.id)).map(({ id, icon: Icon }) => {
        const b = bad(id)
        return (
          <button
            key={id}
            ref={tab === id ? cur : undefined}
            type="button"
            onClick={() => onTab(id)}
            aria-current={tab === id ? 'page' : undefined}
            className={cn(
              '-mb-px flex h-10 shrink-0 scroll-mx-14 items-center gap-2 border-b-2 border-transparent px-3 text-sm whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground pointer-coarse:h-11 max-md:px-2.5',
              tab === id && 'border-primary font-medium text-foreground',
            )}
            data-testid={`infra-tab-${id}`}
          >
            <Icon className="size-4 max-sm:hidden" /> {t(`infra.tab.${id}`)}
            {b.n > 0 && (
              <span className={cn('rounded-full px-1.5 text-[11px] leading-4 font-semibold tabular-nums', b.down ? 'bg-destructive/15 text-destructive' : 'bg-warning/15 text-warning')} title={t('infra.problems')}>
                {b.n}
              </span>
            )}
          </button>
        )
      })}
    </nav>
  )
}

export default function InfraPage() {
  const t = useT()
  const lang = useLang()
  const navigate = useNavigate()
  const masked = usePresentation()
  const mask = useMask()
  const { data: settings } = useSettings()
  const on = !!settings?.infra_page
  const { data: v, isLoading, error } = useInfra(on)
  const refresh = useInfraRefresh()
  const { data: ws } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const openId = params.get('id')
  const all = v?.resources || []
  const byId = React.useMemo(() => new Map(all.map((r) => [r.id, r])), [all])
  const open = openId ? byId.get(openId) : undefined
  const param = params.get('tab') || ''
  const asked: Tab = TABS.some((x) => x.id === param) ? (param as Tab) : OLD_TABS[param] || 'sites'
  const newParam = params.get('new')
  const adding = newParam !== null
  const newKind = adding && (NEW_KINDS as string[]).includes(newParam) ? (newParam as NewKind) : null
  const from = params.get('from')
  const newTitle = useNewTitle(newKind, from)
  const [filter, setFilter] = React.useState<ListFilter>({ q: '', project: '_all' })
  const [showHidden, setShowHidden] = React.useState(false)
  const visible = all.filter((r) => showHidden || (!r.hidden && !r.details.system))
  const shown = new Map(visible.map((r) => [r.id, r]))
  const places = v?.generated_at ? sidePlaces(v, visible, t) : []
  const atParam = params.get('at') || ''   // a server is "server:<name>"; an older link has its bare name
  const place = places.length > 1 ? (places.find((p) => p.key === atParam) ?? places.find((p) => p.key === serverKey(atParam))) : undefined
  const at = place?.key ?? null
  const inPlace = (r: InfraResource, x: string | null) => !x || placesOf(r, byId).includes(x)
  const of = (x: Tab) => (x === 'mail' ? [] : visible.filter((r) => TAB_KINDS[x].includes(r.kind) && inPlace(r, at)))
  // an account that can carry e-mail: whether it does says if its E-mail tab shows
  const mailHost = at === 'cloudflare' || at === 'hostinger'
  const mail = useInfraMail(on && !adding && (mailHost || (asked === 'mail' && (!at || at === 'local'))))
  // everything can be put on this server: all its tabs; elsewhere, only those with something
  const tabs = TABS.map((x) => x.id).filter((x) => !at || at === 'local' || (x === 'mail' ? mailHost && (mail.data ? mail.data.routes.some((r) => r.via === at) || mail.data.domains.some((d) => mailAt(d.domain, d.sources, [], at)) : asked === 'mail') : of(x).length > 0))
  const tab: Tab = open ? tabOf(open.kind) : tabs.includes(asked) ? asked : tabs[0] || 'sites'
  /** One step of the page at a time: what is not given is left (the place too: give `at` to keep it). */
  const go = (to: Record<string, string | null | undefined>) => setParams(Object.entries(to).filter((x): x is [string, string] => x[1] != null))
  const openRes = (id: string) => {
    const r = byId.get(id)   // one of another place (a link of a page, what New just made here): the sidebar follows
    go({ id, at: at && (r ? inPlace(r, at) : at === 'local') ? at : null })
  }
  const toTab = (x: Tab, to: string | null = at) => {
    setFilter({ q: '', project: '_all' })
    go({ tab: x, at: to })
  }
  const pickNew = (k: NewKind | '', f?: string) => go({ tab, at, new: k, from: f })
  // back in the page itself: from a form to the gallery, from anything else to the list
  const back = () => (adding && from && (newKind === 'site' || newKind === 'app') ? pickNew('') : go({ tab, at }))

  const autoStarted = React.useRef(false)
  React.useEffect(() => {
    if (on && v && !v.generated_at && !v.refreshing && !autoStarted.current) {
      autoStarted.current = true
      refresh.mutate()
    }
  }, [on, v, refresh])
  rememberServers(v?.servers)

  if (settings && !on)
    return (
      <Page title={t('infra.title')} description={t('infra.desc')}>
        <EmptyState
          icon={Network}
          title={t('infra.off')}
          description={t('infra.offDesc')}
          action={
            <Button asChild>
              <Link to="/settings/features">
                <Settings2 /> {t('infra.turnOn')}
              </Link>
            </Button>
          }
        />
      </Page>
    )

  const projects = [...new Set([...(ws?.projects || []).map((p) => p.name), ...all.map((r) => r.project).filter(Boolean)])].sort() as string[]
  const items = of(tab)
  const step = adding || !!openId   // a page of its own: a way back instead of the tabs
  const title = adding ? newTitle : open ? (open.kind === 'server' && open.details.this ? t('infra.thisServer') : open.name) : place ? place.label : t('infra.title')
  const refreshing = tab === 'mail' ? mail.refreshing : refresh.isPending || !!v?.refreshing
  const doRefresh = () => (tab === 'mail' ? void mail.refresh().catch((e) => toast.error(errorMessage(e))) : refresh.mutate())
  const readAt = tab === 'mail' ? mail.data?.generated_at : v?.generated_at
  const newOf = NEW_OF[tab]
  const groups: { title: string; kinds: InfraKind[] }[] =
    tab === 'data'
      ? [{ title: t('infra.tab.databases'), kinds: ['database'] }, { title: t('infra.tab.buckets'), kinds: ['bucket'] }]
      : [{ title: t('infra.okTitle'), kinds: tab === 'domains' ? TAB_KINDS.domains : TAB_KINDS.sites }]
  const openUrl = open?.urls[0]
  // the domains an address can be suggested on: those that already have sites here first
  const here = (id: string) => byId.get(id)?.kind === 'site' && byId.get(id)?.location === 'local'
  const domains = all.filter((r) => r.kind === 'domain' && !r.hidden).map((r) => ({ name: r.name, n: r.links.filter(here).length })).sort((a, b) => b.n - a.n || a.name.localeCompare(b.name)).map((x) => x.name)

  const stateOf = (x: string | null): PlaceState => {
    const list = visible.filter((r) => inPlace(r, x))
    const p = problemsOf(list, shown)
    const key = !!x && accountTrouble(v!, x)
    return { n: linesOf(list.filter((r) => r.kind !== 'server'), shown), bad: p.n + (key ? 1 : 0), down: p.down }
  }
  const href = (x: string | null) => `/infra?${new URLSearchParams({ tab, ...(x ? { at: x } : {}) })}`

  return (
    <Page
      title={(open && !(open.kind === 'server' && open.details.this)) || (!step && place?.sensitive) ? <Sensitive length={14}>{title}</Sensitive> : title}
      sensitiveTitle={masked ? t('infra.title') : title}
      description={step ? undefined : readAt ? t('infra.updated', { when: fmtRelative(readAt, lang) }) : t('infra.desc')}
      width={step ? (adding && !(newKind && (from || newKind !== 'site')) ? 'default' : 'narrow') : 'default'}
      leading={
        step ? (
          <Button variant="ghost" size="icon-sm" onClick={back} aria-label={t('infra.backTo', { name: t(`infra.tab.${tab}`) })} title={t('infra.backTo', { name: t(`infra.tab.${tab}`) })} className="-ml-1 pointer-coarse:size-10" data-testid="infra-back">
            <ArrowLeft />
          </Button>
        ) : undefined
      }
      actions={
        step ? (
          openUrl && !masked ? (
            <Button size="sm" asChild data-testid="infra-open-url">
              <a href={openUrl} target="_blank" rel="noopener noreferrer">
                <span className="max-[429px]:sr-only">{t('infra.openSite')}</span> <ArrowUpRight />
              </a>
            </Button>
          ) : undefined
        ) : (
          <>
            <Button variant="ghost" size="icon-sm" loading={refreshing} onClick={doRefresh} aria-label={refreshing ? t('infra.refreshing') : t('infra.refresh')} title={refreshing ? t('infra.refreshing') : t('infra.refresh')} data-testid="infra-refresh">
              <RefreshCw />
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon-sm" aria-label={t('common.more')} data-testid="infra-more">
                  <MoreHorizontal />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuCheckboxItem checked={showHidden} onCheckedChange={(x) => setShowHidden(!!x)}>
                  {t('infra.showHidden')}
                </DropdownMenuCheckboxItem>
                <DropdownMenuItem onSelect={() => navigate('/docs/infra')}>
                  <BookOpen /> {t('infra.how.title')}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            {tab !== 'mail' && (
              <Button size="sm" onClick={() => pickNew(newOf || '')} data-testid="infra-new" data-tour="infra-new">
                <Plus /> <span className="max-[429px]:sr-only">{tab === 'domains' || tab === 'servers' ? t(`infra.new.${newOf as 'domain' | 'server'}`) : t('infra.new.title')}</span>
              </Button>
            )}
          </>
        )
      }
    >
      {v && places.length > 1 && (
        <PlaceNav v={v} places={places} at={at} stateOf={stateOf} href={href} onServer={() => go({ tab: 'servers', new: 'server' })} />
      )}
      {isLoading ? (
        <div className="grid gap-2">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-14 rounded-xl" />
          ))}
        </div>
      ) : error ? (
        <p className="text-sm text-destructive">{errorMessage(error)}</p>
      ) : v && !v.generated_at ? (
        <EmptyState icon={Network} title={t('infra.firstRun')} description={t('infra.firstRunDesc')} />
      ) : v ? (
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-5">
          {!step && (
            <InfraTabs
              tab={tab}
              tabs={tabs}
              onTab={(x) => toTab(x)}
              bad={(x) => problemsOf(of(x), shown)}
            />
          )}
          {v.error && !adding && (
            <p className="flex items-center gap-2 text-[13px] text-destructive">
              <AlertTriangle className="size-4" /> <Sensitive length={20}>{v.error}</Sensitive>
            </p>
          )}
          {!step && at && accountTrouble(v, at) && <Connections v={v} only={at} />}
          {adding && place && at !== 'local' && newKind !== 'domain' && newKind !== 'server' && (
            <p className="flex items-center gap-2 text-[13px] text-muted-foreground" data-testid="infra-new-here">
              <House className="size-4 shrink-0" /> {t('infra.new.hereOnly', { place: place.sensitive ? mask(place.label) : place.label })}
            </p>
          )}
          {adding ? (
            <NewResource kind={newKind} from={from} onPick={(k, f) => pickNew(k, f)} onOpen={openRes} onDomain={(name) => openRes(`domain:${name}`)} onServer={() => toTab('servers', null)} projects={projects} domains={domains} />
          ) : openId && !open ? (
            <EmptyState
              icon={v.refreshing ? Loader2 : Network}
              title={t(v.refreshing ? 'infra.appearing' : 'infra.notFound')}
              description={t(v.refreshing ? 'infra.appearingDesc' : 'infra.notFoundDesc')}
              action={!v.refreshing && <Button variant="outline" onClick={() => refresh.mutate()}>{t('infra.refresh')}</Button>}
              compact
            />
          ) : open ? (
            <ResourceDetail key={open.id} r={open} v={v} all={all} byId={byId} onOpen={openRes} onBack={() => go({ tab, at })} onPlace={toTab} projects={projects} />
          ) : tab === 'mail' ? (
            <MailInfra at={at} mail={mail} />
          ) : tab === 'servers' ? (
            <>
              <ul className={cn('grid grid-cols-[minmax(0,1fr)] gap-3', items.length > 1 && 'lg:grid-cols-2')}>
                {items
                  .slice()
                  .sort((a, b) => Number(!!b.details.this) - Number(!!a.details.this) || Number(!!a.details.not_connected) - Number(!!b.details.not_connected) || a.name.localeCompare(b.name))
                  .map((r) => (
                    <ServerCard key={r.id} r={r} all={all} onOpen={() => openRes(r.id)} onConnect={r.details.not_connected ? <ConnectVps r={r} compact /> : undefined} />
                  ))}
              </ul>
              {!at && <Connections v={v} />}
            </>
          ) : !tabs.length ? (
            <EmptyState icon={place?.icon || Network} title={t('infra.empty')} description={t('infra.place.emptyDesc')} compact />
          ) : !items.length && tab === 'sites' ? (
            <Gallery onPick={(k, f) => pickNew(k, f)} />
          ) : !items.length ? (
            <EmptyState
              icon={KIND_ICON[TAB_KINDS[tab][0]]}
              title={t('infra.empty')}
              description={tDyn(t, `infra.emptyHint.${tab}`, '')}
              action={
                <Button size="sm" onClick={() => pickNew(newOf || '')}>
                  <Plus /> {tab === 'domains' ? t('infra.new.domain') : t('infra.new.title')}
                </Button>
              }
              compact
            />
          ) : (
            <ResourceList
              key={`${tab}:${at}`}
              items={items}
              where={places.length > 1 && (!at || tab === 'domains')}
              groups={groups}
              v={v}
              byId={byId}
              shown={shown}
              filter={filter}
              onFilter={(f) => setFilter((x) => ({ ...x, ...f }))}
              onOpen={openRes}
            />
          )}
        </div>
      ) : null}
    </Page>
  )
}
