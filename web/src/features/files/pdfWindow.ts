/** A long PDF mounts only the pages around the one read (WINDOW on each side); the others are one empty block above
 *  and one below, as tall as their pages (first page's shape): 50 000 pages no longer make 50 000 boxes. */
const MANY = 200
const WINDOW = 30

/** The pages mounted for `page` of `pages`: [first, last] (1-based). */
export function pageWindow(page: number, pages: number): [number, number] {
  if (pages <= MANY) return [1, pages]
  const first = Math.max(1, Math.min(page - WINDOW, pages - 2 * WINDOW))
  return [first, Math.min(pages, first + 2 * WINDOW)]
}

/** The page crossing `mid` (a scroll offset), from the boxes of the pages mounted ({ n, top, bottom } in the same
 *  offsets): pages differ in height (portrait and landscape). `null` when `mid` is above, below or inside the
 *  empty blocks that stand for the pages not mounted: the caller then estimates from the first page's shape. */
export function pageAtMiddle(boxes: { n: number; top: number; bottom: number }[], mid: number): number | null {
  let hit: number | null = null
  for (const b of boxes) if (b.top <= mid) hit = b.n
  const last = boxes[boxes.length - 1]
  if (hit === null || !last || mid >= last.bottom) return null
  const at = boxes.find((b) => b.n === hit)!
  // between the box and the next mounted one: a gap of a few pixels, or the block of pages not mounted
  const next = boxes[boxes.indexOf(at) + 1]
  return mid < at.bottom || !next || next.n === at.n + 1 ? hit : null
}

/** The most the pages not mounted may stand for (px): browsers cap an element's height (Chromium ~33.5 M, Firefox
 *  ~17.8 M), and a page past the cap was laid out where nothing could be scrolled to. */
export const MAX_SPACER = 10_000_000

/** The share of their real height that the pages not mounted keep (1 = all of it, the case of any ordinary file):
 *  `unit` is a page's height plus the gap, `pages` the count. */
export function spacerScale(pages: number, unit: number): number {
  const total = pages * unit
  return total > MAX_SPACER ? MAX_SPACER / total : 1
}

/** The page at `mid` when `mid` is in a block of pages not mounted (`pageAtMiddle` gave null) and those blocks are
 *  scaled: `unit` is what one page of them stands for (scale included). The block above ends where the first box
 *  starts, the one below starts where the last box ends. */
export function pageInSpacer(boxes: { n: number; top: number; bottom: number }[], mid: number, unit: number, pages: number): number {
  const first = boxes[0]
  const last = boxes[boxes.length - 1]
  const at = !first || !last ? Math.floor(mid / unit) + 1 : mid < first.top ? first.n - Math.ceil((first.top - mid) / unit) : last.n + 1 + Math.floor((mid - last.bottom) / unit)
  return Math.min(pages, Math.max(1, at))
}
