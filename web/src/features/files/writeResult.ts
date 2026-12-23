import type { FileWriteResult } from '@/lib/types'

/** The answer of a file write counts only when the server confirms it and gives the new date (a page from a proxy, a
 *  body without JSON: nothing was written). */
export function writeConfirmed(r: unknown): r is FileWriteResult {
  const w = r as Partial<FileWriteResult> | null | undefined
  return !!w && typeof w === 'object' && w.ok === true && typeof w.mtime === 'number' && Number.isFinite(w.mtime)
}
