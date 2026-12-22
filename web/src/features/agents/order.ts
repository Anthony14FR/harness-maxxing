// The order of projects and agents on the Agents page (pure: layout.tsx and its test use it).
import type { Agent, AgentsLayout } from '@/lib/types'

/** Place of each name in a hand-picked order (the first one when it is listed twice): one pass, then O(1) lookups. */
const places = (list: string[] | undefined) => {
  const m = new Map<string, number>()
  if (Array.isArray(list)) list.forEach((x, i) => m.has(x) || m.set(x, i))
  return (x: string) => m.get(x) ?? 1e9 // not listed = after every listed one
}
/** `o[k]` when `o` has it: a project named "constructor" must not read Object.prototype.constructor. */
export const own = <T>(o: Record<string, T>, k: string): T | undefined => (Object.hasOwn(o, k) ? o[k] : undefined)
/** The default order of agents inside a project: by topic, then name. */
const ORDER = new Intl.Collator()
export const byTopicName = (x: Agent, y: Agent) => ORDER.compare(x.topic, y.topic) || ORDER.compare(x.display_name, y.display_name)

export function sortProjects(lay: AgentsLayout, wsOrder: string[], ps: string[]): string[] {
  const hand = places(lay.projects)
  const ws = places(wsOrder)
  return [...ps].sort((x, y) => hand(x) - hand(y) || ws(x) - ws(y) || x.localeCompare(y))
}

export function sortAgents(lay: AgentsLayout, p: string, list: Agent[]): Agent[] {
  const hand = places(own(lay.agents, p))
  return [...list].sort((x, y) => hand(x.path) - hand(y.path) || byTopicName(x, y))
}

/** `agents` grouped by project, projects and agents in the layout order. */
export function groupAgents(lay: AgentsLayout, wsOrder: string[], agents: Agent[]): { project: string; agents: Agent[] }[] {
  const m = new Map<string, Agent[]>()
  for (const a of agents) {
    const list = m.get(a.project)
    if (list) list.push(a)
    else m.set(a.project, [a])
  }
  return sortProjects(lay, wsOrder, [...m.keys()]).map((p) => ({ project: p, agents: sortAgents(lay, p, m.get(p)!) }))
}
