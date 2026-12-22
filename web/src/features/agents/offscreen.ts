// Avatars out of the window rest: one observer for all of them (50 agents = 100 faces) marks an SVG `data-off` while it is
// outside the window (+ a margin), and globals.css pauses its animations. A face in view keeps its animations.
let io: IntersectionObserver | null = null

const mark = (entries: { target: Element; isIntersecting: boolean }[]) => {
  for (const e of entries) {
    if (e.isIntersecting) e.target.removeAttribute('data-off')
    else e.target.setAttribute('data-off', '')
  }
}

/** Ref callback of an animated avatar: watches it until it goes (React 19 calls the returned function). */
export function pauseOffscreen(el: Element | null) {
  if (!el || typeof IntersectionObserver === 'undefined') return
  io ??= new IntersectionObserver(mark, { rootMargin: '100px' })
  io.observe(el)
  return () => {
    io?.unobserve(el)
    el.removeAttribute('data-off')
  }
}
