// Horizontal scroll offset that brings an item fully into a scrolling row, moving the row as little as possible and
// keeping `margin` px of the neighbours visible. All values are in the same unit (px): `left` / `right` are the
// item's edges relative to the row's visible left edge, `width` is the row's visible width.
export function scrollToShow(scrollLeft: number, width: number, left: number, right: number, margin = 8): number {
  if (right - left + 2 * margin >= width) return scrollLeft + left - margin
  if (left < margin) return scrollLeft + left - margin
  if (right > width - margin) return scrollLeft + right - width + margin
  return scrollLeft
}
