// A PDF read page by page, as pictures rendered by the server (/api/files/pdf/page): for the browsers that show
// no PDF inside a page - most phones, where the frame stays empty or stops at the first page. Pages load as they
// come near, two fingers (or − / +, a double tap, Ctrl + wheel) zoom, one finger scrolls.
import * as React from 'react'
import { Minus, Plus } from 'lucide-react'
import { Button, Tooltip } from '@/components/ui'
import { PDF_PAGE_WIDTHS, pdfPageUrl } from '@/lib/queries/files'
import { cn } from '@/lib/utils'
import { useT } from '@/i18n'
import { useTouchZoom, type Pt } from '@/lib/touch-zoom'
import { pageWindow, pageAtMiddle, pageInSpacer, spacerScale } from './pdfWindow'
import { wheelPixels } from './wheelDelta'

const ZOOMS = [1, 1.5, 2, 3, 4]
const MAX_ZOOM = 4
/** Widest a page is at 100 % (px): the width of a sheet of paper on a desk screen, the screen on a phone. */
const PAGE_MAX = 896
const clamp = (z: number) => Math.min(MAX_ZOOM, Math.max(1, z))
/** The step above or below `z` (− / +, the wheel). */
const stepFrom = (z: number, dir: 1 | -1) => (dir > 0 ? (ZOOMS.find((s) => s > z + 0.01) ?? MAX_ZOOM) : ([...ZOOMS].reverse().find((s) => s < z - 0.01) ?? 1))

const Page = React.memo(function Page({
  path,
  n,
  w,
  version,
  ratio,
  root,
}: {
  path: string
  n: number
  w: number
  version: number
  ratio: number
  root: React.RefObject<HTMLElement | null>
}) {
  const t = useT()
  const ref = React.useRef<HTMLDivElement>(null)
  const [near, setNear] = React.useState(n <= 2)
  /** This page's own height / width, known once its picture is there (the first page gives the others' until then). */
  const [shape, setShape] = React.useState<number | null>(null)
  const [src, setSrc] = React.useState<string | null>(null)
  // the address that failed, not a flag: a zoom or a new version of the file is another address, tried again
  const [failedUrl, setFailedUrl] = React.useState<string | null>(null)
  const want = pdfPageUrl(path, n, w, version)
  // the error replaces the picture only when the picture shown failed: a sharper one that failed to load (after a
  // zoom) leaves the page as it was
  const failed = src !== null && failedUrl === src

  React.useEffect(() => {
    const el = ref.current
    if (!el) return
    const io = new IntersectionObserver(([e]) => setNear(e.isIntersecting), { root: root.current, rootMargin: '150% 0px' })
    io.observe(el)
    return () => io.disconnect()
  }, [root])

  React.useEffect(() => {
    if (!near || src === want || failedUrl === want) return
    if (!src) return setSrc(want)
    // A sharper picture (after a zoom) takes the place of the one shown once it is loaded: never a blank page.
    let live = true
    const img = new Image()
    img.onload = () => live && setSrc(want)
    img.onerror = () => live && setFailedUrl(want)
    img.src = want
    return () => {
      live = false
    }
  }, [near, want, src, failedUrl])

  return (
    <div
      ref={ref}
      className="relative w-full overflow-hidden rounded-[2px] bg-white shadow-sm ring-1 ring-black/10"
      style={{ aspectRatio: `1 / ${shape ?? ratio}` }}
      data-page={n}
    >
      {failed ? (
        <p className="absolute inset-0 flex items-center justify-center p-4 text-center text-xs text-neutral-500">{t('doc.pdfPageError', { n })}</p>
      ) : (
        // far pages keep their place, not their picture (a 300-page file is not 300 decoded pictures on a phone)
        near &&
        src && (
          <img
            src={src}
            alt={t('doc.pdfPage', { n })}
            className="absolute inset-0 size-full select-none"
            draggable={false}
            decoding="async"
            onLoad={(e) => {
              const i = e.currentTarget
              if (i.naturalWidth) setShape(i.naturalHeight / i.naturalWidth)
            }}
            onError={() => setFailedUrl(src)}
          />
        )
      )}
    </div>
  )
})

export function PdfPages({
  path,
  pages,
  ratio,
  version,
  className,
  children,
}: {
  path: string
  pages: number
  /** Height / width of the first page. */
  ratio: number
  version: number
  className?: string
  /** Buttons at the end of the bar (open, download). */
  children?: React.ReactNode
}) {
  const t = useT()
  const box = React.useRef<HTMLDivElement>(null)
  const [zoom, setZoom] = React.useState(1)
  /** The zoom the pictures are asked for: follows `zoom` once the fingers are up (no reload at every frame of a pinch). */
  const [sharp, setSharp] = React.useState(1)
  const [page, setPage] = React.useState(1)
  // before the box is measured: the screen's width (what a phone shows), so the first pages are asked once
  const [width, setWidth] = React.useState(() => Math.min(window.innerWidth, PAGE_MAX))
  const anchor = React.useRef<{ px: number; py: number; fx: number; fy: number } | null>(null)
  const from = React.useRef(1)
  /** The zoom of the last pinch move (pinchEnd may run before React renders it). */
  const pinched = React.useRef(1)
  const inner = React.useRef<HTMLDivElement>(null)
  // A page's width and the gap between pages (px), for the height the pages not mounted stand for
  const [metrics, setMetrics] = React.useState(() => ({ pw: Math.min(window.innerWidth, PAGE_MAX) - 16, pg: 8 }))
  /** The page at the middle of the screen, and (box top) where it was drawn: kept in place when the window of mounted pages moves. */
  const reading = React.useRef<{ n: number; y: number | null } | null>(null)
  const jump = React.useRef(false)
  const unit = metrics.pw * ratio + metrics.pg
  const scale = spacerScale(pages, unit)
  const scaleNow = React.useRef({ scale, unit })
  scaleNow.current = { scale, unit }

  /** Called before any zoom change: the point under the fingers (default: the centre) stays where it is. */
  const capture = React.useCallback((p?: Pt) => {
    const b = box.current
    if (!b) return
    const r = b.getBoundingClientRect()
    const px = p ? p.x - r.left : b.clientWidth / 2
    const py = p ? p.y - r.top : b.clientHeight / 2
    anchor.current = { px, py, fx: (b.scrollLeft + px) / b.scrollWidth, fy: (b.scrollTop + py) / b.scrollHeight }
  }, [])
  React.useLayoutEffect(() => {
    const a = anchor.current
    const b = box.current
    anchor.current = null
    if (!a || !b) return
    b.scrollLeft = a.fx * b.scrollWidth - a.px
    b.scrollTop = a.fy * b.scrollHeight - a.py
  }, [zoom])

  const set = React.useCallback(
    (z: number, p?: Pt) => {
      capture(p)
      setZoom(clamp(z))
      setSharp(clamp(z))
    },
    [capture],
  )
  const now = React.useRef(zoom)
  now.current = zoom

  useTouchZoom(box, {
    pinchStart: () => void (from.current = pinched.current = zoom),
    pinch: (scale, mid) => {
      capture(mid)
      pinched.current = clamp(from.current * scale)
      setZoom(pinched.current)
    },
    // back to the full page when at or just above it, else the nearest step when close (98 % -> 100 %); the last
    // move of the fingers comes in the same frame as their release: read from the ref, not from this render
    pinchEnd: (mid) => {
      const z = pinched.current
      set(z < 1.05 ? 1 : (ZOOMS.find((s) => Math.abs(s - z) / s < 0.04) ?? Math.round(z * 100) / 100), mid)
    },
    doubleTap: (p) => set(zoom > 1.01 ? 1 : 2, p),
  })

  React.useEffect(() => {
    const b = box.current
    if (!b) return
    let raf = 0
    const onScroll = () => {
      if (raf) return
      raf = requestAnimationFrame(() => {
        raf = 0
        const mid = b.scrollTop + b.clientHeight / 2
        const top = b.getBoundingClientRect().top - b.scrollTop
        // the pages' own boxes (their heights differ); the first page's shape stands for the ones not mounted
        const boxes = Array.from(b.querySelectorAll<HTMLElement>('[data-page]'), (el) => {
          const r = el.getBoundingClientRect()
          return { n: Number(el.dataset.page), top: r.top - top, bottom: r.bottom - top }
        })
        const hit = pageAtMiddle(boxes, mid)
        const { scale: f, unit: u } = scaleNow.current
        if (f < 1) {
          // a very long file: the blocks of pages not mounted are shorter than their pages, the estimate follows them
          jump.current = hit === null
          reading.current = { n: hit ?? pageInSpacer(boxes, mid, u * f, pages), y: null }
          return setPage(reading.current.n)
        }
        setPage(hit ?? Math.min(pages, Math.max(1, Math.floor((mid / b.scrollHeight) * pages) + 1)))
      })
    }
    // Ctrl / ⌘ + wheel (a trackpad pinch sends the same) zooms the pages, not the whole interface.
    let acc = 0
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      acc += wheelPixels(e.deltaY, e.deltaMode)
      if (Math.abs(acc) < 30) return
      set(stepFrom(now.current, acc < 0 ? 1 : -1), { x: e.clientX, y: e.clientY })
      acc = 0
    }
    // The pictures are asked at the size they are shown (screen pixels), in three widths the server keeps.
    const measure = () => {
      const i = inner.current
      if (i) {
        const cs = getComputedStyle(i)
        const pw = i.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)
        const pg = parseFloat(cs.rowGap)
        if (pw > 0 && pg >= 0) setMetrics((m) => (Math.abs(m.pw - pw) < 0.5 && m.pg === pg ? m : { pw, pg }))
      }
      setWidth(Math.min(b.clientWidth, PAGE_MAX))
      onScroll()
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(b)
    if (inner.current) ro.observe(inner.current) // a zoom changes the pages' width, not the box's
    b.addEventListener('scroll', onScroll, { passive: true })
    b.addEventListener('load', onScroll, true) // a picture gives its page its own height
    b.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      cancelAnimationFrame(raf)
      ro.disconnect()
      b.removeEventListener('scroll', onScroll)
      b.removeEventListener('load', onScroll, true)
      b.removeEventListener('wheel', onWheel)
    }
  }, [pages, set])

  const need = width * sharp * Math.min(window.devicePixelRatio || 1, 3)
  const w = PDF_PAGE_WIDTHS.find((x) => x >= need * 0.9) ?? PDF_PAGE_WIDTHS[PDF_PAGE_WIDTHS.length - 1]
  const [first, last] = pageWindow(page, pages)
  // Where the page read is drawn now (before the DOM changes), so that a move of the window or a zoom keeps it there
  const r = reading.current
  if (scale < 1 && r && !jump.current) {
    const el = box.current?.querySelector<HTMLElement>(`[data-page="${r.n}"]`)
    r.y = el ? el.getBoundingClientRect().top : null
  }
  React.useLayoutEffect(() => {
    const b = box.current
    const a = reading.current
    if (!b || !a || scale >= 1) return
    const el = b.querySelector<HTMLElement>(`[data-page="${a.n}"]`)
    if (!el) return
    const top = el.getBoundingClientRect().top
    // after a jump (the page was estimated): its middle goes to the middle of the screen; else the page stays where it was
    const d = jump.current ? top + el.offsetHeight / 2 - (b.getBoundingClientRect().top + b.clientHeight / 2) : a.y === null ? 0 : top - a.y
    jump.current = false
    if (Math.abs(d) >= 0.5) b.scrollTop += d
  })
  const list = React.useMemo(() => Array.from({ length: last - first + 1 }, (_, i) => first + i), [first, last])
  // k pages not mounted: k heights (a percentage of padding is one of the page's width) and the k - 1 gaps between them
  // (very long files: a share `scale` of that, so that the whole stays under what a browser can scroll)
  const gap = (k: number) =>
    k > 0 && <div aria-hidden style={{ paddingTop: scale < 1 ? `max(0px, calc(${k * scale * ratio * 100}% + ${k * scale - 1} * var(--pg)))` : `calc(${k * ratio * 100}% + ${k - 1} * var(--pg))` }} />

  return (
    <div className={cn('flex min-h-0 flex-1 flex-col', className)} data-testid="pdf-pages">
      <div ref={box} className="min-h-0 flex-1 overflow-auto overscroll-contain bg-sunken" data-zoomed={zoom > 1.01 ? '' : undefined} data-testid="pdf-scroll">
        <div ref={inner} className="mx-auto grid gap-(--pg) p-2 [--pg:0.5rem] md:p-4 md:[--pg:0.75rem]" style={{ width: `${zoom * 100}%`, maxWidth: PAGE_MAX * zoom }}>
          {gap(first - 1)}
          {list.map((n) => (
            <Page key={n} path={path} n={n} w={w} version={version} ratio={ratio} root={box} />
          ))}
          {gap(pages - last)}
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-1 border-t px-2 py-1 md:px-3">
        <Tooltip content={t('files.zoomOut')}>
          <Button variant="ghost" size="icon-sm" onClick={() => set(stepFrom(zoom, -1))} disabled={zoom <= 1.01} aria-label={t('files.zoomOut')}>
            <Minus />
          </Button>
        </Tooltip>
        <button
          type="button"
          onClick={() => set(1)}
          className="h-8 min-w-12 rounded-md px-1.5 text-xs font-medium whitespace-nowrap text-muted-foreground tabular-nums outline-none hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:h-10"
          aria-label={t('files.fit')}
          data-testid="pdf-zoom"
        >
          {Math.round(zoom * 100)}%
        </button>
        <Tooltip content={t('files.zoomIn')}>
          <Button variant="ghost" size="icon-sm" onClick={() => set(stepFrom(zoom, 1))} disabled={zoom >= MAX_ZOOM - 0.01} aria-label={t('files.zoomIn')}>
            <Plus />
          </Button>
        </Tooltip>
        <span className="mx-2 text-xs whitespace-nowrap text-muted-foreground tabular-nums" aria-label={t('doc.pdfPageOf', { n: page, count: pages })} data-testid="pdf-page">
          {page} / {pages}
        </span>
        <div className="ml-auto flex items-center gap-1">{children}</div>
      </div>
    </div>
  )
}
