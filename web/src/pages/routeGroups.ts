// The dictionary groups (i18n/groups.ts) each page waits for, in one place: routes.tsx (on navigation), the
// first-load preload that vite.config.ts writes into index.html (it reads `ROUTE_GROUPS.<name>` in routes.tsx) and
// the warm-up of pages/prefetch.ts. Only what the page's first screen shows: a text behind a click (a menu, a
// dialog, a toast) loads its group on its first text asked.
import type { Group } from '../i18n/groups'

export const ROUTE_GROUPS = {
  auth: ['auth'],
  // the onboarding shows the setup of most settings (Telegram, messaging apps, engines)
  welcome: ['auth', 'snav', 'settings', 'engines', 'stg', 'smsg'],
  jarvis: ['jarvis', 'files'],
  // the files menu, downloads and comments of a session load `files` when used (and in the idle warm-up)
  sessions: ['engoff', 'vchip'],
  // a folder: the viewers load their own (features/files/viewerLoad.ts)
  files: ['files'],
  tasks: ['tasks'],
  feed: ['team'],
  git: ['git'],
  // the list of agents + the selected agent / one of its runs (the session column needs the files texts)
  agents: ['agents', 'tasks', 'files', 'vchip'],
  team: ['team'],
  infra: ['infra'],
  mail: ['mail'],
  accounts: ['accounts'],
  localModels: ['local'],
  // the section list and the shared texts; each section loads its own (SECTION_GROUPS, pages/settings)
  settings: ['snav', 'settings'],
} as const satisfies Record<string, readonly Group[]>
