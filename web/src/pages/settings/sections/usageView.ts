// Small pure rules of the Usage section (kept apart from the components so a test can run them in Node).

/** The values a filter offers: none while the facets on screen still belong to the previous mode (a choice made
 *  among them would stay active without being one of the new mode's options); only the current choice is kept. */
export function facetValues(values: string[] | undefined, stale: boolean, selected = ''): string[] {
  return stale ? (selected ? [selected] : []) : values || []
}

/** The plan cards to draw: the last reading stays when a refresh fails (stale = it did not answer just now). */
export function plansShown<P>(q: { data?: { plans: P[] } | undefined; isError: boolean }): { plans: P[]; stale: boolean } {
  const plans = q.data?.plans || []
  return { plans, stale: q.isError && plans.length > 0 }
}
