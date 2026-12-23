/** Results of the palette's search that may be shown for the text now in the field: the search answers for `dq`, the
 *  text 200 ms ago; while the field moved on, those results (and their counts) are stale and must not be listed or
 *  opened with Enter. */
export function settled(dq: string, q: string): boolean {
  return dq === q.trim()
}

/** cmdk's "nothing found" row counts only the items it filters: the sessions and the search results are mounted
 *  by force (their own match), so the row may show only when neither list has a line. */
export function showEmpty(sessions: number, searchGroups: number): boolean {
  return sessions === 0 && searchGroups === 0
}
