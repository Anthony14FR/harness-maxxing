/** What the composer keeps in localStorage (pages/sessions/store.ts): the draft under `mx-draft:<key>`, its quotes,
 *  attachments, sends in flight, quote notes and folded quotes under `mx-draft:<key>:quotes|:atts|:out|:qnotes|:qfold`,
 *  the last prefill under `mx-prefilled:<key>`.
 *  Kept here, out of the sessions page, so signing out can clear it without loading that page. */
import { api } from './api'
import { moveStoredDrafts } from './draftMove'

const PREFIXES = ['mx-draft:', 'mx-prefilled:', 'mx-mail-']
const PARTS = ['', ':quotes', ':atts', ':out', ':qnotes', ':qfold']

/** Signing out: no unsent text or attachment path of any session, nor mail being written, stays in this browser. */
export function forgetAllDrafts() {
  try {
    const keys: string[] = []
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (k && PREFIXES.some((p) => k.startsWith(p))) keys.push(k)
    }
    for (const k of keys) localStorage.removeItem(k)
    // the files of a mail being written (features/mail/localDraft.ts)
    indexedDB.deleteDatabase('mx-mail')
    forgetAside()
  } catch {
    /* private mode */
  }
}

/** The side questions and answers (sessionStorage `mx-asides`, pages/sessions/Aside.tsx): of one session, or all of them.
 *  The page listens for this event to empty its store too. */
export const ASIDE_FORGET_EVENT = 'mx-forget-aside'
function forgetAside(sid?: string) {
  try {
    if (sid === undefined) sessionStorage.removeItem('mx-asides')
    else {
      const raw = sessionStorage.getItem('mx-asides')
      const state = raw ? JSON.parse(raw) : null
      if (state?.state?.bySid && Object.hasOwn(state.state.bySid, sid)) {
        delete state.state.bySid[sid]
        sessionStorage.setItem('mx-asides', JSON.stringify(state))
      }
    }
  } catch {
    /* private mode, or not JSON */
  }
  window.dispatchEvent(new CustomEvent(ASIDE_FORGET_EVENT, { detail: sid }))
}

/** A deleted session (agent, group): its draft keys go with it, and the files its box held, never sent. */
export function forgetDraft(key: string) {
  try {
    const held = JSON.parse(localStorage.getItem(`mx-draft:${key}:atts`) || '[]')
    if (Array.isArray(held)) discardFiles(held.map((a) => a?.path).filter((p): p is string => typeof p === 'string'))
  } catch {
    /* private mode, or not JSON */
  }
  try {
    for (const part of PARTS) localStorage.removeItem(`mx-draft:${key}${part}`)
    localStorage.removeItem(`mx-prefilled:${key}`)
    forgetAside(key)
  } catch {
    /* private mode */
  }
}

/** Draft key of an agent's box (`agent:<path>`) or a group's (`group:<path>`): never a session's (its id or `new:<path>`). */
export const agentDraftKey = (kind: 'agent' | 'group', path: string) => `${kind}:${path}`

/** The drafts of the agents (`kind` 'agent') or groups ('group') not in `paths` (the full list the server just gave):
 *  gone from another browser, or with their topic or project. An empty list prunes nothing (a folder that could not
 *  be read must not wipe every draft). */
export function pruneAgentDrafts(kind: 'agent' | 'group', paths: string[]) {
  if (!paths.length) return
  try {
    const keep = new Set(paths)
    const head = `mx-draft:${kind}:`
    const gone = new Set<string>()
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (!k?.startsWith(head)) continue
      const rest = k.slice(head.length)
      const part = PARTS.find((p) => p && rest.endsWith(p)) || ''
      const path = rest.slice(0, rest.length - part.length)
      if (!keep.has(path)) gone.add(path)
    }
    for (const path of gone) forgetDraft(agentDraftKey(kind, path))
  } catch {
    /* private mode */
  }
}

/** A project or topic renamed from here (`from` -> `to`, e.g. `projects/a/topics/b`): the drafts of its agents and
 *  groups follow, or the next list would take them for deleted ones. Another device's rename cannot be told from a
 *  deletion. */
export function moveAgentDrafts(from: string, to: string) {
  try {
    moveStoredDrafts(localStorage, from, to)
  } catch {
    /* private mode */
  }
}

/** Fired with the draft key when a draft is written from outside its composer: a mounted composer reloads it. */
export const DRAFT_EVENT = 'mx-draft'

/** `text` added after a draft, a blank line between them. */
export function joinDraft(cur: string, text: string): string {
  return [cur.trimEnd(), text].filter(Boolean).join(cur.trim() ? '\n\n' : '')
}

const boxes = new Map<string, (text: string) => void>()
/** A box of `key` open again takes what is added to its draft itself: its text may hold what was typed in the last
 *  250 ms, not stored yet, that reloading the stored draft would lose. -> unregisters. */
export function onAppendDraft(key: string, add: (text: string) => void): () => void {
  boxes.set(key, add)
  return () => {
    if (boxes.get(key) === add) boxes.delete(key)
  }
}

/** Adds `text` after the draft of `key` (a dictation that came back once its box was gone: another page) and tells
 *  a box of that key opened again meanwhile. false when the browser could not keep it (storage full, private mode):
 *  the caller shows the text rather than losing it. */
export function appendDraft(key: string, text: string): boolean {
  const box = boxes.get(key)
  if (box) {
    box(text)
    return true
  }
  try {
    localStorage.setItem(`mx-draft:${key}`, joinDraft(localStorage.getItem(`mx-draft:${key}`) || '', text))
  } catch {
    return false
  }
  window.dispatchEvent(new CustomEvent(DRAFT_EVENT, { detail: key }))
  return true
}

/** The uploaded files the drafts of this browser hold (`mx-draft:<key>:atts`, and sends in flight `:out`): the
 *  server never sweeps them as "never sent" (server/maxxing/attachments.py) while a browser names them. */
export function draftFiles(): string[] {
  const out = new Set<string>()
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (!k?.startsWith('mx-draft:') || !(k.endsWith(':atts') || k.endsWith(':out'))) continue
      let v: unknown
      try {
        v = JSON.parse(localStorage.getItem(k) || '[]')
      } catch {
        continue // one damaged draft: the others still count
      }
      if (!Array.isArray(v)) continue
      for (const e of v) {
        if (typeof e?.path === 'string') out.add(e.path)
        // an outbox entry's voice message (OutboxEntry.voice): kept like its files
        if (typeof e?.voice?.path === 'string') out.add(e.voice.path)
        if (Array.isArray(e?.attachments)) for (const p of e.attachments) if (typeof p === 'string') out.add(p)
      }
    }
  } catch {
    /* private mode, or not JSON */
  }
  return [...out].filter((p) => p.includes('/attachments/'))
}

let heldTimer = 0
let heldSent = ''
/** Tell the server which files the drafts hold (a few seconds after the drafts changed, and when the app opens). */
export function reportDraftFiles(delay = 5000) {
  window.clearTimeout(heldTimer)
  heldTimer = window.setTimeout(() => {
    const paths = draftFiles().slice(0, 2000)
    const sig = paths.join('\n')
    if (sig === heldSent || (!paths.length && !heldSent)) return
    void api.post('/api/attachments/held', { paths }).then(
      () => (heldSent = sig),
      () => {},
    )
  }, delay)
}

/** Files removed from a message box before they were sent (a chip removed, the draft of a deleted session): the
 *  server deletes those that are uploads no message names (never a file of the workspace attached from elsewhere). */
export function discardFiles(paths: string[]) {
  const mine = paths.filter((p) => p.includes('/attachments/'))
  for (let i = 0; i < mine.length; i += 100) void api.post('/api/attachments/discard', { paths: mine.slice(i, i + 100) }).catch(() => {})
}
