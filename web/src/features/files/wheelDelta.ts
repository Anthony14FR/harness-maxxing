/** A wheel event's vertical distance in pixels: Firefox sends lines (deltaMode 1, about 3 per notch) or pages (2)
 *  with Ctrl + wheel, where a trackpad pinch sends small pixel deltas (mode 0). */
export function wheelPixels(deltaY: number, deltaMode: number): number {
  return deltaY * (deltaMode === 1 ? 16 : deltaMode === 2 ? 100 : 1)
}
