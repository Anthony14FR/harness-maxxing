import * as React from 'react'
import { Copy } from 'lucide-react'
import { revealSecret } from '@/lib/queries'
import { errorMessage } from '@/lib/api'
import { copyText } from '@/lib/utils'
import type { Secret } from '@/lib/types'
import { useT } from '@/i18n'
import { Button, Sensitive, Skeleton, Tooltip, toast } from '@/components/ui'
import { useHideSecret } from './useHideSecret'

/** The value of a key, read when the card opens (KeyName) and gone with it: never in the query cache. */
export default function KeyCard({ secret, onClose }: { secret: Secret; onClose: () => void }) {
  const t = useT()
  const { name, note } = secret
  const [value, setValue] = React.useState<string | null>(null)
  const [error, setError] = React.useState('')
  React.useEffect(() => {
    let gone = false
    revealSecret(name).then(
      (r) => !gone && setValue(r.value),
      (e) => !gone && setError(errorMessage(e)),
    )
    return () => {
      gone = true
    }
  }, [name])
  useHideSecret(value !== null, onClose)
  const copy = async () => {
    if (value !== null && (await copyText(value))) toast.success(t('keys.copied', { name }))
  }
  return (
    <div className="grid gap-2" data-testid="key-card">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 font-mono text-[13px] font-medium [overflow-wrap:anywhere]">{name}</span>
        <Tooltip content={t('common.copy')}>
          <Button variant="ghost" size="icon-sm" onClick={copy} disabled={value === null} aria-label={t('common.copy')}>
            <Copy />
          </Button>
        </Tooltip>
      </div>
      {error ? (
        <p className="text-xs text-destructive">{error}</p>
      ) : value === null ? (
        <Skeleton className="h-7" />
      ) : (
        <code className="max-h-40 overflow-y-auto rounded-md bg-muted px-2 py-1.5 font-mono text-xs break-all whitespace-pre-wrap select-text" data-testid="key-value">
          <Sensitive length={12}>{value}</Sensitive>
        </code>
      )}
      {note && (
        <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">
          <Sensitive>{note}</Sensitive>
        </p>
      )}
    </div>
  )
}
