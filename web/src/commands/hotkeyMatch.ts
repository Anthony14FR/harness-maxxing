// One step of a useHotkey combo against a key event. Kept apart from React so it can be tested on its own.

type KeyLike = Pick<KeyboardEvent, 'key' | 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey'> & { getModifierState?: (k: string) => boolean }

export function matchStep(e: KeyLike, step: string): boolean {
  // '+' itself (zoom in): typed with Shift on most layouts, and not a separator here.
  if (step === '+') return e.key === '+' && !e.metaKey && !e.ctrlKey && !e.altKey
  const parts = step.split('+')
  const key = parts.pop()!
  const mod = parts.includes('mod')
  const shift = parts.includes('shift')
  const alt = parts.includes('alt')
  const isMod = e.metaKey || e.ctrlKey
  if (mod !== isMod) return false
  const k = e.key.toLowerCase()
  // A symbol ('\\', '?', '/'...) is typed with AltGr, Option or Shift on many layouts (\\ is AltGr+8 on
  // AZERTY, AltGr+ß on QWERTZ, Shift+Option+/ on a French Mac): the character itself is the proof, so
  // Alt and Shift are not compared for it unless the combo asks for them.
  // On Windows AltGr alone reports Ctrl+Alt: the symbol is then text to type, never the shortcut. Elsewhere AltGr sets
  // neither, so Ctrl+AltGr+8 stays Ctrl+\.
  if (key.length === 1 && !/[a-z0-9]/.test(key) && !alt && !shift) return k === key && !(e.ctrlKey && e.altKey && e.getModifierState?.('AltGraph'))
  if (alt !== e.altKey) return false
  if (shift !== e.shiftKey) return false
  return k === key
}

/** The state of one combo ('g s'): which step it waits for. A key another shortcut already took (defaultPrevented)
 *  drops the step, and a key that breaks the sequence still counts as its first step ('g s g f'). */
export function hotkeySeq(steps: string[]) {
  let idx = 0
  return {
    /** 'fire' = the combo is complete, 'step' = waiting for the next key, 'none' */
    press(e: KeyLike & { defaultPrevented?: boolean }): 'fire' | 'step' | 'none' {
      if (e.defaultPrevented) { idx = 0; return 'none' }
      if (!matchStep(e, steps[idx])) {
        if (idx === 0 || !matchStep(e, steps[0])) { idx = 0; return 'none' }
        idx = 0
      }
      if (idx === steps.length - 1) { idx = 0; return 'fire' }
      idx++
      return 'step'
    },
    reset() { idx = 0 },
    /** the key is the last step of a combo that is waiting for it (held-down repeat of a toggle) */
    atLast(e: KeyLike) { return idx === steps.length - 1 && matchStep(e, steps[idx]) },
  }
}
