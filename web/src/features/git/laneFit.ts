// Width of the graph's lanes. `width` lanes are drawn in a list `boxW` px wide: they get at most `share` of it, each
// between `min` and `max` px apart. When even `min` px per lane is too wide (dozens of branches on a phone), the lanes
// beyond the last visible column are folded into it (dots and links stack there) instead of pushing the text away.
export function laneFit(width: number, boxW: number, max: number, min: number, share: number, pad: number): { lane: number; cols: number } {
  if (!(width > 1 && boxW)) return { lane: max, cols: width }
  const room = boxW * share - pad * 2
  const lane = Math.max(min, Math.min(max, Math.floor(room / (width - 1))))
  return { lane, cols: Math.min(width, Math.max(2, Math.floor(room / lane) + 1)) }
}
