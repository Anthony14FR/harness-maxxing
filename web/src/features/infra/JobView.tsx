// A background job of the hosting panel (server/maxxing/infra/jobs.py), followed live: its title, its state, the last
// lines of its log, its error. Used by the New pages and by the buttons of a resource (deploy, update, backup,
// restore, remove), which only start the job and show this.
import * as React from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, CircleAlert, X } from 'lucide-react'
import { useInfraJob, type InfraJob } from '@/lib/queries'
import { errorMessage } from '@/lib/api'
import { useT } from '@/i18n'
import { cn } from '@/lib/utils'
import { Button, Spinner } from '@/components/ui'

export function JobView({ id, onDone, onClose, done }: { id: string; onDone?: (job: InfraJob) => void; onClose?: () => void; done?: (job: InfraJob) => React.ReactNode }) {
  const t = useT()
  const qc = useQueryClient()
  const { data: job, error } = useInfraJob(id)
  const pre = React.useRef<HTMLPreElement>(null)
  const ended = React.useRef(false)
  React.useEffect(() => {
    if (pre.current) pre.current.scrollTop = pre.current.scrollHeight
  }, [job?.log?.length])
  React.useEffect(() => {
    if (job && job.status !== 'running' && !ended.current) {
      ended.current = true
      // what the job changed: the snapshot, the lists of the resource
      qc.invalidateQueries({ queryKey: ['infra'] })
      onDone?.(job)
    }
  }, [job, qc, onDone])
  const running = !job || job.status === 'running'
  const ok = job?.status === 'done'
  return (
    <div className="grid gap-2 rounded-xl border bg-card p-3" data-testid="infra-job" data-status={job?.status || 'running'}>
      <div className="flex items-center gap-2 text-sm">
        {running ? <Spinner className="size-4" /> : ok ? <CheckCircle2 className="size-4 text-success" /> : <CircleAlert className="size-4 text-destructive" />}
        <span className="min-w-0 flex-1 truncate font-medium">{job?.title || '…'}</span>
        <span className={cn('text-xs', running ? 'text-muted-foreground' : ok ? 'text-success' : 'text-destructive')}>{t(`infra.job.${job?.status || 'running'}`)}</span>
        {onClose && !running && (
          <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label={t('common.close')}>
            <X />
          </Button>
        )}
      </div>
      {!!job?.log?.length && (
        <pre ref={pre} className="max-h-64 overflow-auto rounded-lg bg-muted p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-all">
          {job.log.join('\n')}
        </pre>
      )}
      {job?.error && <p className="text-xs whitespace-pre-wrap text-destructive">{job.error}</p>}
      {error && <p className="text-xs text-destructive">{errorMessage(error)}</p>}
      {ok && done?.(job)}
    </div>
  )
}
