/** Letters that do not break into a base letter and an accent: written with plain letters, not lost. */
const PLAIN: Record<string, string> = { œ: 'oe', æ: 'ae', ß: 'ss', ø: 'o', ł: 'l', đ: 'd', ð: 'd', þ: 'th' }

/** Label → API slug: `^[a-z0-9][a-z0-9-]{0,47}$` (see API.md Workspace). */
export function slugify(label: string): string {
  return label
    .toLowerCase()
    .replace(/[œæßøłđðþ]/g, (c) => PLAIN[c])
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
    .replace(/-+$/g, '')
}
