// Pure rules of the hosting panels (HostingPanels.tsx, NewResource.tsx), kept apart so tests can run them.

/** The outcome of a backup-destination test: what was sent, or why it failed. */
export type RemoteTest = { key?: string; error?: unknown }

/** The tests of the backup destinations, by name: a late answer lands on the destination it was for, never on the one picked since. */
export function recordTest(tests: Record<string, RemoteTest | undefined>, name: string, result: RemoteTest | null): Record<string, RemoteTest | undefined> {
  const next = { ...tests }
  if (result) next[name] = result
  else delete next[name]
  return next
}

/** The destination of the backup copies is set, but its keys are not usable any more (it is not among the available ones). */
export const remoteGone = (remote: string | null | undefined, remotes: string[]): boolean => !!remote && !remotes.includes(remote)

/**
 * Let one start of a long action through: two clicks (or two Enter) can come before the page renders, and the second would
 * be refused as busy while the first job, the only one that counts, would lose its follow-up. `release` re-opens the gate
 * (the start failed, or the job was closed).
 */
export function startOnce(gate: { current: boolean }, start: (release: () => void) => void): boolean {
  if (gate.current) return false
  gate.current = true
  start(() => {
    gate.current = false
  })
  return true
}
