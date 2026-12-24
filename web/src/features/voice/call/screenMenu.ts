/** What the screen menu of a call offers: the devices that are available now, and the shared one even when it is
 *  not on that list any more (it went offline: its sharing still tries to resume, so "Stop sharing" stays there). */
export function screenMenu<D extends { id: string }>(live: D[] | undefined, shared: { id: string } | null): { show: boolean; devices: D[] } {
  const devices = live ?? []
  return { show: devices.length > 0 || !!shared, devices }
}
