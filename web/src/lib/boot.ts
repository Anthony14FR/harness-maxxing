// App boot: start the API calls of the first screen while the JS still downloads and runs.
// Without this they only start after the first React render (the hooks' effects), i.e. once every chunk is there,
// parsed and rendered once. Same query keys and fetchers as the hooks (they find the data in the cache), so this
// changes when the requests start, not what is shown. Only for a signed-in user (the early auth check of
// index.html says so); a login / setup / onboarding screen prefetches nothing.
import type { QueryClient } from '@tanstack/react-query'
import { prefetchPageData, prefetchShell } from '@/pages/pageData'
import { qk } from '@/lib/queries/keys'
import type { AuthState } from '@/lib/types'

export function bootPrefetch(qc: QueryClient) {
  const early = window.__mxAuth // read, not consumed (fetchAuthState takes it)
  if (!early) return
  void early.then((auth) => {
    if (!signedIn(auth)) return
    const { pathname, search } = window.location
    if (pathname === '/login' || pathname === '/setup' || pathname === '/welcome') return
    prefetchShell(qc)
    prefetchPageData(qc, pathname, search)
  })
}

const signedIn = (auth: AuthState | null | undefined) => !!auth?.authenticated && !auth.setup_required && !!auth.onboarding_completed

/** The router's loader: starts the page's requests once the session is confirmed (the auth state is in the cache).
 * Before that bootPrefetch is in charge of the first reads: a loader that ran at once sent them all with an expired session. */
export function prefetchWhenSignedIn(qc: QueryClient, pathname: string, search: string) {
  if (signedIn(qc.getQueryData<AuthState>(qk.authState))) prefetchPageData(qc, pathname, search)
}
