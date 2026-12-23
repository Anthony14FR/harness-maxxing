import type { Extension } from '@/lib/types'

/** Every page extension that is on and loads without an error, pinned or not (the palette finds them by name). */
export function activePages(list: Extension[] | undefined): { id: string; name: string; to: string }[] {
  return (list || [])
    .filter((e) => e.type === 'page' && e.enabled && !e.error)
    .map((e) => ({ id: e.id, name: e.name, to: `/x/${e.id}` }))
}
