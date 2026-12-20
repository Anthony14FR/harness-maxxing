// A ```mermaid diagram opened in the file viewer: apart from the Files page's viewers, so a folder list does not load
// the diagram renderer.
import * as React from 'react'
import { Sensitive, Spinner } from '@/components/ui'
import { cn } from '@/lib/utils'
import { useT } from '@/i18n'
import { useHotkey } from '@/commands/shortcuts'
import { useDiagramSvg } from '@/components/ui/diagram'
import { usePanZoom, wheelZoom, ZoomButtons, ZOOMS } from './viewers'

/** A ```mermaid diagram of a conversation, opened like an image: fitted (up to 2x), zoom, drag to pan. */
export function DiagramView({ code, className }: { code: string; className?: string }) {
  const t = useT()
  const { svg, failed } = useDiagramSvg(code, 0)
  const [zoom, setZoom] = React.useState<'fit' | number>('fit')
  const box = React.useRef<HTMLDivElement>(null)
  const [boxSize, setBoxSize] = React.useState<{ w: number; h: number } | null>(null)
  React.useLayoutEffect(() => {
    const b = box.current
    if (!b) return
    const ro = new ResizeObserver(() => setBoxSize({ w: b.clientWidth, h: b.clientHeight }))
    ro.observe(b)
    return () => ro.disconnect()
  }, [])
  // Mermaid gives the drawing its size in the viewBox and caps it with an inline max-width: the viewer sizes it.
  const natural = React.useMemo(() => {
    const m = svg && /viewBox="[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)"/.exec(svg)
    return m ? { w: +m[1], h: +m[2] } : null
  }, [svg])
  const html = React.useMemo(() => svg?.replace(/max-width:\s*[\d.]+px;?/, ''), [svg])
  const fit = natural && boxSize ? Math.min(2, (boxSize.w - 32) / natural.w, (boxSize.h - 32) / natural.h) : 1
  const current = zoom === 'fit' ? fit : zoom
  const pz = usePanZoom(box, zoom, (dir) => setZoom(wheelZoom(current, dir)), null, {
    current,
    fit,
    set: setZoom,
    toggle: (p) => toggle(p),
    ready: () => !!natural,
  })
  const step = (dir: 1 | -1) => {
    pz.capture()
    const next = dir > 0 ? ZOOMS.find((x) => x > current + 0.001) : [...ZOOMS].reverse().find((x) => x < current - 0.001)
    if (next) setZoom(next)
  }
  const toggle = (point?: { x: number; y: number }) => {
    if (zoom === 'fit') pz.capture(point)
    setZoom(zoom === 'fit' ? Math.min(8, Math.max(1, fit * 2)) : 'fit')
  }
  useHotkey('+', () => step(1))
  useHotkey('=', () => step(1))
  useHotkey('-', () => step(-1))
  useHotkey('0', () => toggle())

  const size = natural ? { width: natural.w * current, height: natural.h * current } : undefined
  return (
    <div className={cn('relative flex min-h-0 flex-1 flex-col', className)} data-testid="diagram-view">
      <div
        ref={box}
        className={cn(
          'relative min-h-0 flex-1 bg-card',
          zoom === 'fit' ? 'flex items-center justify-center overflow-hidden p-4' : 'flex overflow-auto p-4',
          pz.cursor,
        )}
        data-zoomed={zoom !== 'fit' || undefined}
        onDoubleClick={(e) => toggle({ x: e.clientX, y: e.clientY })}
        {...pz.pan}
      >
        <Sensitive placeholder={<div className="size-full rounded-lg bg-muted" aria-label={t('presentation.hidden')} />}>
          {html ? (
            <div
              data-zoomable
              className={cn('shrink-0 select-none animate-in [&_svg]:size-full', zoom !== 'fit' && 'm-auto', failed && 'opacity-70')}
              style={size}
              dangerouslySetInnerHTML={{ __html: html }}
            />
          ) : failed ? (
            <span className="text-sm text-muted-foreground">{t('diagram.error')}</span>
          ) : (
            <Spinner className="size-5 text-primary" />
          )}
        </Sensitive>
      </div>
      <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center px-3">
        <div className="pointer-events-auto flex items-center gap-0.5 rounded-lg border bg-popover p-1 shadow-pop">
          <ZoomButtons fit={zoom === 'fit'} current={current} step={step} fitLabel={t('files.zoomIn')} onToggle={() => toggle()} onFit={() => setZoom('fit')} />
        </div>
      </div>
    </div>
  )
}
