/** Indent JSON text without turning its numbers into JavaScript numbers (which round 19-digit ids, turn 10.00
 *  into 10). Returns the text as is when it is not JSON. */
function indentText(s: string): { text: string; lossy: boolean } {
  let out = ''
  let depth = 0
  let lossy = false
  const nl = () => '\n' + '  '.repeat(depth)
  for (let i = 0; i < s.length; i++) {
    const c = s[i]
    if (c === '"') {
      let j = i + 1
      while (s[j] !== '"') j += s[j] === '\\' ? 2 : 1
      out += s.slice(i, j + 1)
      i = j
    } else if (c === '{' || c === '[') {
      let j = i + 1
      while (/\s/.test(s[j])) j++
      if (s[j] === (c === '{' ? '}' : ']')) {
        out += c + s[j]
        i = j
      } else {
        depth++
        out += c + nl()
      }
    } else if (c === '}' || c === ']') {
      depth--
      out += nl() + c
    } else if (c === ',') {
      out += ',' + nl()
    } else if (c === ':') {
      out += ': '
    } else if (/\s/.test(c)) {
      continue
    } else {
      let j = i
      while (j < s.length && !/[\s,:\]}]/.test(s[j])) j++
      const tok = s.slice(i, j)
      if (/^-?\d/.test(tok) && String(Number(tok)) !== tok) lossy = true
      out += tok
      i = j - 1
    }
  }
  return { text: out, lossy }
}

export function prettyJson(s: string): string {
  let parsed: unknown
  try {
    parsed = JSON.parse(s)
  } catch {
    return s
  }
  const { text, lossy } = indentText(s)
  return lossy ? text : JSON.stringify(parsed, null, 2)
}
