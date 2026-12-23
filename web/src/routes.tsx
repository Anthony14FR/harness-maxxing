// THE route table. To add a page:
//   1. create src/pages/<name>/index.tsx with `export default function XxxPage()` rendering <Page …>
//   2. add an entry below with `lazy: page(() => import('./pages/<name>'))` (code-split chunk); add the dictionary
//      groups it shows (i18n/groups.ts) as a 2nd argument, listed in pages/routeGroups.ts:
//      `page(() => import('./pages/tasks'), ROUTE_GROUPS.tasks)` (pages/prefetch.ts warms the same list)
//   3. if it belongs in the primary nav, add it to components/shell/nav.ts (sidebar, tab bar, palette, g-shortcut)
// Feature pages own their sub-paths (`sessions/*`): use nested <Routes> inside the page or add `children` here.
import * as React from 'react'
import { createBrowserRouter, Navigate, useLocation, type RouteObject } from 'react-router'
import type { QueryClient } from '@tanstack/react-query'
import { AppShell } from '@/components/shell/AppShell'
import { RouteError, NotFound } from '@/components/shell/RouteError'
import { Root, AuthLayoutFallback } from '@/pages/Root'
import { prefetchWhenSignedIn } from '@/lib/boot'
import { withGroups } from '@/i18n'
import type { Group } from '@/i18n/groups'
import { ROUTE_GROUPS } from '@/pages/routeGroups'

type PageModule = { default: React.ComponentType }
const page = (load: () => Promise<PageModule>, groups: readonly Group[] = []) => async () => ({ Component: (await withGroups(groups, load)()).default })

let client: QueryClient | null = null

const routes: RouteObject[] = [
  {
    Component: Root,
    errorElement: <RouteError />,
    HydrateFallback: AuthLayoutFallback,
    children: [
      { path: 'setup', lazy: page(() => import('./pages/auth/Setup'), ROUTE_GROUPS.auth) },
      { path: 'login', lazy: page(() => import('./pages/auth/Login'), ROUTE_GROUPS.auth) },
      { path: 'welcome', lazy: page(() => import('./pages/onboarding'), ROUTE_GROUPS.welcome) },
      {
        Component: AppShell,
        errorElement: <RouteError />,
        // Starts the page's requests with its chunk download (not after it), once the session is confirmed: see pages/pageData.ts.
        loader: ({ request }) => {
          const url = new URL(request.url)
          if (client) prefetchWhenSignedIn(client, url.pathname, url.search)
          return null
        },
        // Again on a page change, or on a new file path (other query changes are the page's own business).
        shouldRevalidate: ({ currentUrl, nextUrl }) =>
          currentUrl.pathname !== nextUrl.pathname || (nextUrl.pathname === '/files' && currentUrl.search !== nextUrl.search),
        children: [
          { index: true, lazy: page(() => import('./pages/dashboard')) },
          // Feature pages — implemented in src/pages/<name>/index.tsx
          { path: 'jarvis', lazy: page(() => import('./pages/jarvis'), ROUTE_GROUPS.jarvis) },
          { path: 'sessions/*', lazy: page(() => import('./pages/sessions'), ROUTE_GROUPS.sessions) },
          { path: 'files/*', lazy: page(() => import('./pages/files'), ROUTE_GROUPS.files) },
          { path: 'tasks/*', lazy: page(() => import('./pages/tasks'), ROUTE_GROUPS.tasks) },
          // Crons moved into Settings (links in old notifications, Telegram reports and bookmarks keep working)
          { path: 'crons/*', Component: CronsMoved },
          { path: 'feed', lazy: page(() => import('./pages/feed'), ROUTE_GROUPS.feed) },
          // Optional feature pages (Settings -> Features)
          { path: 'git', lazy: page(() => import('./features/git/GitPage'), ROUTE_GROUPS.git) },
          { path: 'agents/*', lazy: page(() => import('./features/agents/AgentsLayout'), ROUTE_GROUPS.agents) },
          { path: 'team', lazy: page(() => import('./features/team/TeamPage'), ROUTE_GROUPS.team) },
          { path: 'infra', lazy: page(() => import('./features/infra/InfraPage'), ROUTE_GROUPS.infra) },
          { path: 'mail/server', lazy: page(() => import('./features/mail/server/MailServerPage'), ROUTE_GROUPS.mail) },
          { path: 'mail', lazy: page(() => import('./features/mail/MailPage'), ROUTE_GROUPS.mail) },
          { path: 'accounts', lazy: page(() => import('./features/accounts/AccountsPage'), ROUTE_GROUPS.accounts) },
          { path: 'local-models', lazy: page(() => import('./features/localModels/LocalModelsPage'), ROUTE_GROUPS.localModels) },
          { path: 'browser', element: <BrowserMoved /> },
          // Settings & docs
          { path: 'settings/:section?', lazy: page(() => import('./pages/settings'), ROUTE_GROUPS.settings) },
          { path: 'docs', lazy: page(() => import('./pages/docs')) },
          { path: 'docs/:slug', lazy: page(() => import('./pages/docs')) },
          // Extension pages: /x/<id> loads /ext/<id>/page.js
          // the old Extensions page: the pinned ones are in the sidebar's Extensions folder, the rest in Settings -> Pages
          { path: 'x', element: <Navigate to="/settings/pages" replace /> },
          { path: 'x/:id/*', lazy: page(() => import('./pages/ext')) },
          { path: '*', Component: NotFound },
        ],
      },
    ],
  },
]

/** /browser?… (before the Browser moved into Settings) -> /settings/browser?… (notifications, links of before). */
function BrowserMoved() {
  const { search } = useLocation()
  return <Navigate to={`/settings/browser${search}`} replace />
}

/** /crons?job=<id> (before Crons moved into Settings) -> /settings/crons?job=<id>. */
function CronsMoved() {
  const { search } = useLocation()
  return <Navigate to={`/settings/crons${search}`} replace />
}

/** The pages of the app shell (the children of the AppShell route above), as plain routes: what a window of the
 *  Windows layout renders at its own address (features/desktop/Desktop.tsx, `useRoutes(pageRoutes, location)`).
 *  Derived from the table, so a page added there is a window too; its chunk comes through React.lazy. */
export const pageRoutes: RouteObject[] = (routes[0].children!.find((r) => r.Component === AppShell)!.children || []).map((r) => {
  if (!r.lazy) return r
  const load = r.lazy as () => Promise<{ Component: React.ComponentType }>
  const Component = React.lazy(async () => ({ default: (await load()).Component }))
  return r.index ? { index: true, Component } : { path: r.path, Component }
})

export function createAppRouter(qc: QueryClient) {
  client = qc
  return createBrowserRouter(routes)
}
