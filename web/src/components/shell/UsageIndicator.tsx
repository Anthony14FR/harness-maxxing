import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Link, useMatch } from 'react-router'
import { useSessionsUI } from '@/pages/sessions/store'
import { useSessionSeeded, useUsage } from '@/lib/queries'
import { fmtDate, fmtRelative, windowSpan } from '@/lib/format'
import { cn } from '@/lib/utils'
import { fmtCredit } from '@/lib/format'
import { useLang, useT } from '@/i18n'
import type { UsagePayload, UsageWindow } from '@/lib/types'
import { usePresentation } from '@/components/ui/sensitive'
import { Sensitive, Tooltip } from '@/components/ui'
import { usePulseOnChange, useTween } from '@/lib/useTween'
import { MeterValue, RingArc, toneText, type MeterTone } from './Meter'
import { useWorkspaceTime } from '@/lib/useWorkspaceTime'

function useFocusedUsage() {
  const sessions = useMatch('/sessions/*')
  const col = useSessionsUI((s) => s.cols.find((c) => c.key === s.focused))
  const { data: session } = useSessionSeeded(sessions && col?.kind === 'session' ? col.id : null)
  return useUsage(true, true, session?.engine_choice, session?.model)
}

type PlanRow = { key: string; label: string; m: number; w: { pct: number; resets_at: number | null } }

/** Any plan's usage rows and details, the same for every subscription (Claude, Codex on ChatGPT...): its windows,
 *  shortest first (5 h, week, any other length), each with its reset, and the age of the reading when it comes from a
 *  turn; null without a percentage (no window shown as "0 % used"). */
function usePlanUsage(payload?: UsagePayload) {
  const t = useT()
  const lang = useLang()
  const { timezone: tz } = useWorkspaceTime()
  const engine = payload?.engine
  const other = !!engine && engine.provider !== 'claude' // another engine's plan, or a key (no plan rows)
  const plan = other ? engine?.plan_usage : null
  if (other ? !plan : !payload?.available) return null
  const wins = plan ? plan.windows : [{ minutes: 300, ...(payload!.five_hour ?? { pct: null, resets_at: null }) }, { minutes: 10080, ...(payload!.seven_day ?? { pct: null, resets_at: null }) }]
  const label = (m: number | null) => {
    if (m === 300) return t('usage.fiveHour')
    if (m === 10080) return t('usage.week')
    if (!m) return t('usage.window')
    const { unit, n } = windowSpan(m)
    return t(unit === 'day' ? 'usage.days' : unit === 'hour' ? 'usage.hours' : 'usage.minutes', { n })
  }
  const rows = wins
    .flatMap((w, i): PlanRow[] =>
      w.pct != null && Number.isFinite(w.pct) // no percentage: no row (not "0 % used")
        ? [{ key: w.minutes === 300 ? 'five' : w.minutes === 10080 ? 'week' : `w${i}`, label: label(w.minutes), m: w.minutes ?? Infinity, w: { pct: w.pct, resets_at: w.resets_at } }]
        : [])
    .sort((x, y) => x.m - y.m)
  if (!rows.length) return null
  const reset = (w: UsageWindow) =>
    w.resets_at ? t('usage.resets', { at: fmtDate(w.resets_at, lang, tz, { dateStyle: undefined, timeStyle: undefined, weekday: 'short', hour: '2-digit', minute: '2-digit' }) }) : null
  const noFive = !plan && !payload!.five_hour && payload!.plan === 'Ultra' // verified Ultra accounts have no 5-hour window
  const seenAt = plan ? plan.seen_at : payload!.source === 'turn' ? payload!.seen_at : null
  /** the details without their title (the sidebar's entry puts its own heading on top) */
  const lines = (
    <>
      {noFive && <span>{t('usage.noFiveHour')}</span>}
      {rows.map((r) => (
        <span key={r.key} className="tabular-nums">
          {r.label} · {t('usage.used', { pct: used(r.w) })}
          {reset(r.w) && <span className="opacity-70"> · {reset(r.w)}</span>}
        </span>
      ))}
      {seenAt && <span className="max-w-60 opacity-70">{t(plan ? 'usage.seenPlan' : 'usage.seen', { when: fmtRelative(seenAt, lang) })}</span>}
    </>
  )
  const name = plan ? (plan.plan ? plan.plan.charAt(0).toUpperCase() + plan.plan.slice(1) : null) : payload!.plan || null
  // the logo in the ring: the engine's plan (ChatGPT for Codex...), else the Claude plan
  const mark = other ? { id: engine!.provider || engine!.id, name: engine!.provider_label || engine!.label } : { name: 'Claude', id: 'claude' }
  return { rows, lines, other: other ? engine!.label : null, plan: name, mark }
}

const used = (w: { pct: number }) => Math.min(100, Math.max(0, Math.round(w.pct)))
const tone = (w: { pct: number }): MeterTone => (used(w) >= 90 ? 'error' : used(w) >= 70 ? 'warn' : undefined)

/** The ring's figures: the shortest window as the main ring (5 h, else the week or the plan's only window), the week as
 *  a thin inner ring when it is not the main one (else the next window); null without plan usage. */
function usePlanRing(payload?: UsagePayload) {
  const p = usePlanUsage(payload)
  if (!p) return null
  const main = p.rows[0] // the shortest window
  const next = p.rows.find((r) => r.key === 'week' && r !== main) ?? p.rows[1]
  return { ...p, main: { label: main.label, pct: used(main.w), tone: tone(main.w) }, second: next ? { label: next.label, pct: used(next.w), tone: tone(next.w) } : null }
}

export function useFocusedRing() {
  const lang = useLang()
  const { data } = useFocusedUsage()
  const plan = usePlanRing(data)
  const pct = creditPercent(data?.engine?.quota)
  const balance = data?.engine?.balances?.find((b) => !b.stale)
  if (balance) return { amount: fmtCredit(balance.amount, lang, [balance.low, balance.critical]) + ' ' + balance.currency, level: balance.level, pct }
  return pct == null ? plan : { main: { label: data?.engine?.provider_label, pct, tone: tone({ pct }) }, second: null }
}

function creditPercent(q?: NonNullable<UsagePayload['engine']>['quota']) {
  return q && q.limit != null && q.limit > 0 && Number.isFinite(q.used) ? used({ pct: 100 * q.used / q.limit }) : null
}

/** Plan usage as a ring: the main window's arc with its percentage counting in the centre, an optional thin
 *  inner arc (the week). Arcs glide (500 ms) and change colour smoothly (70 % warning, 90 % critical), the ring pops
 *  once when the main level changes; all instant under reduced motion. Presentational: see `useFocusedRing`. */
function PlanRing({
  mark,
  pct,
  tone: mainTone,
  second,
  size = 40,
  label,
  className,
}: {
  /** whose logo is drawn faintly behind the figure (`ProviderMark`): a provider or engine id and its name */
  mark?: { id: string; name: string }
  pct: number
  tone: MeterTone
  /** a thin inner ring (the week) */
  second?: { pct: number; tone: MeterTone } | null
  size?: number
  label?: string
  className?: string
}) {
  const ref = useRef<HTMLSpanElement>(null)
  usePulseOnChange(mainTone ?? 'ok', ref)
  const n = Math.round(useTween(pct))
  const w = Math.max(3, Math.round(size / 10)) // main arc: 4 px on a 40 px ring
  const r = size / 2 - w / 2
  const w2 = Math.max(1.5, w / 2)
  const r2 = r - w / 2 - 1.5 - w2 / 2
  return (
    <span ref={ref} role="img" aria-label={label} className={cn('relative inline-flex shrink-0 items-center justify-center', className)} style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden className="absolute inset-0">
        <RingArc r={r} width={w} pct={pct} tone={mainTone} size={size} />
        {second && <RingArc r={r2} width={w2} pct={second.pct} tone={second.tone} size={size} />}
      </svg>
      {/* the provider's logo (Claude, ChatGPT...) as a faint watermark behind the figure */}
      {mark && <ProviderMark {...mark} className="mx-claude-mark absolute" style={{ width: Math.round(size * 0.52), height: Math.round(size * 0.52) }} />}
      <span
        aria-hidden
        className={cn('relative font-semibold tabular-nums leading-none transition-colors duration-[400ms] ease-out motion-reduce:transition-none', mainTone ? toneText(mainTone) : 'text-foreground')}
        style={{ fontSize: Math.round(size * 0.28) }}
      >
        <Sensitive length={2}>
          {n}
          <span className="text-[0.65em] font-medium">%</span>
        </Sensitive>
      </span>
    </span>
  )
}

let logos: typeof import('@/engines/providerLogos') | null = null
let loading: Promise<typeof import('@/engines/providerLogos')> | null = null

/** The providers' logos, loaded once on demand (their own chunk, not the first load); null until then. */
function useLogos() {
  const [m, setM] = useState(logos)
  useEffect(() => {
    if (m) return
    let live = true
    ;(loading ??= import('@/engines/providerLogos').then((x) => (logos = x))).then((x) => live && setM(x), () => {})
    return () => {
      live = false
    }
  }, [m])
  return m
}

/** A provider's logo faint inside its quota ring (Claude, ChatGPT, Grok, Gemini, Kimi...: engines/providerLogos.ts); an
 *  unknown provider gets the first letter of its name; its opacity is `.mx-claude-mark` (globals.css). */
function ProviderMark({ id, name, className, style }: { id: string; name: string; className?: string; style?: CSSProperties }) {
  const m = useLogos()
  if (!m) return null
  const logo = m.logoOf(id)
  if (!logo)
    return (
      <svg viewBox="0 0 12 12" aria-hidden className={cn('shrink-0', className)} style={style}>
        <text x="6" y="8.6" textAnchor="middle" fontSize="8" fontWeight="700" fill="currentColor">
          {(name.trim()[0] || id[0] || '?').toUpperCase()}
        </text>
      </svg>
    )
  // static markup of providerLogos.ts (checked against the package), never data from the server
  return <svg viewBox="0 0 24 24" aria-hidden className={cn('shrink-0', className)} style={style} fill={logo.fill} fillRule={logo.fillRule} dangerouslySetInnerHTML={{ __html: logo.body }} />
}

/** The sidebar's Claude quota entry (under CPU / RAM / disk): the ring (the plan's logo faint inside it) alone in the
 *  folded bar, with "Claude quota · Max" and "5 h 47 % · Week 12 %" beside it once unfolded; the quota and its resets in a
 *  tooltip; a link to Settings -> Usage. The ring keeps its size and place in both states (only the text around it
 *  changes), and it is the same link, so the keyboard focus survives folding. Nothing without plan usage. */
export function ClaudeStatus({ collapsed }: { collapsed?: boolean }) {
  const { data } = useFocusedUsage()
  const ring = usePlanRing(data)
  if (ring) return <PlanStatus key={data?.engine?.provider} c={ring} collapsed={collapsed} />
  const e = data?.engine
  return e && e.provider !== 'claude' ? <EngineQuota e={e} collapsed={collapsed} /> : null
}

/** The sidebar's entry (a link to Settings -> Usage, as the Claude plan's) when the active engine is not paid by the Claude plan: "OpenCode · OpenRouter" and what is left
 *  of the key's credits (a ring when the key has a limit). Nothing to read (another provider): the engine's name only. */
function EngineQuota({ e, collapsed }: { e: NonNullable<UsagePayload['engine']>; collapsed?: boolean }) {
  const lang = useLang()
  const t = useT()
  const masked = usePresentation()
  const balances = e.balances?.filter((b) => !b.stale) || []
  const level = Math.max(0, ...balances.map((b) => b.level))
  const q = e.quota
  const pct = creditPercent(q)
  const usd = (n: number) => '$' + n.toFixed(2)
  // a plan whose usage nothing tells (Kimi Code, Z.AI Coding Plan...): said, never drawn as "0 %"
  const credit = q ? (typeof q.remaining === 'number' ? t('providers.left', { left: usd(q.remaining) }) : t('providers.spent', { used: usd(q.used) })) : e.plan_readable === false ? t('usage.planUnreadable') : e.model || ''
  const detail = masked ? '' : balances.length ? balances.map((b) => fmtCredit(b.amount, lang, [b.low, b.critical]) + ' ' + b.currency).join(' · ') : pct == null ? credit : `${pct}% · ${credit}`
  const heading = e.provider_label ? `${e.label} · ${e.provider_label}` : e.label
  const mark = { id: e.provider || e.id, name: e.provider_label || e.label } // OpenRouter's logo in its credits ring...
  return (
    <Tooltip content={<span className="grid gap-1 text-xs"><span className="font-medium">{heading}</span>{detail && <span>{detail}</span>}</span>} side="right">
      <Link
        to={balances.length ? `/settings/usage#credits-${e.provider}` : "/settings/usage"}
        aria-label={`${heading}: ${detail}`}
        data-testid="status-engine"
        className={cn(
          'flex h-[50px] min-w-0 items-center gap-2.5 rounded-md px-0.5 outline-none transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring',
          collapsed && 'w-11 justify-center px-0',
        )}
      >
        {pct != null ? <PlanRing mark={mark} pct={pct} tone={balances.length ? (level === 2 ? 'error' : level === 1 ? 'warn' : undefined) : tone({ pct })} /> : (
          <span className="relative inline-flex size-10 shrink-0 items-center justify-center">
            <svg viewBox="0 0 40 40" className="absolute inset-0 size-10 -rotate-90" aria-hidden>
              <circle cx="20" cy="20" r="16" fill="none" strokeWidth="4" className={level === 2 ? 'stroke-destructive' : level === 1 ? 'stroke-warning' : 'stroke-muted'} />
            </svg>
            <ProviderMark {...mark} className="mx-claude-mark absolute" style={{ width: 21, height: 21 }} />
          </span>
        )}
        {!collapsed && (
          <span className="mx-side-reveal grid h-9 min-w-0 flex-1 content-center gap-0.5 leading-tight">
            <span className="truncate text-[13px] font-medium text-foreground">{heading}</span>
            <span className={cn('truncate font-mono text-[11.5px] whitespace-nowrap', toneText(level === 2 ? 'error' : level === 1 ? 'warn' : undefined))}><Sensitive length={8}>{detail}</Sensitive></span>
          </span>
        )}
      </Link>
    </Tooltip>
  )
}

function PlanStatus({ c, collapsed }: { c: NonNullable<ReturnType<typeof usePlanRing>>; collapsed?: boolean }) {
  const t = useT()
  const lang = useLang()
  const pctText = (n: number) => (lang === 'en' ? `${n}%` : `${n} %`)
  const title = c.other ? t('shell.planQuota', { name: c.other }) : t('shell.claudeQuota')
  const heading = c.plan ? `${title} · ${c.plan}` : title
  const summary = c.rows.map((r, i) => `${i ? r.label.toLowerCase() : r.label} ${pctText(used(r.w))}`).join(' · ')
  const label = lang === 'en' ? `${heading}: ${summary}` : `${heading} : ${summary}`
  const tip = (
    <div className="grid gap-1.5 text-xs">
      <span className="font-medium">{heading}</span>
      {c.lines}
    </div>
  )
  return (
    <Tooltip content={tip} side="right">
      <Link
        to="/settings/usage"
        aria-label={label}
        data-testid={c.other ? 'status-plan' : 'status-claude'}
        className={cn(
          'flex h-[50px] min-w-0 items-center gap-2.5 rounded-md px-0.5 outline-none transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring',
          collapsed && 'w-11 justify-center px-0',
        )}
      >
        <PlanRing mark={c.mark} pct={c.main.pct} tone={c.main.tone} second={c.second} size={40} />
        {!collapsed && (
          <span className="mx-side-reveal grid h-9 min-w-0 flex-1 content-center gap-0.5 leading-tight">
            <span className="truncate text-[13px] font-medium text-foreground">{heading}</span>
            <span className="truncate text-[11.5px] whitespace-nowrap text-muted-foreground">
              <Sensitive length={8}>
              {c.rows.map((r, i) => (
                <span key={r.key}>
                  {i > 0 && ' · '}
                  {r.label} <TweenPct pct={used(r.w)} tone={tone(r.w)} render={pctText} />
                </span>
              ))}
              </Sensitive>
            </span>
          </span>
        )}
      </Link>
    </Tooltip>
  )
}

function TweenPct({ pct, tone: tn, render }: { pct: number; tone: MeterTone; render: (n: number) => string }) {
  return <MeterValue pct={pct} tone={tn} render={render} className="font-medium" />
}
