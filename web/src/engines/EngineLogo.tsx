import { cn } from '@/lib/utils'
import { ENGINE_LOGOS } from './logoMarks'

/** The logo of the company behind an engine (Anthropic for Claude Code, OpenAI for Codex...), Maxxing Code's own mark
 *  for Maxxing Code. An engine without a known mark gets the initial of its name.
 *  `mono`: every mark in one plain colour (the text's), colours and gradients of the brand left out (inner lines in the
 *  background's colour): the composer's engine picker shows them all alike. */
export function EngineLogo({ id, label, className, mono }: { id: string; label?: string; className?: string; mono?: boolean }) {
  const mark = ENGINE_LOGOS[id]
  if (!mark) {
    return (
      <span aria-hidden className={cn('grid size-5 shrink-0 place-items-center rounded bg-muted text-[10px] font-semibold uppercase text-muted-foreground', className)}>
        {(label || id).slice(0, 1)}
      </span>
    )
  }
  return (
    <svg
      viewBox={mark.viewBox}
      fill="currentColor"
      fillRule={mark.evenodd ? 'evenodd' : undefined}
      aria-hidden
      className={cn('size-5 shrink-0', mono && "[&_[fill]:not([fill='none'])]:!fill-current [&_[stroke]:not([stroke='none'])]:!stroke-background", className)}
      dangerouslySetInnerHTML={{ __html: mark.svg }}
    />
  )
}
