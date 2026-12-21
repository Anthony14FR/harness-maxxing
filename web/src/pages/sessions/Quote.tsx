// Quote: selecting text inside ONE reply of Claude (thread or side-question answer) shows a small "Quote"
// pill above the selection (below it on touch, clear of the native menu); clicking it puts the text in the
// composer's quotes card (with the quoted message element). Hidden on Escape, scroll, a click elsewhere or an empty
// selection. `selector` names the messages that can be quoted (agents and groups: their messages, `[data-quote]`).
// With `onSend` / `onNew`, two smaller actions sit under it: the quote goes to the composer of another session (picked
// in a dialog), or of a new session of the same topic.
import * as React from 'react'
import { createPortal } from 'react-dom'
import { MessageSquarePlus, MessagesSquare, Quote } from 'lucide-react'
import { cn } from '@/lib/utils'
import { EASE_OUT, reducedMotion } from '@/lib/presence'
import { useT } from '@/i18n'

type Pill = { x: number; y: number; below: boolean; text: string; from: Element; frame?: HTMLIFrameElement }

/** Reply the selection lies entirely in (an element matching `selector` inside `scope`), or null. */
function selectedReply(scope: HTMLElement | null, selector: string): { text: string; rect: DOMRect; from: Element } | null {
  const sel = window.getSelection()
  if (!scope || !sel || sel.isCollapsed || !sel.rangeCount) return null
  const range = sel.getRangeAt(0)
  const node = range.commonAncestorContainer
  const reply = (node instanceof Element ? node : node.parentElement)?.closest(selector)
  if (!reply || !scope.contains(reply)) return null
  const text = sel.toString().trim()
  if (!text) return null
  const rects = range.getClientRects()
  return { from: reply, text, rect: rects.length ? range.getBoundingClientRect() : (reply as HTMLElement).getBoundingClientRect() }
}

type QuotePillProps = {
  scope: React.RefObject<HTMLElement | null>
  onQuote: (text: string, from: Element) => void
  selector?: string
  /** The quote goes to another session (the caller asks which). */
  onSend?: (text: string) => void
  /** The quote starts a new session. */
  onNew?: (text: string) => void
}

/** The pill shown now, across every thread (sessions side by side, a page in a frame of each): one at a time. */
let owner: { hide: () => void } | null = null

export function QuotePill({ scope, onQuote, selector = '.mx-assistant', onSend, onNew }: QuotePillProps) {
  const [pill, setPill] = React.useState<Pill | null>(null)

  React.useEffect(() => {
    let timer = 0
    let dragging = false
    let touch = false
    const update = () => {
      const hit = selectedReply(scope.current, selector)
      if (!hit) return setPill(null)
      const { rect } = hit
      // Above the selection (below on touch, or when there is no room above), clamped to the viewport.
      const below = touch || rect.top < 56
      const x = Math.min(Math.max(rect.left + rect.width / 2, 56), window.innerWidth - 56)
      const y = below ? Math.min(rect.bottom + 8, window.innerHeight - 56) : rect.top - 8
      show({ x, y, below, text: hit.text, from: hit.from })
    }
    const later = (ms: number) => {
      window.clearTimeout(timer)
      timer = window.setTimeout(update, ms)
    }
    const onDown = (e: PointerEvent) => {
      touch = e.pointerType !== 'mouse'
      if ((e.target as Element | null)?.closest?.('[data-mx-quote-pill]')) return
      dragging = e.pointerType === 'mouse'
      window.clearTimeout(timer)
      setPill(null)
    }
    const onUp = () => {
      if (!dragging) return
      dragging = false
      later(10)
    }
    // Mouse: shown on release. Touch / keyboard: once the selection has stopped changing.
    const onChange = () => {
      if (dragging) return
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed) {
        window.clearTimeout(timer)
        setPill(null)
        return
      }
      later(touch ? 400 : 200)
    }
    const hide = () => {
      window.clearTimeout(timer)
      setPill(null)
    }
    const me = { hide }
    function show(p: Pill) {
      if (owner && owner !== me) owner.hide()
      owner = me
      setPill(p)
    }
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && hide()
    // A page shown in the thread (ArtifactEmbed) runs in a sandboxed frame: it says what is selected in it.
    const onFrame = (e: MessageEvent) => {
      const d = e.data as { mx?: unknown; text?: unknown; rect?: { x?: unknown; y?: unknown; w?: unknown; h?: unknown } | null } | null
      if (!d || d.mx !== 'quote-selection' || typeof d.text !== 'string') return
      const frame = [...(scope.current?.querySelectorAll<HTMLIFrameElement>('iframe[data-mx-quote-frame]') ?? [])].find((f) => f.contentWindow === e.source)
      if (!frame) return
      window.clearTimeout(timer)
      const text = d.text.trim()
      if (!text) return setPill(null)
      const f = frame.getBoundingClientRect()
      const n = (v: unknown, dflt: number) => (typeof v === 'number' && Number.isFinite(v) ? v : dflt)
      const r = d.rect ?? {}
      const left = f.left + Math.min(Math.max(n(r.x, 0), 0), f.width)
      const top = f.top + Math.min(Math.max(n(r.y, 0), 0), f.height)
      const bottom = Math.min(top + Math.max(n(r.h, 0), 0), f.bottom)
      const width = Math.max(n(r.w, 0), 0)
      const below = touch || top < 56
      const x = Math.min(Math.max(left + width / 2, 56), window.innerWidth - 56)
      const y = below ? Math.min(bottom + 8, window.innerHeight - 56) : top - 8
      show({ x, y, below, text, from: frame, frame })
    }
    window.addEventListener('message', onFrame)
    const el = scope.current
    document.addEventListener('pointerdown', onDown, true)
    document.addEventListener('pointerup', onUp, true)
    document.addEventListener('pointercancel', onUp, true)
    document.addEventListener('selectionchange', onChange)
    document.addEventListener('keydown', onKey)
    el?.addEventListener('scroll', hide, true)
    window.addEventListener('resize', hide)
    return () => {
      window.clearTimeout(timer)
      if (owner === me) owner = null
      document.removeEventListener('pointerdown', onDown, true)
      document.removeEventListener('pointerup', onUp, true)
      document.removeEventListener('pointercancel', onUp, true)
      document.removeEventListener('selectionchange', onChange)
      document.removeEventListener('keydown', onKey)
      el?.removeEventListener('scroll', hide, true)
      window.removeEventListener('resize', hide)
      window.removeEventListener('message', onFrame)
    }
  }, [scope, selector])

  // The pill (three rows with Send / New) must stay whole on screen: placed from its own size (offsetWidth/Height: its
  // entrance does not count), above or below the anchor, then moved back inside. A pill already shown glides to its new
  // place (the selection grew: touch handles, Shift+arrows), 160 ms, from where it is drawn (mid-glide too); one that
  // goes stays (the same element, `last`, inert) and fades out from its opacity of the moment, 120 ms. Nothing under
  // prefers-reduced-motion.
  const box = React.useRef<HTMLDivElement>(null)
  const wrap = React.useRef<HTMLDivElement>(null)
  const glide = React.useRef<Animation | null>(null)
  const placed = React.useRef<{ left: number; top: number } | null>(null)
  const last = React.useRef<{ pill: Pill; shift: { x: number; y: number } } | null>(null)
  const [, redraw] = React.useReducer((n: number) => n + 1, 0)
  const [shift, setShift] = React.useState({ x: 0, y: 0 })
  // a new pill (none shown, or the last one fading) is a new element: it comes in again
  const gen = React.useRef(0)
  const had = React.useRef(false)
  if (pill && !had.current) gen.current++
  had.current = !!pill
  const hasSend = !!onSend
  const hasNew = !!onNew
  React.useLayoutEffect(() => {
    const el = box.current
    const w = wrap.current
    const was = placed.current
    if (!pill || !el || !w) {
      placed.current = null
      const going = last.current
      if (pill || !going || !el || !el.animate || reducedMotion()) {
        last.current = null
        if (going) redraw()
        return
      }
      const a = el.animate([{ opacity: +getComputedStyle(el).opacity }, { opacity: 0, transform: 'scale(0.98)' }], { duration: 120, easing: EASE_OUT, fill: 'forwards' })
      a.onfinish = a.oncancel = () => {
        if (last.current !== going) return
        last.current = null
        redraw()
      }
      return
    }
    // where it is drawn now: mid-glide, the glide's offset on top of where it was going
    let seen = was
    if (was && glide.current) {
      const m = new DOMMatrix(getComputedStyle(w).transform)
      seen = { left: was.left + m.e, top: was.top + m.f }
    }
    glide.current?.cancel()
    glide.current = null
    const width = el.offsetWidth
    const height = el.offsetHeight
    const left = pill.x - width / 2
    const top = pill.below ? pill.y : pill.y - height
    const m = 8
    const x = left < m ? m - left : left + width > window.innerWidth - m ? window.innerWidth - m - (left + width) : 0
    const y = top < m ? m - top : top + height > window.innerHeight - m ? window.innerHeight - m - (top + height) : 0
    setShift({ x, y })
    const at = { left: left + x, top: top + y }
    placed.current = at
    last.current = { pill, shift: { x, y } }
    if (seen && w.animate && !reducedMotion() && (seen.left !== at.left || seen.top !== at.top))
      glide.current = w.animate([{ transform: `translate(${seen.left - at.left}px, ${seen.top - at.top}px)` }, { transform: 'none' }], { duration: 160, easing: EASE_OUT })
  }, [pill, hasSend, hasNew])

  const p = pill ?? last.current?.pill
  if (!p) return null
  const sh = pill ? shift : last.current!.shift
  const done = (run: (text: string, from: Element) => void) => () => {
    if (!pill) return
    // the selection as it is now (Shift+arrows just before the click: the pill has not caught up yet)
    const hit = pill.frame ? null : selectedReply(scope.current, selector)
    run(hit?.text ?? pill.text, hit?.from ?? pill.from)
    pill.frame?.contentWindow?.postMessage({ mx: 'quote-clear' }, '*') // the selection inside the page goes too
    setPill(null)
  }
  return createPortal(
    <div key={gen.current} ref={wrap} inert={!pill || undefined} className="pointer-events-none fixed z-50" style={{ left: p.x + sh.x, top: p.y + sh.y }}>
      <QuoteActions
        ref={box}
        className={cn('-translate-x-1/2', !p.below && '-translate-y-full', !pill && '[&_*]:pointer-events-none!')}
        onQuote={done(onQuote)}
        onSend={onSend && done(onSend)}
        onNew={onNew && done(onNew)}
      />
    </div>,
    document.body,
  )
}

type QuoteActionsProps = {
  onQuote: () => void
  onSend?: () => void
  onNew?: () => void
  className?: string
  ref?: React.Ref<HTMLDivElement>
}

/** The pill itself: "Quote", and under it "Send to a session" / "New session with it" when given. Also the pill of a
 * document of the file viewer (docComments.tsx), so both look the same. Pressing it never moves the selection. */
export function QuoteActions({ onQuote, onSend, onNew, className, ref }: QuoteActionsProps) {
  const t = useT()
  const more = [
    onSend && { key: 'send', icon: MessagesSquare, label: t('sessions.quote.send'), tip: t('sessions.quote.sendTip'), run: onSend },
    onNew && { key: 'new', icon: MessageSquarePlus, label: t('sessions.quote.new'), tip: t('sessions.quote.newTip'), run: onNew },
  ].filter(Boolean) as { key: string; icon: typeof Quote; label: string; tip: string; run: () => void }[]
  const keep = (e: React.SyntheticEvent) => e.preventDefault() // keeps the selection (and the focus) where it is
  const item = 'pointer-events-auto flex items-center whitespace-nowrap focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none'
  return (
    <div
      ref={ref}
      data-mx-quote-pill
      onPointerDown={keep}
      onMouseDown={keep}
      className={cn('mx-pill-in flex flex-col items-stretch gap-0.5', more.length > 0 && 'pointer-events-auto rounded-lg border bg-card p-0.5 shadow-xs', className)}
    >
      <button
        type="button"
        aria-label={t('sessions.quote.tip')}
        title={t('sessions.quote.tip')}
        onPointerDown={keep}
        onMouseDown={keep}
        onClick={onQuote}
        className={cn(
          item,
          'h-8 gap-1.5 rounded-lg px-2.5 text-[13px] font-medium hover:bg-accent pointer-coarse:h-10 pointer-coarse:px-3',
          more.length ? 'rounded-md' : 'border bg-card shadow-xs',
        )}
      >
        <Quote className="size-3.5 text-primary" /> {t('sessions.quote.action')}
      </button>
      {more.map((m) => (
        <button
          key={m.key}
          type="button"
          data-mx-quote-more={m.key}
          title={m.tip}
          onPointerDown={keep}
          onMouseDown={keep}
          onClick={m.run}
          className={cn(item, 'h-8 gap-1.5 rounded-md px-2.5 text-[13px] font-medium hover:bg-accent pointer-coarse:h-10 pointer-coarse:px-3')}
        >
          <m.icon className="size-3.5 text-primary" /> {m.label}
        </button>
      ))}
    </div>
  )
}
