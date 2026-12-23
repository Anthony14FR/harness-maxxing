// The Apps panel's layout (settings `apps_layout`): two sections, Features (page routes like /files) and Extensions
// (extension pages /x/<id>), that never mix. Each has its base group (id `features` / `extensions`, no title, shown
// first) and the sub-groups the user creates in it, with a title. The sidebar follows the panel's order: its pages and
// its pinned extension pages (`sidebar_order` and the pin order are rewritten from it on each change).
import type { AppGroup, Settings } from '@/lib/types'

export type { AppGroup }
export type Kind = AppGroup['kind']

export const BASE: Record<Kind, string> = { features: 'features', extensions: 'extensions' }
export const KINDS: Kind[] = ['features', 'extensions']

/** The section of an app. */
export const kindOf = (route: string): Kind => (route.startsWith('/x/') ? 'extensions' : 'features')

/** The layout to show, in its canonical order (Features base, its sub-groups, Extensions base, its sub-groups): the
 *  saved groups with only the apps that exist and belong to their section; an app not placed yet (a page switched on
 *  later, a new extension) at the end of its section's base group. */
export function resolveLayout(saved: AppGroup[] | undefined, pages: string[], exts: string[]): AppGroup[] {
  const known = new Set([...pages, ...exts])
  const seen = new Set<string>()
  const clean = (saved || []).map((g) => {
    // a base group keeps to its own section, whatever kind it was saved with (it would show twice otherwise)
    const kind: Kind = g.id === BASE.features ? 'features' : g.kind === 'extensions' || g.id === BASE.extensions ? 'extensions' : 'features'
    const items = g.items.filter((r) => known.has(r) && kindOf(r) === kind && !seen.has(r))
    items.forEach((r) => seen.add(r))
    return { ...g, kind, items }
  })
  const out: AppGroup[] = []
  for (const kind of KINDS) {
    const base = clean.find((g) => g.id === BASE[kind]) || { id: BASE[kind], title: '', kind, items: [] }
    base.items = [...base.items, ...(kind === 'features' ? pages : exts).filter((r) => !seen.has(r))]
    out.push({ ...base, title: '' }, ...clean.filter((g) => g.kind === kind && g.id !== BASE[kind]))
  }
  return out
}

/** Every app of the layout in its order. */
export const flat = (l: AppGroup[]) => l.flatMap((g) => g.items)

/** `l` with the apps of `order` (dragged in the sidebar) put in that order, in the slots they already hold. */
export function reslot(l: AppGroup[], order: string[]): AppGroup[] {
  const set = new Set(order)
  const queue = order.filter((r) => flat(l).includes(r))
  return l.map((g) => ({ ...g, items: g.items.map((r) => (set.has(r) && queue.length ? queue.shift()! : r)) }))
}

/** `l` with app `id` moved into group `group` (of its own section only), before `before` (null = at the end). */
export function moveApp(l: AppGroup[], id: string, group: string, before: string | null): AppGroup[] {
  const target = l.find((x) => x.id === group)
  if (!target || target.kind !== kindOf(id)) return l
  const out = l.map((g) => ({ ...g, items: g.items.filter((r) => r !== id) }))
  const g = out.find((x) => x.id === group)!
  const at = before ? g.items.indexOf(before) : -1
  g.items.splice(at < 0 ? g.items.length : at, 0, id)
  return out
}

/** `l` with sub-group `id` moved before sub-group `before` of the same section (null = last of the section). */
export function moveGroup(l: AppGroup[], id: string, before: string | null): AppGroup[] {
  const g = l.find((x) => x.id === id)
  const b = before ? l.find((x) => x.id === before) : null
  if (!g || id === before || g.id === BASE[g.kind] || (b && (b.kind !== g.kind || b.id === BASE[b.kind]))) return l
  const out = l.filter((x) => x.id !== id)
  let at = b ? out.indexOf(b) : out.map((x) => x.kind).lastIndexOf(g.kind) + 1
  if (at < 0) at = out.length
  out.splice(at, 0, g)
  return out
}

export const sameLayout = (a: AppGroup[], b: AppGroup[]) => JSON.stringify(a) === JSON.stringify(b)

/** A new group id, not used yet. */
export const newGroupId = (l: AppGroup[]) => {
  for (let i = 1; ; i++) if (!l.some((g) => g.id === `g${i}`)) return `g${i}`
}

/** The sub-group of each app placed in one (the sidebar shows its title above its first app); base groups have none. */
export function subGroups(l: AppGroup[] | undefined): Map<string, AppGroup> {
  const out = new Map<string, AppGroup>()
  for (const g of l || []) if (g.id !== BASE[g.kind]) for (const r of g.items) if (!out.has(r)) out.set(r, g)
  return out
}

/** The settings patch that flips the sidebar pin of a page (an opt-in page like Settings is in `added`, the others
 *  are in the sidebar unless in `hidden`); null while a save is in flight, so a quick second change cannot be
 *  overtaken by the first one when the requests land out of order. */
export function pinPatch(route: string, optIn: boolean, added: string[], hidden: string[], busy: boolean): Pick<Settings, 'sidebar_added' | 'sidebar_hidden'> | null {
  if (busy) return null
  if (optIn) return { sidebar_added: added.includes(route) ? added.filter((r) => r !== route) : [...added, route] }
  return { sidebar_hidden: hidden.includes(route) ? hidden.filter((r) => r !== route) : [...hidden, route] }
}

/** `next` (a layout built from the apps available now) with the apps of the `saved` layout it lacks (an extension still
 *  loading, switched off or in error) back in the place they held: in their group, after the app that preceded them,
 *  or in their section's base group when their group is gone. Saving `next` as is would drop them to the root. */
export function keepUnavailable(saved: AppGroup[] | undefined, next: AppGroup[]): AppGroup[] {
  const placed = new Set(flat(next))
  const out = next.map((g) => ({ ...g, items: [...g.items] }))
  for (const g of saved || [])
    g.items.forEach((r, i) => {
      if (placed.has(r)) return
      const own = out.find((x) => x.id === g.id && x.kind === kindOf(r))
      const target = own || out.find((x) => x.id === BASE[kindOf(r)])
      if (!target) return
      const prev = own ? g.items.slice(0, i).reverse().find((p) => target.items.includes(p)) : undefined
      target.items.splice(prev ? target.items.indexOf(prev) + 1 : own ? 0 : target.items.length, 0, r)
      placed.add(r)
    })
  return out
}

type ExtLike = { id: string; name: string; pinned?: boolean; pin_order?: number | null }

/** The extensions as the sidebar lists them: the pinned ones in their pin order, then the others by name. Apps not
 *  placed in the layout yet are added in this order, so the first layout saved keeps the order of the sidebar. */
export function sortExtensions<T extends ExtLike>(list: T[]): T[] {
  return [...list].sort(
    (a, b) => Number(!!b.pinned) - Number(!!a.pinned) || (a.pinned ? (a.pin_order ?? 1e9) - (b.pin_order ?? 1e9) : 0) || a.name.localeCompare(b.name),
  )
}

/** The pin order to write after the layout changed to `all` (null when the pins already follow it, so a change that
 *  has nothing to do with them, a new group for instance, does not rewrite it). */
export function pinsToSave(all: string[], exts: ExtLike[]): string[] | null {
  const pinned = sortExtensions(exts.filter((e) => e.pinned)).map((e) => e.id)
  const ids = all.filter((r) => r.startsWith('/x/')).map((r) => r.slice(3)).filter((id) => pinned.includes(id))
  return ids.length > 1 && ids.join('\n') !== pinned.filter((id) => ids.includes(id)).join('\n') ? ids : null
}

/** `full` with the pages of `order` (the ones shown, dragged in the sidebar) put in that order, in the slots they hold:
 *  the pages that are not shown keep theirs. */
export function slotOrder(full: string[], order: string[]): string[] {
  const set = new Set(order)
  const queue = order.filter((r) => full.includes(r))
  return full.map((r) => (set.has(r) && queue.length ? queue.shift()! : r))
}
