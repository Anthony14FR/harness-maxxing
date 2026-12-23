// The second-level sidebar of the Infra page: WHERE (this server, the other servers, the connected accounts), a filter
// the tabs keep; the tabs say WHAT. Shown only when there are several places. Touch: the left drawer (☰).
import * as React from 'react'
import { Link, useNavigate } from 'react-router'
import { Cloud, KeyRound, Layers, Plus, ServerCog, type LucideIcon } from 'lucide-react'
import type { InfraView } from '@/lib/types'
import { useT } from '@/i18n'
import { cn } from '@/lib/utils'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger, StatusDot } from '@/components/ui'
import { PageList } from '@/components/shell/PageList'
import { accountsOf, connectTo, type Place } from './places'
import { PlaceName } from './ResourceList'

export type PlaceState = { n: number; bad: number; down: boolean }
const ROW = 'flex h-9 w-full items-center gap-2.5 rounded-md px-2.5 text-sm max-md:text-[15px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground pointer-coarse:h-11'

export function PlaceNav({ v, places, at, stateOf, href, onServer }: {
  v: InfraView
  places: Place[]
  at: string | null
  /** what a place holds (null: every place) */
  stateOf: (at: string | null) => PlaceState
  href: (at: string | null) => string
  onServer: () => void
}) {
  const t = useT()
  const navigate = useNavigate()
  const row = (key: string | null, Icon: LucideIcon, label: React.ReactNode) => {
    const s = stateOf(key)
    const on = at === key
    return (
      <li key={key || '_all'}>
        <Link to={href(key)} aria-current={on ? 'page' : undefined} className={cn(ROW, on && 'bg-accent font-medium text-foreground hover:bg-accent')} data-testid={`infra-place-${key || 'all'}`}>
          <Icon className={cn('size-4 shrink-0', on && 'text-primary')} />
          <span className="min-w-0 flex-1 truncate">{label}</span>
          {s.bad > 0 && <StatusDot tone={s.down ? 'error' : 'warn'} label={`${t('infra.problems')}: ${s.bad}`} />}
          <span className="min-w-5 text-right text-xs text-muted-foreground tabular-nums">{s.n}</span>
        </Link>
      </li>
    )
  }
  const section = (title: string, list: Place[]) =>
    list.length > 0 && (
      <>
        <li className="mt-4 mb-1 px-2.5 text-[11px] font-semibold tracking-wider text-muted-foreground/80 uppercase">{title}</li>
        {list.map((p) => row(p.key, p.icon, <PlaceName p={p} />))}
      </>
    )
  const off = accountsOf(v).filter((a) => !a.s?.connected)
  return (
    <PageList id="infra" label={t('infra.title')}>
      <nav aria-label={t('infra.place.filter')} className="min-h-0 flex-1 overflow-y-auto p-2" data-testid="infra-places">
        <ul className="grid gap-0.5">
          {row(null, Layers, t('infra.place.everywhere'))}
          {section(t('infra.place.servers'), places.filter((p) => p.tier === 'own'))}
          {section(t('infra.place.hosts'), places.filter((p) => p.tier !== 'own'))}
          <li className="mt-4">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button type="button" className={ROW} data-testid="infra-place-add">
                  <Plus className="size-4 shrink-0" /> {t('infra.place.connect')}
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                <DropdownMenuItem onSelect={onServer}>
                  <ServerCog /> {t('infra.place.aServer')}
                </DropdownMenuItem>
                {off.length > 0 && <DropdownMenuSeparator />}
                {off.map((a) => {
                  const { to, state } = connectTo(a)
                  return (
                    <DropdownMenuItem key={a.id} onSelect={() => navigate(to, { state })} data-testid={`infra-connect-${a.id}`}>
                      <Cloud /> {a.label}
                    </DropdownMenuItem>
                  )
                })}
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => navigate('/settings/keys?add=')} data-testid="infra-connect-other">
                  <KeyRound /> {t('infra.place.other')}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </li>
        </ul>
      </nav>
    </PageList>
  )
}
