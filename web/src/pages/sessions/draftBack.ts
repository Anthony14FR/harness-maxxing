/** What a draft (text + uploaded files) becomes when messages come back into it while its composer is not on screen
 *  (another page opened meanwhile), and when such a return is undone. Pure: store.ts reads and writes the draft. */
export type BackAtt = { path: string; name: string; size: number }

/** The messages put back in front of the draft's text; the files they carry added once (already attached = kept). */
export function draftWith(text: string, atts: BackAtt[], back: { text: string; attachments: string[] }): { text: string; atts: BackAtt[]; added: string[] } {
  const added = back.attachments.filter((p, i) => !atts.some((x) => x.path === p) && back.attachments.indexOf(p) === i)
  return {
    text: back.text ? [back.text, text.trim()].filter(Boolean).join('\n\n') : text,
    atts: [...atts, ...added.map((p) => ({ path: p, name: p.split('/').pop() || p, size: 0 }))],
    added,
  }
}

/** Undo a return: only the files it added leave (a file the draft already had stays attached). */
export function draftWithout(atts: BackAtt[], added: string[]): BackAtt[] {
  return atts.filter((x) => !added.includes(x.path))
}
