/** The choice an arrow key moves to in a radio group of `n` choices from the one at `i`, wrapping around
 *  (right and down: next; left and up: previous). `null` for any other key. */
export function radioStep(key: string, i: number, n: number): number | null {
  const d = key === 'ArrowRight' || key === 'ArrowDown' ? 1 : key === 'ArrowLeft' || key === 'ArrowUp' ? -1 : 0
  return d && n > 0 ? (i + d + n) % n : null
}
