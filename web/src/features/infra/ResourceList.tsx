// A tab of the Infra page: one list, whatever the kind and the place. What needs a look first (a few lines, the rest one
// click away), then everything else. Search and the project filter only when there is something to filter; the place is
// picked in the sidebar (PlaceNav), so `items` are already those of the place.
import * as React from 'react'
import { ArrowUpRight, CheckCircle2, Search } from 'lucide-react'
import type { InfraKind, InfraResource, InfraView } from '@/lib/types'
import { useT, type TFn } from '@/i18n'
import { Badge, Input, Select, Sensitive, StatusDot, useMask, usePresentation } from '@/components/ui'
import { cn } from '@/lib/utils'
import { KIND_ICON, STATUS_TONE, isProblem, statusText, subtitle } from './shared'
import { projectFilter } from './placeLogic'
import { placeInfo, placeOf, type Place } from './places'

const ORDER: Record<string, number> = { down: 0, warn: 1, unknown: 2, ok: 3 }
const BAD_SHOWN = 5
const SHOWN = 50

/** Name of a place; a server name is masked in presentation mode. */
export function PlaceName({ p }: { p: Place }) {
  return p.sensitive ? <Sensitive>{p.label}</Sensitive> : <>{p.label}</>
}

/** The sites in front of an app (its addresses): shown on the app's line, not as lines of their own. */
export function frontsOf(r: InfraResource, byId: Map<string, InfraResource>): InfraResource[] {
  return r.kind === 'app' ? (r.links.map((id) => byId.get(id)).filter((x) => x?.kind === 'site' && x.location === r.location) as InfraResource[]) : []
}
const isFront = (r: InfraResource, byId: Map<string, InfraResource>) => r.kind === 'site' && r.links.some((id) => byId.get(id)?.kind === 'app' && byId.get(id)?.location === r.location)

type Row = { r: InfraResource; url: string | undefined; state: InfraResource }

/** One line per thing: an app and the site in front of it are the same one, in the worse of the two states. `byId`: what
 *  the page shows, so a hidden address of an app is neither its link nor its state. */
function toRows(items: InfraResource[], byId: Map<string, InfraResource>): Row[] {
  const shown = new Set(items.map((r) => r.id))
  return items
    .filter((r) => !isFront(r, byId) || !r.links.some((id) => shown.has(id) && byId.get(id)?.kind === 'app'))
    .map((r) => {
      const fronts = frontsOf(r, byId)
      const state = [r, ...fronts].sort((a, b) => ORDER[a.status] - ORDER[b.status])[0]
      return { r, url: r.urls[0] || fronts[0]?.urls[0], state: isProblem(state) ? state : r }
    })
}

/** How many lines these make. */
export const linesOf = (items: InfraResource[], byId: Map<string, InfraResource>) => toRows(items, byId).length

/** What a tab's pill says: how many of its lines need a look, and whether one is down. */
export function problemsOf(items: InfraResource[], byId: Map<string, InfraResource>) {
  const bad = toRows(items, byId).filter((x) => isProblem(x.state))
  return { n: bad.length, down: bad.some((x) => x.state.status === 'down') }
}

function Line({ row, place, onOpen }: { row: Row; place: Place | null; onOpen: () => void }) {
  const t = useT()
  const masked = usePresentation()
  const { r, url, state } = row
  const Icon = KIND_ICON[r.kind]
  const host = r.kind === 'app' && url ? url.replace(/^https?:\/\//, '').replace(/\/$/, '') : ''
  return (
    <li className="flex items-center pr-2 transition-colors hover:bg-muted">
      <button
        type="button"
        onClick={onOpen}
        className={cn('grid min-w-0 flex-1 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 py-2.5 pl-4 text-left', r.hidden && 'opacity-60')}
        data-testid="infra-row"
      >
        <StatusDot tone={STATUS_TONE[state.status]} label={statusText(state, t)} />
        {/* fixed widths on the right: the columns line up from one row to the next */}
        <span className={cn('grid min-w-0 items-center gap-x-4', place ? 'md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_9rem_8rem]' : 'md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_9rem]')}>
          <span className="flex min-w-0 items-center gap-2">
            <Icon className="size-4 shrink-0 text-muted-foreground max-md:hidden" />
            <span className="truncate text-sm font-medium">
              <Sensitive length={14}>{r.name}</Sensitive>
            </span>
            {r.details.harness && <Badge variant="muted">Harness</Badge>}
            {r.details.system && <Badge variant="muted">{t('infra.system')}</Badge>}
          </span>
          <span className="truncate text-[13px] text-muted-foreground max-md:text-xs">
            <Sensitive length={18}>{r.note || [subtitle(r, t), host].filter(Boolean).join(' · ')}</Sensitive>
          </span>
          <span className={cn('truncate text-xs max-md:hidden', state.status === 'down' ? 'text-destructive' : 'text-warning')}>{isProblem(state) && statusText(state, t)}</span>
          {place && (
            <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground max-md:hidden">
              <place.icon className="size-3.5 shrink-0" />
              <span className="truncate">
                <PlaceName p={place} />
              </span>
            </span>
          )}
        </span>
        {isProblem(state) && <span className={cn('max-w-28 truncate text-xs md:hidden', state.status === 'down' ? 'text-destructive' : 'text-warning')}>{statusText(state, t)}</span>}
      </button>
      {url && !masked ? (
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          className="ml-1 grid size-8 shrink-0 place-items-center rounded-md pointer-coarse:size-10 text-muted-foreground hover:bg-accent hover:text-primary"
          title={url}
          aria-label={url}
        >
          <ArrowUpRight className="size-4" />
        </a>
      ) : (
        <span className="ml-1 size-8 shrink-0 pointer-coarse:size-10" />
      )}
    </li>
  )
}

function Group({ title, tone, rows, limit, line }: { title?: string; tone?: 'down' | 'warn'; rows: Row[]; limit: number; line: (row: Row) => React.ReactNode }) {
  const t = useT()
  const [all, setAll] = React.useState(false)
  if (!rows.length) return null
  const shown = all ? rows : rows.slice(0, limit)
  return (
    <section className="grid grid-cols-[minmax(0,1fr)] gap-2" data-testid="infra-group">
      {title && (
        <h2 className="flex items-center gap-2 text-sm font-semibold">
          {title} <span className={cn('font-medium tabular-nums', tone === 'down' ? 'text-destructive' : tone === 'warn' ? 'text-warning' : 'text-muted-foreground')}>{rows.length}</span>
        </h2>
      )}
      <div className="overflow-hidden rounded-xl border bg-card">
        <ul className="divide-y">{shown.map(line)}</ul>
        {rows.length > shown.length && (
          <button type="button" onClick={() => setAll(true)} className="w-full border-t px-4 py-2.5 text-left text-[13px] text-muted-foreground hover:bg-muted hover:text-foreground">
            {t('infra.place.more', { count: rows.length - shown.length })}
          </button>
        )}
      </div>
    </section>
  )
}

export type ListFilter = { q: string; project: string }

/** What a search looks in: also the facts the line does not show (folder, port, server). */
function haystack(r: InfraResource, t: TFn) {
  const d = r.details
  return `${r.name} ${r.urls.join(' ')} ${r.location} ${r.project || ''} ${r.note} ${subtitle(r, t)} ${d.root || ''} ${(d.upstreams || []).join(' ')} ${d.compose_dir || ''} ${d.path || ''}`.toLowerCase()
}

/** `where`: say on each line where it is (several places on screen). `groups`: what comes under "To look at", one block per title (a tab with one kind has one, unnamed when alone). `shown`: `byId` without what is hidden. */
export function ResourceList({ items, where, groups, v, byId, shown, filter, onFilter, onOpen }: { items: InfraResource[]; where: boolean; groups: { title: string; kinds: InfraKind[] }[]; v: InfraView; byId: Map<string, InfraResource>; shown: Map<string, InfraResource>; filter: ListFilter; onFilter: (f: Partial<ListFilter>) => void; onOpen: (id: string) => void }) {
  const t = useT()
  const mask = useMask()
  const projects = [...new Set(items.map((r) => r.project).filter(Boolean))].sort() as string[]
  const { project, field } = projectFilter(projects, filter.project)
  const needle = filter.q.trim().toLowerCase()
  const rows = toRows(
    items.filter((r) => !project || r.project === project),
    shown,
  )
    .filter((x) => !needle || [x.r, ...frontsOf(x.r, shown)].some((r) => haystack(r, t).includes(needle)))
    .sort((a, b) => ORDER[a.state.status] - ORDER[b.state.status] || a.r.name.localeCompare(b.r.name))
  const bad = rows.filter((x) => isProblem(x.state))
  const good = rows.filter((x) => !isProblem(x.state)).sort((a, b) => a.r.name.localeCompare(b.r.name))
  const parts = groups.map((g) => ({ title: g.title, rows: good.filter((x) => g.kinds.includes(x.r.kind)) })).filter((g) => g.rows.length)
  const line = (row: Row) => <Line key={row.r.id} row={row} place={where ? placeInfo(placeOf(row.r, byId), v, t) : null} onOpen={() => onOpen(row.r.id)} />
  const search = items.length > 8 || !!filter.q
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-5">
      {(search || field) && (
        <div className="flex flex-wrap items-center gap-2" data-testid="infra-filters">
          {search && (
            <div className="relative min-w-0 flex-1 basis-56 max-sm:basis-32">
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input value={filter.q} onChange={(e) => onFilter({ q: e.target.value })} placeholder={t('infra.search')} aria-label={t('infra.search')} className="h-9 pl-9" data-testid="infra-search" />
            </div>
          )}
          {field && (
            <Select
              value={project ?? '_all'}
              onValueChange={(x) => onFilter({ project: x })}
              options={[{ value: '_all', label: t('infra.allProjects') }, ...projects.map((p) => ({ value: p, label: mask(p) }))]}
              className={cn('h-9 w-auto min-w-36', !project && 'max-sm:hidden')}
              aria-label={t('infra.project')}
            />
          )}
        </div>
      )}
      <Group key={`bad-${needle}`} title={t('infra.problems')} tone={bad.some((x) => x.state.status === 'down') ? 'down' : 'warn'} rows={bad} limit={needle ? SHOWN : BAD_SHOWN} line={line} />
      {parts.map((g) => (
        <Group key={g.title} title={parts.length > 1 || bad.length ? g.title : undefined} rows={g.rows} limit={SHOWN} line={line} />
      ))}
      {!rows.length && <p className="rounded-xl border border-dashed px-4 py-8 text-center text-[13px] text-muted-foreground">{t('infra.noMatch')}</p>}
      {rows.length > 0 && !bad.length && !needle && !project && (
        <p className="flex items-center gap-1.5 text-[13px] text-muted-foreground">
          <CheckCircle2 className="size-4 text-success" /> {t('infra.noProblem')}
        </p>
      )}
    </div>
  )
}
