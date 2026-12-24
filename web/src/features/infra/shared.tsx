// Shared bits of the Infra page and of the ```infra chat blocks.
import * as React from 'react'
import { Boxes, ChevronDown, Container, Database, Globe, type LucideIcon, Server, Workflow, Zap } from 'lucide-react'
import type { InfraKind, InfraResource, InfraStatus } from '@/lib/types'
import type { DotTone } from '@/components/ui'
import { fmtBytes } from '@/lib/format'
import { tDyn, type TFn } from '@/i18n'
import { cn } from '@/lib/utils'

export const KIND_ICON: Record<InfraKind, LucideIcon> = {
  server: Server,
  site: Globe,
  worker: Zap,
  pages: Workflow,
  database: Database,
  bucket: Boxes,
  domain: Globe,
  app: Container,
}
export const PLATFORMS = ['vercel', 'netlify', 'supabase', 'github'] as const

/** Display name of a provider id (registrar, DNS, host, platform) from server/maxxing/infra (dnsinfo, platforms).
 *  No prototype: a server may be named "constructor" or "toString". */
export const PROVIDER_NAMES: Record<string, string> = Object.assign(Object.create(null), {
  cloudflare: 'Cloudflare', hostinger: 'Hostinger', ovh: 'OVHcloud', gandi: 'Gandi', namecheap: 'Namecheap', godaddy: 'GoDaddy',
  ionos: 'IONOS', aws: 'AWS', google: 'Google', vercel: 'Vercel', netlify: 'Netlify', porkbun: 'Porkbun', wix: 'Wix',
  o2switch: 'o2switch', infomaniak: 'Infomaniak', digitalocean: 'DigitalOcean', hetzner: 'Hetzner', 'name.com': 'Name.com',
  dnsimple: 'DNSimple', azure: 'Azure', vultr: 'Vultr', linode: 'Akamai (Linode)', squarespace: 'Squarespace',
  github: 'GitHub Pages', shopify: 'Shopify', webflow: 'Webflow', supabase: 'Supabase', render: 'Render', railway: 'Railway',
  fly: 'Fly.io', firebase: 'Firebase', heroku: 'Heroku', ghost: 'Ghost',
})
export function providerName(id: string | null | undefined, t: TFn): string {
  if (!id) return ''
  if (id === 'server') return t('infra.yourServer')
  if (id === 'other') return t('infra.elsewhere')
  return PROVIDER_NAMES[id] || id
}

export const STATUS_TONE: Record<InfraStatus, DotTone> = { ok: 'ok', warn: 'warn', down: 'error', unknown: 'idle' }

// Names shown for the other servers (their label, "VPS Hostinger"), set from the last /api/infra answer.
const serverLabels = new Map<string, string>()
export function rememberServers(servers?: { name: string; label?: string }[]) {
  for (const s of servers || []) serverLabels.set(s.name, s.label || s.name)
}

export const serverLabel = (name: string) => serverLabels.get(name) || name

/** Where a resource is; a server may have the name of a provider. */
export function locationLabel({ location: loc, provider }: Pick<InfraResource, 'location' | 'provider'>, t: TFn) {
  if (loc === 'local') return t('infra.thisServer')
  return provider === 'server' ? serverLabel(loc) : providerName(loc, t)
}

/** "http_404" -> "HTTP 404", known codes -> a sentence. */
export function statusText(r: InfraResource, t: TFn): string {
  const d = r.status_detail
  if (!d) return tDyn(t, `infra.status.${r.status}`, r.status)
  const m = /^http_(\d+)$/.exec(d)
  if (m) return `HTTP ${m[1]}`
  return tDyn(t, `infra.why.${d}`, d.replace(/_/g, ' '))
}

/** Days left to show for a domain or a certificate: none once it has expired (its status already says so). */
export function daysLeftShown(n: number | null | undefined): number | null {
  return n != null && n >= 0 ? n : null
}

/** The end of a file's folder: enough to tell two files of the same name apart. */
const folderOf = (path: string) => path.split('/').slice(0, -1).slice(-2).join('/')

const ENGINE_NAMES: Record<string, string> = { postgres: 'PostgreSQL', sqlite: 'SQLite', d1: 'Cloudflare D1', mysql: 'MySQL', mariadb: 'MariaDB', mongo: 'MongoDB', redis: 'Redis' }

/** One short line under the name: what it is and how big. */
export function subtitle(r: InfraResource, t: TFn): string {
  const d = r.details
  switch (r.kind) {
    case 'site':
      if (d.kind === 'proxy') {
        const port = /^(?:127\.0\.0\.1|localhost|\[::1\]):(\d+)$/.exec(d.upstreams?.[0] || '')?.[1]
        return port ? t('infra.sub.port', { port }) : t('infra.sub.proxy', { to: (d.upstreams || []).join(', ') })
      }
      if (d.kind === 'static') return t(d.recipe?.git ? 'infra.sub.git' : 'infra.sub.static')
      if (d.kind === 'redirect') return `${t('infra.kindRedirect')} ${String(d.redirect || '').replace(/^https?:\/\//, '').replace(/\{.*$/, '').replace(/\/$/, '')}`
      return d.kind || ''
    case 'database':
      return [d.engine === 'supabase' ? `Supabase Postgres ${d.version || ''}`.trim() : ENGINE_NAMES[d.engine] || d.engine, d.region, d.container ? `docker ${d.container}` : d.where === 'native' ? t('infra.native') : '', d.size != null ? fmtBytes(d.size) : '', d.tables ? t('infra.tables', { count: d.tables }) : '', d.path ? folderOf(d.path) : '']
        .filter(Boolean)
        .join(' · ')
    case 'bucket':
      return [d.engine === 'r2' ? 'R2' : d.engine || providerName(d.platform, t), d.public ? t('infra.public') : '', d.bytes != null ? fmtBytes(d.bytes) : '', d.objects != null ? t('infra.objects', { count: d.objects }) : '']
        .filter(Boolean)
        .join(' · ')
    case 'domain':
      return [
        daysLeftShown(d.days_left) != null && r.status_detail !== 'domain_expired' ? t('infra.expiresIn', { count: d.days_left }) : '',
        d.registrar ? providerName(d.registrar, t) : '',
        d.dns && d.dns !== d.registrar ? `DNS ${providerName(d.dns, t)}` : '',
      ]
        .filter(Boolean)
        .join(' · ')
    case 'server':
      return [d.os, d.ips?.[0], d.cpus ? `${d.cpus} CPU` : '', d.mem_total ? fmtBytes(d.mem_total) : '', d.disk_free != null ? t('infra.diskFree', { size: fmtBytes(d.disk_free) }) : '']
        .filter(Boolean)
        .join(' · ')
    case 'worker':
      return (d.routes || []).join(', ')
    case 'app':
      return t('infra.kind.app')
    case 'pages':
      return [d.platform ? providerName(d.platform, t) : '', d.framework, d.branch, d.repo?.github].filter(Boolean).join(' · ')
  }
  return ''
}

/** The tabs of the page: five, each one list. A Docker app is a site for its owner: same tab. */
export type Tab = 'sites' | 'data' | 'domains' | 'mail' | 'servers'
export const TAB_KINDS: Record<Exclude<Tab, 'mail'>, InfraKind[]> = {
  sites: ['site', 'worker', 'pages', 'app'],
  data: ['database', 'bucket'],
  domains: ['domain'],
  servers: ['server'],
}
export const tabOf = (k: InfraKind): Tab => (Object.keys(TAB_KINDS) as (keyof typeof TAB_KINDS)[]).find((x) => TAB_KINDS[x].includes(k)) || 'sites'
export const isProblem = (r: InfraResource) => r.status === 'down' || r.status === 'warn'

/** One line of a resource's page that opens on what it holds: closed, it says its state (`hint`), nothing else. */
export function Fold({ icon: Icon, title, hint, defaultOpen = false, children, testid }: { icon: React.ComponentType<{ className?: string }>; title: React.ReactNode; hint?: React.ReactNode; defaultOpen?: boolean; children: React.ReactNode; testid?: string }) {
  const [open, setOpen] = React.useState(defaultOpen)
  return (
    <section className="min-w-0" data-testid={testid}>
      <h2>
        <button type="button" onClick={() => setOpen((x) => !x)} aria-expanded={open} className="flex w-full items-center gap-3 px-4 py-3 text-left text-sm transition-colors hover:bg-muted">
          <Icon className="size-4 shrink-0 text-muted-foreground" />
          <span className="shrink-0 font-medium">{title}</span>
          <span className="min-w-0 flex-1 truncate text-right text-xs text-muted-foreground">{hint}</span>
          <ChevronDown className={cn('size-4 shrink-0 text-muted-foreground transition-transform duration-200', open && 'rotate-180')} />
        </button>
      </h2>
      {open && <div className="mx-unfold grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3 px-4 pt-1 pb-4">{children}</div>}
    </section>
  )
}
