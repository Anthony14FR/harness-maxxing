// The parts of "Listen" (listen.tsx) that need no React, kept apart so that they can be tested on their own.

/** Japanese text has no voice (Piper's only one forbids commercial use): said before asking the server. A few
 *  kana in another language ("ramen (ラーメン)", "I like すし") do not make it Japanese: Japanese (kana and kanji)
 *  must be the main script, more than half of its letters, with at least one kana (kanji alone is Chinese). */
export function isJapanese(text: string): boolean {
  text = text.replace(/```[\s\S]*?(?:```|$)/g, '') // code blocks are not read (tts.py skips them too)
  const kana = text.match(/[぀-ヿ]/g)?.length ?? 0
  if (!kana) return false
  const han = text.match(/[㐀-鿿]/g)?.length ?? 0
  const letters = text.match(/\p{L}/gu)?.length ?? kana
  return (kana + han) / letters > 0.5
}

const SILENCE = 'data:audio/wav;base64,UklGRiwAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQgAAACAgICAgICAgA=='

/** The one audio element of a reading, made and started in the click: the browser lets it play the parts that come
 *  later, after the fetch, outside the click (a new Audio() then could be refused by the autoplay rules). */
export function unlockedAudio(): HTMLAudioElement {
  const a = new Audio(SILENCE)
  a.play().catch(() => {})
  return a
}

/** Plays `url` on `a` -> null once it ended (or the reading was stopped), else why it could not be played. */
export function play(a: HTMLAudioElement, url: string, signal: AbortSignal): Promise<string | null> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve(null)
    a.onended = () => resolve(null)
    a.onerror = () => resolve('error')
    signal.addEventListener('abort', () => resolve(null), { once: true })
    a.src = url
    a.play().catch((e: unknown) => resolve(String((e as Error)?.message || e || 'error')))
  })
}

/** How a reading ended: 'failed' = nothing could be heard, 'incomplete' = some parts were heard but not all of them
 *  (a part refused, a stream that ended early or without its end marker), 'ok' otherwise. A stop is never a problem,
 *  and a stream error was already said (`errored`). `parts` = how many parts the server announced. */
export function listenOutcome(s: { parts?: number; said: number; heard: number; done: boolean; stopped: boolean; errored: boolean }): 'ok' | 'failed' | 'incomplete' {
  if (s.stopped) return 'ok'
  if (s.said > 0 && s.heard === 0) return 'failed'
  if (s.errored || s.heard === 0) return 'ok'
  return s.heard < s.said || s.said < (s.parts ?? 0) || !s.done ? 'incomplete' : 'ok'
}
