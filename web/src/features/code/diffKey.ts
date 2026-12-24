/** A string that is the same for two fetches of a file's diff only when the diff is the same: a selection is a row
 *  index, so it is only worth keeping while this key stays what it was when the lines were picked. */
export function diffKey(hunks: { head: string; lines: { t: string; o: number | null; n: number | null; s: string }[] }[]): string {
  return JSON.stringify(hunks.map((h) => [h.head, h.lines.map((l) => [l.t, l.o, l.n, l.s])]))
}
