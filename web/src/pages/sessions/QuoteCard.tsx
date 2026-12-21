// The quotes card of the composer (inside its TuckedCard): a header (fold, "2 of 3", Previous / Next, clear) and the
// shown quote with the message line under it. Every change moves smoothly: the card goes to its new height
// (useSmoothHeight), the quote that leaves stays as a copy for a moment (out of the flow, it cannot be clicked) and
// slides out on the side it goes to (Previous / Next, a quote added), fades and shrinks (removed) or fades (folded),
// while the new one slides or fades in. Web Animations only, nothing under prefers-reduced-motion.
import * as React from 'react'
import { ChevronDown, ChevronLeft, ChevronRight, Quote, X } from 'lucide-react'
import { useT } from '@/i18n'
import { Sensitive, Tooltip } from '@/components/ui'
import { cn } from '@/lib/utils'
import { EASE_OUT, reducedMotion } from '@/lib/presence'
import { useSmoothHeight } from '@/lib/smoothHeight'
import { CloseButton } from '@/features/composer/MessageBox'
import { QUOTE_BAR, quotedFile } from './util'
import { QuotedFile } from './QuotedFile'

type Props = {
  quotes: string[]
  /** The shown quote (index in `quotes`). */
  at: number
  folded: boolean
  noteCount: number
  /** The message typed in the box (shown under the quote while the box writes the note). */
  message: string
  onFold: () => void
  onGo: (d: 1 | -1) => void
  onRemove: (q: string) => void
  onClear: () => void
  /** "Message: …" clicked: fold, the box writes the message. */
  onMessage: () => void
}

type Change = 'fold' | 'unfold' | 'next' | 'prev' | 'remove'
type Seen = { shown: string | undefined; folded: boolean; quotes: string[] }

/** What changed in the card between two renders (null: nothing that moves). */
function changeOf(prev: Seen, cur: Seen): Change | null {
  if (prev.folded !== cur.folded) return cur.folded ? 'fold' : 'unfold'
  if (cur.folded || prev.shown === cur.shown || prev.shown === undefined || cur.shown === undefined) return null
  if (!cur.quotes.includes(prev.shown)) return 'remove'
  return cur.quotes.indexOf(cur.shown) > cur.quotes.indexOf(prev.shown) ? 'next' : 'prev'
}

const SLIDE = 24
/** The quote that leaves, then the one that comes. */
const OUT: Record<Change, Keyframe[] | null> = {
  fold: [{ opacity: 1 }, { opacity: 0 }],
  unfold: null,
  next: [
    { opacity: 1, transform: 'none' },
    { opacity: 0, transform: `translateX(-${SLIDE}px)` },
  ],
  prev: [
    { opacity: 1, transform: 'none' },
    { opacity: 0, transform: `translateX(${SLIDE}px)` },
  ],
  remove: [
    { opacity: 1, transform: 'none' },
    { opacity: 0, transform: 'scale(0.97)' },
  ],
}
const IN: Record<Change, Keyframe[] | null> = {
  fold: null,
  unfold: [
    { opacity: 0, transform: 'translateY(-4px)' },
    { opacity: 1, transform: 'none' },
  ],
  next: [
    { opacity: 0, transform: `translateX(${SLIDE}px)` },
    { opacity: 1, transform: 'none' },
  ],
  prev: [
    { opacity: 0, transform: `translateX(-${SLIDE}px)` },
    { opacity: 1, transform: 'none' },
  ],
  remove: [{ opacity: 0 }, { opacity: 1 }],
}

const iconButton =
  'flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-30 pointer-coarse:size-9'

export function QuoteCard({ quotes, at, folded, noteCount, message, onFold, onGo, onRemove, onClear, onMessage }: Props) {
  const t = useT()
  const shown = quotes[at]
  const outer = React.useRef<HTMLDivElement>(null)
  const inner = React.useRef<HTMLDivElement>(null)
  const ghosts = React.useRef<HTMLDivElement>(null)
  const body = React.useRef<HTMLDivElement>(null)
  const swipe = React.useRef<{ x: number; y: number } | null>(null)
  useSmoothHeight(outer, inner)

  // The shown quote is about to go (React replaces it on commit): a copy of it is taken now, while the page still
  // shows it, and played out after the commit. Recomputed there: a render that never commits leaves nothing behind.
  const seen = React.useRef<Seen>({ shown, folded, quotes })
  const ghost = React.useRef<{ change: Change; node: HTMLElement; top: number } | null>(null)
  const now: Seen = { shown, folded, quotes }
  const change = changeOf(seen.current, now)
  if (change && OUT[change] && body.current && !reducedMotion()) ghost.current = { change, node: body.current.cloneNode(true) as HTMLElement, top: body.current.offsetTop }

  React.useLayoutEffect(() => {
    const c = changeOf(seen.current, { shown, folded, quotes })
    seen.current = { shown, folded, quotes }
    const g = ghost.current
    ghost.current = null
    if (!c || reducedMotion()) return
    const out = OUT[c]
    const layer = ghosts.current
    if (g && g.change === c && out && layer) {
      const n = g.node
      n.removeAttribute('data-testid')
      n.querySelectorAll('[data-testid]').forEach((e) => e.removeAttribute('data-testid'))
      n.setAttribute('aria-hidden', 'true')
      n.inert = true
      Object.assign(n.style, { position: 'absolute', left: '0', right: '0', top: `${g.top}px`, pointerEvents: 'none', transformOrigin: 'left center' })
      layer.appendChild(n)
      const a = n.animate?.(out, { duration: c === 'remove' ? 170 : 140, easing: EASE_OUT, fill: 'forwards' })
      if (a) a.onfinish = a.oncancel = () => n.remove()
      else n.remove()
    }
    const inn = IN[c]
    if (inn && body.current) body.current.animate?.(inn, { duration: 200, easing: EASE_OUT, delay: c === 'unfold' ? 0 : 50, fill: 'backwards' })
  })

  return (
    <div ref={outer} className="relative overflow-hidden">
      <div ref={inner}>
        <div className={cn('flex items-center gap-1.5 px-3 pt-2 text-xs text-muted-foreground', folded && 'pb-4.5')} data-testid="quote-card-head">
          <Tooltip content={t(folded ? 'qcard.unfold' : 'qcard.fold')}>
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={onFold}
              aria-expanded={!folded}
              data-testid="quote-fold"
              className="-ml-1 flex min-w-0 items-center gap-1.5 rounded-md px-1 py-0.5 outline-none hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:py-2"
            >
              <ChevronDown className={cn('size-3.5 shrink-0 transition-transform duration-200', folded && '-rotate-90')} />
              <Quote className="size-3.5 shrink-0 text-primary" />
              <span className="min-w-0 truncate">
                {quotes.length > 1 && !folded ? t('qcard.position', { at: at + 1, count: quotes.length }) : t('qcard.card', { count: quotes.length })}
                {noteCount > 0 && ` · ${t('qcard.notes', { count: noteCount })}`}
              </span>
            </button>
          </Tooltip>
          {quotes.length > 1 && !folded && (
            <span className="mx-fade ml-auto flex items-center gap-0.5">
              <Tooltip content={t('qcard.prev')}>
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => onGo(-1)}
                  disabled={at === 0}
                  aria-label={t('qcard.prev')}
                  data-testid="quote-prev"
                  className={iconButton}
                >
                  <ChevronLeft className="size-4" />
                </button>
              </Tooltip>
              <Tooltip content={t('qcard.next')}>
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => onGo(1)}
                  disabled={at === quotes.length - 1}
                  aria-label={t('qcard.next')}
                  data-testid="quote-next"
                  className={iconButton}
                >
                  <ChevronRight className="size-4" />
                </button>
              </Tooltip>
            </span>
          )}
          <CloseButton label={t('qcard.clear')} onClick={onClear} />
        </div>
        {shown !== undefined && !folded && (
          <div
            key={shown}
            ref={body}
            className="grid gap-1.5 overflow-hidden px-3 pt-1.5 pb-5"
            data-testid="quote-shown"
            data-own-swipe=""
            onTouchStart={(e) => (swipe.current = { x: e.touches[0].clientX, y: e.touches[0].clientY })}
            onTouchEnd={(e) => {
              const s0 = swipe.current
              swipe.current = null
              if (!s0) return
              const dx = e.changedTouches[0].clientX - s0.x
              if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(e.changedTouches[0].clientY - s0.y) * 1.5) onGo(dx < 0 ? 1 : -1)
            }}
          >
            <div className="group/quote flex items-start gap-1">
              {quotedFile(shown) ? (
                <div className={cn('min-w-0 flex-1 pl-2', QUOTE_BAR)}>
                  <QuotedFile path={quotedFile(shown)!} className="pr-2" />
                </div>
              ) : (
                <blockquote className={cn('line-clamp-3 min-w-0 flex-1 pl-3 text-[15px] leading-relaxed break-words whitespace-pre-wrap text-foreground/85', QUOTE_BAR)}>
                  <Sensitive length={16}>{shown}</Sensitive>
                </blockquote>
              )}
              <Tooltip content={t('qcard.remove')}>
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => onRemove(shown)}
                  aria-label={t('qcard.remove')}
                  className="-mr-1 flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground opacity-0 transition-opacity group-hover/quote:opacity-100 hover:bg-accent hover:text-foreground focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none pointer-coarse:opacity-100"
                >
                  <X className="size-3.5" />
                </button>
              </Tooltip>
            </div>
            {message && (
              <button
                type="button"
                onClick={onMessage}
                data-testid="quote-message"
                className="ml-3 flex min-w-0 items-center gap-1 rounded-md text-left text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span className="shrink-0">{t('qcard.message')}</span>
                <span className="min-w-0 truncate">
                  <Sensitive length={16}>{message}</Sensitive>
                </span>
              </button>
            )}
          </div>
        )}
      </div>
      {/* the quote that leaves, copied here for its way out (QuoteCard's effect): React keeps no child in it */}
      <div ref={ghosts} aria-hidden className="pointer-events-none absolute inset-0" />
    </div>
  )
}
