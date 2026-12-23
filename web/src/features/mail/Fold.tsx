// A part of a form that opens and closes with its height, so what is below slides instead of jumping. The last content
// stays while it closes; nothing is cut once it is open (focus rings).
import * as React from 'react'
import { cn } from '@/lib/utils'

const MS = 300

export function Fold({ open, children, className }: { open: boolean; children?: React.ReactNode; className?: string }) {
  const last = React.useRef<React.ReactNode>(null)
  if (open) last.current = children
  // hidden: not rendered - closed: rendered, no height (first frame of the opening, and the closing) - settled: open, at rest
  const [state, setState] = React.useState<'hidden' | 'closed' | 'opening' | 'settled'>(open ? 'settled' : 'hidden')
  const box = React.useRef<HTMLDivElement>(null)
  React.useLayoutEffect(() => {
    if (open) {
      setState((s) => (s === 'hidden' ? 'closed' : s === 'settled' ? s : 'opening'))
      return
    }
    setState((s) => (s === 'hidden' ? s : 'closed'))
    const id = window.setTimeout(() => setState((s) => (s === 'closed' ? 'hidden' : s)), MS)
    return () => window.clearTimeout(id)
  }, [open])
  React.useLayoutEffect(() => {
    if (!open || state !== 'closed') return
    void box.current?.offsetHeight // the browser takes the closed height as the start of the transition
    setState('opening')
  }, [open, state])
  React.useEffect(() => {
    if (state !== 'opening') return
    const id = window.setTimeout(() => setState((s) => (s === 'opening' ? 'settled' : s)), MS)
    return () => window.clearTimeout(id)
  }, [state])
  const shown = open && (state === 'opening' || state === 'settled')
  return (
    <div
      ref={box}
      className={cn(
        'grid grid-cols-[minmax(0,1fr)] transition-[grid-template-rows,opacity] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
        shown ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0',
      )}
    >
      <div className={cn('min-h-0 min-w-0', state !== 'settled' && 'overflow-hidden')} inert={!open ? true : undefined}>
        {(open || state !== 'hidden') && <div className={className}>{open ? children : last.current}</div>}
      </div>
    </div>
  )
}
