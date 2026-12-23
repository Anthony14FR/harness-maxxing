/** Results of the palette's search that may be shown for the text now in the field: the search answers for `dq`, the
 *  text 200 ms ago; while the field moved on, those results (and their counts) are stale and must not be listed or
 *  opened with Enter. */
export function settled(dq: string, q: string): boolean {
  return dq === q.trim()
}
