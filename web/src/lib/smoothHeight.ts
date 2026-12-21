// Smooth height: a block whose content grows or shrinks (a quote swapped for a longer one, a part folded away) moves
// to its new height instead of jumping. `outer` is the block, `inner` its content (natural height): a ResizeObserver
// sees the content change (after layout, before paint) and the block's height goes from the old value to the new
// one with the Web Animations API (no React state per frame). A change during the motion starts from the height
// reached. Width changes (a column resized) and prefers-reduced-motion follow at once. `outer` should clip its
// content (overflow hidden).
import * as React from 'react'
import { EASE_OUT, reducedMotion } from './presence'

export function useSmoothHeight(outer: React.RefObject<HTMLElement | null>, inner: React.RefObject<HTMLElement | null>, ms = 200) {
  React.useLayoutEffect(() => {
    const o = outer.current
    const i = inner.current
    if (!o || !i || typeof ResizeObserver === 'undefined') return
    let h = i.offsetHeight
    let w = i.offsetWidth
    let anim: Animation | null = null
    const ro = new ResizeObserver(() => {
      const nh = i.offsetHeight
      const nw = i.offsetWidth
      const wide = nw !== w
      w = nw
      if (nh === h) return
      const from = anim ? o.getBoundingClientRect().height : h
      h = nh
      anim?.cancel()
      anim = null
      if (wide || !o.animate || reducedMotion()) return
      const a = o.animate([{ height: `${from}px` }, { height: `${nh}px` }], { duration: ms, easing: EASE_OUT })
      anim = a
      a.onfinish = () => {
        if (anim === a) anim = null
      }
    })
    ro.observe(i)
    return () => {
      ro.disconnect()
      anim?.cancel()
    }
  }, [outer, inner, ms])
}
