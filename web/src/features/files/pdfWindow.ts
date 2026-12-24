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
