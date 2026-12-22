/** Family aliases follow resolved versions; pinned model ids still compare exactly. */
export function matchesModel(real: string, chosen: string): boolean {
  return real === chosen || (['sonnet', 'opus', 'haiku'].includes(chosen) && real.startsWith(`claude-${chosen}-`))
}

/** While idle the selector names the next model. Keep the resolved version of a matching family alias. */
export function displayedModel(next: string, real: string | null | undefined, running: boolean): string {
  return real && (running || !next || matchesModel(real, next)) ? real : next
}
