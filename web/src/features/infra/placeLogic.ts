// Which places a resource belongs to: pure rules, no runtime import (run as they are by server/tests/test_web_logic.py).
import type { InfraResource } from '@/lib/types'

type Placed = Pick<InfraResource, 'kind' | 'location' | 'provider' | 'details' | 'links'>

/** Every place a resource belongs to: a domain where it is bought, where its DNS is and where it and its www point. */
export function placesOf(r: Placed, byId: Map<string, Placed>): string[] {
  if (r.kind !== 'domain') return [r.location]
  const d = r.details
  const linked = r.links.map((id) => byId.get(id)).filter((x) => x && x.kind !== 'domain').map((x) => x!.location)
  // "server": one of the user's servers, already in `linked` when it is known
  const hosts = [d.hosted_by, d.www_hosted_by].filter((x) => x !== 'server')
  return [...new Set([r.location, d.registrar, d.dns, ...hosts, ...linked].filter((x): x is string => !!x))]
}
