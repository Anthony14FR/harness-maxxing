/** What the name field of a server sends: the trimmed label when it is new (not the shown name, not the one already
 * sent: Enter then leaving the field is one request), else null. `sent` is cleared by the caller when a send fails. */
export function labelToSend(label: string, shown: string, sent: string | null): string | null {
  const v = label.trim()
  return v && v !== shown && v !== sent ? v : null
}

/** The label to show when the server's name changes: its name, unless the user typed something else since `sent` left, or
 * this is the answer to an older send than `sent` (neither must erase what is in the field now). */
export function labelAfterAnswer(label: string, name: string, sent: string | null): string {
  return sent !== null && (name !== sent || label.trim() !== sent) ? label : name
}
