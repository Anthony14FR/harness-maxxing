/** The line break the editor writes: the first \n or \r\n of the text, a lone \r only when there is nothing else (a log
 *  with a progress bar is not a file of \r), '' when it has none. */
export const eolOf = (text: string) => (/\r?\n/.exec(text) || /\r/.exec(text) || [''])[0]

/** More than one kind of line break (\n, \r\n, lone \r): saving an edit writes them all like eolOf. */
export const mixedEol = (text: string) => [/\r\n/, /(^|[^\r])\n/, /\r(?!\n)/].filter((r) => r.test(text)).length > 1
