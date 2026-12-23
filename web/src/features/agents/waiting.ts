/** Whether this session itself waits for the owner: a request of its own, not the agent's other open ones (an old
 *  review request never holds back a later run). */
export const sessionWaits = (pending: { session: string }[], sid: string): boolean => pending.some((x) => x.session === sid)
