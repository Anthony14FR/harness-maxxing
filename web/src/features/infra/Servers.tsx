// The Servers tab of the Infra page: one card per server (this one first: its load, what runs on it), then the accounts
// Harness reads with an API key (Cloudflare, Hostinger, Vercel...), and what to do when one is missing.
import type * as React from 'react'
import { Link } from 'react-router'
import { ArrowUpRight, Plus, ServerCog } from 'lucide-react'
import type { InfraResource, InfraView } from '@/lib/types'
import { tDyn, useT } from '@/i18n'
import { Badge, Button, Sensitive, StatusDot } from '@/components/ui'
import { cn } from '@/lib/utils'
import { KIND_ICON } from './shared'
import { isOn } from './placeLogic'
import { accountsOf, connectTo, type Account } from './places'

function SourceRow({ tone, title, what, children }: { tone: 'ok' | 'warn' | 'error' | 'idle'; title: React.ReactNode; what: string; children?: React.ReactNode }) {
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-2.5">
      <StatusDot tone={tone} />
      <div className="grid min-w-0 flex-1 basis-40 grid-cols-[minmax(0,1fr)] gap-0.5">
        <span className="truncate text-[13px] font-medium">{title}</span>
        <span className="text-xs text-muted-foreground">{what}</span>
      </div>
      {children && <div className="flex max-w-full min-w-0 flex-wrap items-center gap-2 text-xs">{children}</div>}
    </li>
  )
}

/** The accounts Harness reads with an API key: the connected ones with their state, the others as buttons that open the
 *  form of their key (Settings -> Keys). Servers have their cards above. `only`: the state of this account alone. */
export function Connections({ v, only }: { v: InfraView; only?: string }) {
  const t = useT()
  const all = accountsOf(v)
  const on = all.filter((p) => p.s?.connected && (!only || p.id === only))
  const off = all.filter((p) => !p.s?.connected && !only)
  const what = (p: Account) => tDyn(t, `infra.src.${p.id}`, '')
  return (
    <section className="grid grid-cols-[minmax(0,1fr)] gap-2" data-testid="infra-connections">
      {!only && <h2 className="text-sm font-semibold">{t('infra.src.title')}</h2>}
      {on.length > 0 && (
        <ul className="divide-y overflow-hidden rounded-xl border bg-card">
          {on.map((p) => {
            const missing = Object.entries(p.s?.sections || {}).filter(([, x]) => x && x !== 'ok').map(([k]) => tDyn(t, `infra.section.${k}`, k))
            return (
              <SourceRow key={p.id} tone={p.s?.error ? 'error' : missing.length ? 'warn' : 'ok'} title={
                p.s?.beta ? (
                  <span className="inline-flex items-center gap-2">
                    {p.label} <Badge variant="muted">{t('infra.beta')}</Badge>
                  </span>
                ) : p.label
              } what={what(p)}>
                {p.s?.error && (
                  <span className="max-w-80 min-w-0 truncate text-destructive">
                    <Sensitive length={16}>{p.s.error}</Sensitive>
                  </span>
                )}
                {missing.length > 0 && <span className="text-warning">{t('infra.src.missing', { list: missing.join(', ') })}</span>}
                {missing.length > 0 && p.tokenUrl && (
                  <a href={p.tokenUrl} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 text-primary hover:underline pointer-coarse:min-h-10">
                    {t('infra.src.fixRights')} <ArrowUpRight className="size-3" />
                  </a>
                )}
              </SourceRow>
            )
          })}
        </ul>
      )}
      {off.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13px] text-muted-foreground">{t('infra.src.more')}</span>
          {off.map((p) => (
            <Button key={p.id} variant="outline" size="sm" title={what(p)} asChild>
              <Link {...connectTo(p)}>
                <Plus /> {p.label}
              </Link>
            </Button>
          ))}
        </div>
      )}
    </section>
  )
}

export function Meter({ label, used, total }: { label: string; used: number; total: number }) {
  const pct = total ? Math.min(100, Math.round((used / total) * 100)) : 0
  return (
    <div className="grid gap-1">
      <div className="flex justify-between gap-1 text-[11px] text-muted-foreground">
        <span className="truncate">{label}</span>
        <span className="shrink-0 tabular-nums">{pct} %</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
        <div className={cn('h-full rounded-full', pct >= 90 ? 'bg-destructive' : pct >= 75 ? 'bg-warning' : 'bg-primary')} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

/** Memory, disk and processor of a server. */
export function Meters({ d }: { d: InfraResource['details'] }) {
  const t = useT()
  if (!d.mem_total) return null
  return (
    <div className="grid grid-cols-3 gap-4">
      <Meter label={t('infra.meter.memory')} used={d.mem_total - (d.mem_available || 0)} total={d.mem_total} />
      <Meter label={t('infra.meter.disk')} used={(d.disk_total || 0) - (d.disk_free || 0)} total={d.disk_total || 0} />
      <Meter label={t('infra.meter.cpu', { count: d.cpus || 0 })} used={Math.min(d.load?.[0] || 0, d.cpus || 1)} total={d.cpus || 1} />
    </div>
  )
}

/** One server: its load and what runs on it. */
export function ServerCard({ r, all, onOpen, onConnect }: { r: InfraResource; all: InfraResource[]; onOpen: () => void; onConnect?: React.ReactNode }) {
  const t = useT()
  const d = r.details
  const loc = d.this ? 'local' : d.server
  const here = loc ? all.filter((x) => isOn(x, loc) && x.kind !== 'server') : []
  const count = (k: string) => here.filter((x) => x.kind === k).length
  const how = d.not_connected ? t('infra.srv.notRead') : t('infra.srv.viaSsh', { user: d.user || 'root', host: d.host || '' })
  return (
    <li>
      <div
        role="button"
        tabIndex={0}
        onClick={onOpen}
        onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), onOpen())}
        className={cn('grid h-full cursor-pointer content-start gap-3 rounded-xl border bg-card p-4 transition-colors hover:border-primary/40', d.not_connected && 'border-dashed')}
        data-testid="infra-server-card"
      >
        <div className="flex items-start gap-3">
          <ServerCog className="mt-0.5 size-5 shrink-0 text-primary" />
          <div className="grid min-w-0 flex-1 gap-0.5">
            <span className="flex items-center gap-2">
              <StatusDot tone={r.status === 'ok' ? 'ok' : r.status === 'down' ? 'error' : r.status === 'warn' ? 'warn' : 'idle'} />
              <span className="truncate font-medium">{d.this ? t('infra.thisServer') : <Sensitive>{r.name}</Sensitive>}</span>
            </span>
            <span className="truncate text-xs text-muted-foreground">
              <Sensitive length={18}>{[d.hostname && d.hostname !== r.name ? d.hostname : null, (d.ips || [])[0], d.os || d.hostinger?.os].filter(Boolean).join(' · ')}</Sensitive>
            </span>
            {!d.this && (
              <span className="text-xs text-muted-foreground">
                <Sensitive length={18}>{how}</Sensitive>
              </span>
            )}
          </div>
        </div>
        <Meters d={d} />
        {here.length > 0 && (
          <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
            {(['site', 'database', 'bucket'] as const).map((k) => {
              const n = count(k)
              if (!n) return null
              const Icon = KIND_ICON[k]
              return (
                <span key={k} className="inline-flex items-center gap-1">
                  <Icon className="size-3.5" /> {t(`infra.count.${k}`, { count: n })}
                </span>
              )
            })}
          </div>
        )}
        {onConnect && (
          <div onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
            {onConnect}
          </div>
        )}
      </div>
    </li>
  )
}
