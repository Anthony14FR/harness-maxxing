/** No result after this long: the update is shown as stopped, with its button again. */
export const UPDATE_TIMEOUT_MS = 15 * 60_000

/** Milliseconds left before the restart watch gives up (0: now), whatever the server answers meanwhile. */
export function restartTimeLeft(startedAt: number, now: number): number {
  return Math.min(UPDATE_TIMEOUT_MS, Math.max(0, startedAt + UPDATE_TIMEOUT_MS - now))
}
