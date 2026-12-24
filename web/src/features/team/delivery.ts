/** Whether a message is drawn as a text bubble (the place of its delivery marks); a file alone, a poll and a summary have none. */
export function textBubble(m: { deleted?: boolean; kind?: string; text?: string }): boolean {
  return !m.deleted && m.kind !== 'summary' && m.kind !== 'poll' && !!m.text
}
