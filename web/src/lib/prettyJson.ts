/** Indent JSON text without turning it into a JavaScript value (which rounds 19-digit ids, turns 10.00 into 10 and
 *  drops a repeated key). */
function indentText(s: string): string {
  let out = ''
  let depth = 0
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
      out += tok
      i = j - 1
    }
  }
  return out
}

export function prettyJson(s: string): string {
  try {
    JSON.parse(s) // only to know it is JSON: JSON.stringify of the value would drop a repeated key
  } catch {
    return s
  }
  return indentText(s)
}
