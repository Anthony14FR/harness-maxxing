import * as React from 'react'

/** A value of the vault on screen (`shown`) is hidden again after 30 s, or at once when the tab is left. `hide` must be
 *  stable (useCallback, a state setter). */
export function useHideSecret(shown: boolean, hide: () => void): void {
  React.useEffect(() => {
    if (!shown) return
    const id = setTimeout(hide, 30_000)
    const onLeave = () => document.hidden && hide()
    document.addEventListener('visibilitychange', onLeave)
    return () => {
      clearTimeout(id)
      document.removeEventListener('visibilitychange', onLeave)
    }
  }, [shown, hide])
}
