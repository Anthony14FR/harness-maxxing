// "Ask Claude" of Infra: a new session in a topic (the resource's project by default), with what Infra knows in its
// first message, then the user's words. On the page of a resource and on the New pages (anything the forms do not do).
import * as React from 'react'
import { useNavigate } from 'react-router'
import { useCreateSession, useWorkspace } from '@/lib/queries'
import { errorMessage } from '@/lib/api'
import { useT } from '@/i18n'
import { Button, Select, Textarea, useMask } from '@/components/ui'

export function AskClaude({ context, project, title, placeholder }: { context: string; project?: string | null; title: string; placeholder?: string }) {
  const mask = useMask()
  const t = useT()
  const navigate = useNavigate()
  const { data: ws } = useWorkspace()
  const create = useCreateSession()
  const [q, setQ] = React.useState('')
  const topics = (ws?.projects || []).flatMap((p) => p.topics.map((tp) => ({ project: p.name, path: tp.path, label: `${p.name}/${tp.name}` })))
  const fallback = topics.find((tp) => tp.path.endsWith('/topics/inbox'))?.path || topics[0]?.path || ''
  const [topic, setTopic] = React.useState(() => topics.find((tp) => tp.project === project)?.path || fallback)
  React.useEffect(() => {
    if (!topic && fallback) setTopic(topics.find((tp) => tp.project === project)?.path || fallback)
  }, [topic, fallback, topics, project])
  const send = () => {
    const message = [context, '', q.trim()].join('\n')
    create.mutate({ path: topic, title: title.slice(0, 60), message }, { onSuccess: (s) => navigate(`/sessions/${s.id}`) })
  }
  return (
    <>
      <Textarea value={q} onChange={(e) => setQ(e.target.value)} placeholder={placeholder || t('infra.askPlaceholder')} rows={3} />
      <div className="flex flex-wrap items-center gap-2">
        <Select value={topic || undefined} onValueChange={setTopic} options={topics.map((tp) => ({ value: tp.path, label: mask(tp.label) }))} className="h-8 w-auto max-w-56 text-xs" aria-label={t('infra.askTopic')} />
        <Button size="sm" className="ml-auto" disabled={!q.trim() || !topic} loading={create.isPending} onClick={send}>
          {t('infra.askSend')}
        </Button>
      </div>
      {create.error && <p className="text-xs text-destructive">{errorMessage(create.error)}</p>}
    </>
  )
}
