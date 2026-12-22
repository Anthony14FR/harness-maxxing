// The name of a key of the vault written as inline code in an answer (`OPENAI_API_KEY`, `$OPENAI_API_KEY`): a click
// shows its value in a card, without going to Settings -> Keys. Only the owner's click reads the value: an answer can
// name a key, never show it. Any other inline code, and a name the vault does not have, stays as written.
import * as React from 'react'
import type { Components } from 'react-markdown'
import { KeyRound } from 'lucide-react'
import { useSecrets } from '@/lib/queries'
import { withGroups } from '@/i18n'
import { Popover, PopoverContent, PopoverTrigger, Skeleton } from '@/components/ui'
import { cn } from '@/lib/utils'

const KeyCard = React.lazy(withGroups(['settings'], () => import('./KeyCard')))

/** `NAME`, `$NAME` or `${NAME}`, upper case as the vault names its keys (so that ordinary code never asks for the list). */
const KEY_NAME = /^(?:\$?([A-Z_][A-Z0-9_]{2,63})|\$\{([A-Z_][A-Z0-9_]{2,63})\})$/

type CodeProps = React.ComponentProps<'code'>

function KeyName({ name, className, children, ...props }: CodeProps & { name: string }) {
  const secret = useSecrets().data?.find((s) => s.name === name)
  const [open, setOpen] = React.useState(false)
  const close = React.useCallback(() => setOpen(false), [])
  if (!secret)
    return (
      <code className={className} {...props}>
        {children}
      </code>
    )
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        {/* a <code>, not a <button>: its text stays selectable with the sentence around it */}
        <code
          {...props}
          role="button"
          tabIndex={0}
          data-testid="key-name"
          className={cn('cursor-pointer outline-none hover:text-primary focus-visible:ring-2 focus-visible:ring-ring data-[state=open]:text-primary [a_&]:pointer-events-none', className)}
          onClick={(e) => {
            // the end of a text selection is not a click (prevented: the trigger does not open)
            if (window.getSelection()?.isCollapsed === false) e.preventDefault()
          }}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' && e.key !== ' ') return
            e.preventDefault()
            setOpen((o) => !o)
          }}
        >
          <KeyRound aria-hidden className="mr-1 inline size-[1em] align-[-0.125em] opacity-70" />
          {children}
        </code>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 p-3">
        <React.Suspense fallback={<Skeleton className="h-16" />}>
          <KeyCard secret={secret} onClose={close} />
        </React.Suspense>
      </PopoverContent>
    </Popover>
  )
}

/** Markdown overrides of an answer (`components`): the names of keys open their card. Fenced blocks are not concerned
 *  (Markdown's `pre` draws them itself). */
export const KEY_PARTS: Components = {
  code({ node: _n, ...props }) {
    const m = typeof props.children === 'string' ? KEY_NAME.exec(props.children) : null
    const name = m?.[1] ?? m?.[2]
    return name ? <KeyName name={name} {...props} /> : <code {...props} />
  },
}
