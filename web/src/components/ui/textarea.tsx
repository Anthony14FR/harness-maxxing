import * as React from 'react'
import { cn } from '@/lib/utils'
import { EASE_OUT, reducedMotion } from '@/lib/presence'
import { inputBase } from './input'

type Props = React.ComponentProps<'textarea'> & {
  /** Grow with content between minRows and maxRows (default true). */
  autosize?: boolean
  minRows?: number
  maxRows?: number
  /** Autosize moves to the new height (160 ms) instead of jumping a line at a time (nothing under reduced motion). */
  smooth?: boolean
}

export function Textarea({ className, autosize = true, minRows = 3, maxRows = 16, smooth = false, onChange, style, ref, ...props }: Props) {
  const inner = React.useRef<HTMLTextAreaElement | null>(null)
  const setRef = (el: HTMLTextAreaElement | null) => {
    inner.current = el
    if (typeof ref === 'function') ref(el)
    else if (ref) (ref as React.RefObject<HTMLTextAreaElement | null>).current = el
  }
  // smooth: the height last set, the motion towards it (and its target, its start), whether the last resize was smooth
  // (the quotes card closing turns `smooth` off in the same render that gives the box back its message: it still glides)
  const set = React.useRef<number | null>(null)
  const anim = React.useRef<{ a: Animation; to: number; at: number } | null>(null)
  const wasSmooth = React.useRef(smooth)
  React.useEffect(() => () => anim.current?.a.cancel(), [])
  const resize = React.useCallback(() => {
    const el = inner.current
    if (!el || !autosize) return
    const glides = smooth || wasSmooth.current
    wasSmooth.current = smooth
    // where it stands now, as drawn (mid-motion, or held by a CSS max-height); the motion stops so the measure below
    // sees the real box. Read only when it glides: a resize of every open composer must not force a layout each.
    const from = glides && set.current != null ? el.getBoundingClientRect().height : null
    const running = anim.current
    running?.a.cancel()
    anim.current = null
    const glide = (h: number) => {
      set.current = h
      if (from == null || Math.abs(from - h) < 1 || !el.animate || reducedMotion()) return
      // a key typed mid-motion towards the same height: the motion goes on for the time it had left (not 160 ms again)
      const left = running && running.to === h ? Math.max(40, 160 - (performance.now() - running.at)) : 160
      const a = el.animate([{ height: `${from}px` }, { height: `${h}px` }], { duration: left, easing: EASE_OUT })
      const at = running && running.to === h ? running.at : performance.now()
      anim.current = { a, to: h, at }
      a.onfinish = () => {
        if (anim.current?.a === a) anim.current = null
      }
    }
    const cs = getComputedStyle(el)
    const line = parseFloat(cs.lineHeight) || 20
    const pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) + parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth)
    // Empty: its height is known without measuring. Measuring (height auto, then scrollHeight) forces a layout of
    // the whole page, and a layout change of the sessions strip runs this for every open composer at once.
    if (!el.value) {
      el.style.height = `${minRows * line + pad}px`
      el.style.overflowY = 'hidden'
      glide(minRows * line + pad)
      return
    }
    // Measuring collapses the box for an instant: its parent keeps its height meanwhile, or everything around moves
    // (a conversation above it is clamped up and lets go of the bottom: the last message slips under a full box).
    const box = el.parentElement
    if (box) box.style.minHeight = `${box.offsetHeight}px`
    el.style.height = 'auto'
    const h = Math.min(Math.max(el.scrollHeight, minRows * line + pad), maxRows * line + pad)
    el.style.height = `${h}px`
    if (box) box.style.minHeight = ''
    el.style.overflowY = el.scrollHeight > h ? 'auto' : 'hidden'
    glide(h)
  }, [autosize, minRows, maxRows, smooth])
  React.useLayoutEffect(resize, [resize, props.value])
  // Narrower (a column shrinks, the window resizes): the same text takes more lines - measured again on a width change
  // only (its own height changes come from resize itself)
  React.useEffect(() => {
    const el = inner.current
    if (!el || !autosize || typeof ResizeObserver === 'undefined') return
    let width = el.clientWidth
    const ro = new ResizeObserver(() => {
      if (el.clientWidth === width) return
      width = el.clientWidth
      if (el.value) resize()
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [autosize, resize])
  return (
    <textarea
      ref={setRef}
      rows={minRows}
      className={cn(inputBase, 'block resize-none py-2 leading-relaxed', className)}
      style={style}
      onChange={(e) => {
        onChange?.(e)
        // controlled: the layout effect on `value` resizes once - not here a second time (5 layouts per key)
        if (props.value === undefined) resize()
      }}
      {...props}
    />
  )
}
