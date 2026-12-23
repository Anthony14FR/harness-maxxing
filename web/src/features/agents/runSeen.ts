/** What opening a run marks as read: nothing until the session is known to belong to the agent (a moved session's
 *  old link leaves the page, and must not clear the alerts of the agent it used to belong to). */
export function runSeenRequest(sessionPath: string | undefined, path: string, unread: number, errs: number): { path: string; errors: boolean } | null {
  if (sessionPath !== path || (unread <= 0 && errs <= 0)) return null
  return { path, errors: errs > 0 }
}
