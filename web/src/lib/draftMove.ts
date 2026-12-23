/** Moving the unsent drafts of agents and groups when their project or topic is renamed (`from` and `to` are the
 *  workspace paths `projects/<p>` or `projects/<p>/topics/<t>`). Pure: only the storage it is given is touched. */

const DRAFT_HEADS = ['mx-draft:agent:', 'mx-draft:group:', 'mx-prefilled:agent:', 'mx-prefilled:group:']

/** `key` under its new path, or null when it is not a draft of something under `from`. */
export function movedDraftKey(key: string, from: string, to: string): string | null {
  const head = DRAFT_HEADS.find((h) => key.startsWith(h))
  if (!head) return null
  const rest = key.slice(head.length)
  if (!rest.startsWith(from) || !/^[/:]|^$/.test(rest.slice(from.length))) return null
  return head + to + rest.slice(from.length)
}

/** Moves every draft key (text, quotes, files, sends in flight...) under `from` to `to`, and the folder of the files
 *  they name with it (the folder moved on the server). A key already at the new place is never overwritten. */
export function moveStoredDrafts(store: Pick<Storage, 'length' | 'key' | 'getItem' | 'setItem' | 'removeItem'>, from: string, to: string) {
  if (from === to) return
  const moves: [string, string][] = []
  for (let i = 0; i < store.length; i++) {
    const k = store.key(i)
    const next = k && movedDraftKey(k, from, to)
    if (k && next) moves.push([k, next])
  }
  for (const [k, next] of moves) {
    let v = store.getItem(k)
    if (v === null || store.getItem(next) !== null) continue
    if (k.endsWith(':atts') || k.endsWith(':out')) v = v.split(`/${from}/`).join(`/${to}/`)
    store.setItem(next, v)
    store.removeItem(k)
  }
}
