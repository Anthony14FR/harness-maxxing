// Which places a resource belongs to: pure rules, no runtime import (run as they are by server/tests/test_web_logic.py).
import type { InfraResource } from '@/lib/types'

type Placed = Pick<InfraResource, 'kind' | 'location' | 'provider' | 'details' | 'links'>

/** The key of a server among the places (?at=): "local" is this server; the others carry "server:", so one named like a
 *  provider ("cloudflare") or a word of this page ("other", "none") is never taken for it. */
export const serverKey = (name: string) => (name === 'local' ? name : `server:${name}`)
/** The server of a place key, null for an account or a category. */
export const serverOf = (key: string): string | null => (key.startsWith('server:') ? key.slice(7) : null)
/** A resource that runs on this server or another one (a Worker of the account "cloudflare" does not run on a server of that name). */
export const isOn = (r: Placed, server: string) => r.provider === 'server' && r.location === server
/** The place key of what is not a domain. */
export const placeKey = (r: Placed) => (r.provider === 'server' ? serverKey(r.location) : r.location)

/** Every place a resource belongs to: a domain where it is bought, where its DNS is and where it and its www point. */
export function placesOf(r: Placed, byId: Map<string, Placed>): string[] {
  if (r.kind !== 'domain') return [placeKey(r)]
  const d = r.details
  const linked = r.links.map((id) => byId.get(id)).filter((x) => x && x.kind !== 'domain').map((x) => placeKey(x!))
  // "server": one of the user's servers, already in `linked` when it is known
  const hosts = [d.hosted_by, d.www_hosted_by].filter((x) => x !== 'server')
  return [...new Set([r.location, d.registrar, d.dns, ...hosts, ...linked].filter((x): x is string => !!x))]
}

/** Whether a domain of the E-mail tab belongs to a place ("local": this server, "cloudflare", "hostinger"): one of its
 *  addresses goes through it, or the place answers for the domain (its `sources`), also before it has any address. */
export const mailAt = (domain: string, sources: string[], routes: { domain: string; via: string }[], at: string) => {
  const via = at === 'local' ? 'server' : at
  return sources.includes(via) || routes.some((r) => r.domain === domain && r.via === via)
}

/** The project filter of a list whose resources are in `projects`: the one applied, and whether its field shows. A filter
 *  at work always shows, also when the place now open has a single project: it can hide a resource that is down. */
export function projectFilter(projects: string[], picked: string): { project: string | null; field: boolean } {
  const project = projects.includes(picked) ? picked : null
  return { project, field: projects.length > 1 || project !== null }
}
