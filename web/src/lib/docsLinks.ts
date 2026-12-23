/** A link written in a docs page -> the route to open, or null (not ours). `slugs`: the pages that exist.
 *  Accepts `voice`, `/docs/voice#x`, and the file links of docs/user: `18-voice.md#x`, `./18-voice.md`. */
export function docRoute(href: string, slugs: ReadonlySet<string>): string | null {
  const file = /^(?:\.\/)?(?:\d+-)?([a-z0-9-]+)\.md(#.*)?$/i.exec(href)
  if (file) return slugs.has(file[1]) ? `/docs/${file[1]}${file[2] ?? ''}` : null
  if (/^[a-z0-9-]+(#.*)?$/i.test(href) || href.startsWith('/docs/')) {
    const m = /^(?:\/docs\/)?([^#]*)(#.*)?$/.exec(href)!
    return `/docs/${m[1].replace(/\.md$/, '')}${m[2] ?? ''}`
  }
  return null
}

/** What a docs page gives the markdown for a link: the click (`go(route)`) and the canonical `href` the browser
 *  keeps for a copied link or a click with Ctrl (the file name `11-settings-and-keys.md` is no address). */
export function docLink(href: string, slugs: ReadonlySet<string>, go: (to: string) => void): (() => void) & { href: string } | null {
  const to = docRoute(href, slugs)
  return to ? Object.assign(() => go(to), { href: to }) : null
}

/** A heading's anchor, as GitHub writes it: `What a package does` -> `what-a-package-does`. */
export function headingId(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s_-]/gu, '')
    .replace(/\s/g, '-')
}

/** The text of a markdown (hast) node. */
export function nodeText(n: { value?: unknown; children?: unknown[] } | undefined): string {
  if (!n) return ''
  if (typeof n.value === 'string') return n.value
  return (n.children ?? []).map((c) => nodeText(c as { value?: unknown; children?: unknown[] })).join('')
}

/** A page's text for the search (Markdown marks removed, names like GITHUB_TOKEN or --flag kept); kept per page text, as each key typed searches every page. */
const cleaned = new Map<string, string>()
function plainText(md: string): string {
  const hit = cleaned.get(md)
  if (hit !== undefined) return hit
  const text = md
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[#>*`|[\]()]+/g, ' ')
    .replace(/(?<!\w)_+|_+(?!\w)/g, ' ')
    .replace(/(^|\s)-+(?=\s|$)/g, ' ')
    .replace(/\s+/g, ' ')
  if (cleaned.size >= 200) cleaned.clear()
  cleaned.set(md, text)
  return text
}

/** The search hit of `q` in a page: the text around it, or null. */
export function snippet(md: string, q: string) {
  const text = plainText(md)
  const i = text.toLowerCase().indexOf(q.toLowerCase())
  if (i < 0) return null
  const s = Math.max(0, i - 40)
  return { before: (s > 0 ? '…' : '') + text.slice(s, i), match: text.slice(i, i + q.length), after: text.slice(i + q.length, i + q.length + 60) + '…' }
}

/** The heading id an address asks for (`#install-without-root`), once the page is on screen; null before or without. */
export function anchorId(hash: string, shown: boolean): string | null {
  if (!hash || !shown) return null
  const id = hash.slice(1)
  try {
    return decodeURIComponent(id)
  } catch {
    return id   // a stray % in the address: taken as written
  }
}
