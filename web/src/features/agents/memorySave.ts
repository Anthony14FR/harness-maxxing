/** After the memory file was written with `sent`: the editor closes, unless more was typed meanwhile. That text stays,
 *  and the next save is checked against the time of this write (not the older one, which would now get a 409). */
export function afterMemorySave(sent: string, typed: string, mtime: number | undefined): { edit: string | null; mtime?: number } {
  return typed === sent ? { edit: null } : { edit: typed, mtime }
}
