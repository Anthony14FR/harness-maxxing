/** The ups and downs of one event stream (sse.ts): after at least one failure, the next open must catch up on what
 *  the server did not replay - also when the stream never opened before (every slot busy at the first try). */
export function streamLink() {
  let attempt = 0
  let lostAt = 0 // when the stream was first lost since the last open (0 = not lost)
  return {
    /** An open stream failed; returns the number of failures in a row. */
    failed(now: number) {
      if (!lostAt) lostAt = now
      return ++attempt
    },
    /** The stream opened; returns how long it was down in ms (0 when unknown) after a failure, or null for a clean first open. */
    opened(now: number) {
      const down = attempt > 0 ? (lostAt ? now - lostAt : 0) : null
      attempt = 0
      lostAt = 0
      return down
    },
    get attempt() {
      return attempt
    },
  }
}
