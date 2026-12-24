// A background job of the hosting panel (server/maxxing/infra/jobs.py), followed live: its title, its state, the last
// lines of its log, its error. Used by the New pages and by the buttons of a resource (deploy, update, backup,
// restore, remove), which only start the job and show this.
import * as React from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, CircleAlert, X } from 'lucide-react'
import { jobIsGone, useInfraJob, type InfraJob } from '@/lib/queries'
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
  // Whether the reader is at the end of the log, known from the last scroll, i.e. before the new content is laid out.
  const follow = React.useRef(true)
  const text = job?.log?.join('\n') ?? ''
  const gone = jobIsGone(error) && (!job || job.status === 'running')   // an ended job keeps the result already read
  React.useEffect(() => {
    if (pre.current && follow.current) pre.current.scrollTop = pre.current.scrollHeight
  }, [text])
  React.useEffect(() => {
    if (job && job.status !== 'running' && !ended.current) {
      ended.current = true
      // what the job changed: the snapshot, the lists of the resource
      qc.invalidateQueries({ queryKey: ['infra'] })
      onDone?.(job)
    }
  }, [job, qc, onDone])
  React.useEffect(() => {
    // the server forgot the job: its result is unknown, the lists may have changed anyway. Not the job itself: asked
    // again, its 404 would start this over
    if (gone) qc.invalidateQueries({ queryKey: ['infra'], predicate: (q) => q.queryKey[1] !== 'job' })
  }, [gone, qc])
  const running = !gone && (!job || job.status === 'running')
  const ok = !gone && job?.status === 'done'
  return (
    <div className="grid gap-2 rounded-xl border bg-card p-3" data-testid="infra-job" data-status={gone ? 'gone' : job?.status || 'running'}>
      <div className="flex items-center gap-2 text-sm">
        {running ? <Spinner className="size-4" /> : ok ? <CheckCircle2 className="size-4 text-success" /> : <CircleAlert className="size-4 text-destructive" />}
        <span className="min-w-0 flex-1 truncate font-medium">{job?.title || '…'}</span>
        <span className={cn('text-xs', running ? 'text-muted-foreground' : ok ? 'text-success' : 'text-destructive')}>{t(gone ? 'infra.job.gone' : `infra.job.${job?.status || 'running'}`)}</span>
        {onClose && !running && (
          <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label={t('common.close')}>
            <X />
          </Button>
        )}
      </div>
      {!!job?.log?.length && (
        <pre
          ref={pre}
          onScroll={(e) => (follow.current = e.currentTarget.scrollHeight - e.currentTarget.scrollTop - e.currentTarget.clientHeight < 8)}
          className="max-h-64 overflow-auto rounded-lg bg-muted p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-all">
          {text}
        </pre>
      )}
      {job?.error && <p className="text-xs whitespace-pre-wrap text-destructive">{job.error}</p>}
      {error && !gone && <p className="text-xs text-destructive">{errorMessage(error)}</p>}
      {ok && done?.(job)}
    </div>
  )
}
