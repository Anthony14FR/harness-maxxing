/* Harness Maxxing service worker — hand-written, no dependency.
 * Built by the `maxxing-sw` Vite plugin (vite.config.ts): the VERSION and PRECACHE placeholders are replaced at
 * build time, so every build gets its own cache names and the browser sees a new sw.js (update flow).
 *
 * Strategies
 *   navigations (HTML)      network-first, never cached (index.html is no-store) → offline.html on failure
 *   /assets/* (hashed)      cache-first (immutable), filled at install (app shell) and on demand (lazy chunks)
 *   other static files      stale-while-revalidate (icons, fonts, manifest, favicon)
 *   /api/*, /ext/*, non-GET, cross-origin   never touched (straight to the network)
 *
 * Web Push ("Harness has finished", server/maxxing/webpush.py): the server sends an EMPTY push; the worker then asks
 * POST /api/push/pending (same origin, the app's cookie) what to show, one notification per session or per event of
 * the Notifications feed (with its Allow / Deny buttons when it waits for an answer); a tap opens it.
 */
const VERSION = "c6e1048262f1"
const PRECACHE = ["/assets/index-BinA9zei.js","/assets/rolldown-runtime-BLXQ4ufn.js","/assets/vendor-react-B-TpFxQF.js","/assets/ui-BKaZL8X8.js","/assets/react-C_3qqk9d.js","/assets/middleware-CpWMw2yu.js","/assets/preload-helper-BX4g8YCu.js","/assets/vendor-query-BrWCyHhH.js","/assets/media-iRrcIl-s.js","/assets/pwa-DAKyu68D.js","/assets/queries-_nWeouQE.js","/assets/files-Dwo-SMgX.js","/assets/toast-DCpPS0p8.js","/assets/vendor-ui-BR-3F4vE.js","/assets/agents-RxbgUm56.js","/assets/prefetchIdle-Bielv3Gp.js","/assets/refresh-cw-CEyGyiyW.js","/assets/createLucideIcon-BymH0Hi1.js","/assets/sparkles-2qhgNoha.js","/assets/triangle-exclamation-point-DccVqkRS.js","/assets/utils-CL4sxhop.js","/assets/vendor-router-MFym_IGF.js","/assets/button-CnjVzEiC.js","/assets/spinner-kiz55tX5.js","/assets/tooltip-DCxQgl5T.js","/assets/circle-check-CwPVIhip.js","/assets/chevron-right-BzQG9Ok0.js","/assets/HealthIndicator-vEEwmX-K.js","/assets/check-K9KZLJuM.js","/assets/circle-exclamation-point-cFqo8vDT.js","/assets/cpu-C2rAee3b.js","/assets/eye-off-BYtHThdf.js","/assets/eye-DkyDc-MK.js","/assets/memory-stick-BaHloXPY.js","/assets/info-DarERnQc.js","/assets/moon-D5qINtTR.js","/assets/sun-DtJLwiY1.js","/assets/undo-2-CzY6XbsN.js","/assets/badge-b3MLGPpo.js","/assets/dialog-DK_4_z0l.js","/assets/x-BtJYd3n_.js","/assets/sheet-drag-DAd39gj6.js","/assets/popover-Db3zCQA7.js","/assets/skeleton-DpfAeQGR.js","/assets/presence-CTk67VGB.js","/assets/progress-d_qtWbE8.js","/assets/sensitive-Diu3n02l.js","/assets/nav-BoM50dcy.js","/assets/building-complex-BZK-fs7Y.js","/assets/bot-BTlUiDzQ.js","/assets/boxes-b9E8Yg6x.js","/assets/folder-open-B9bfvrxd.js","/assets/git-branch-Du-4zboG.js","/assets/icon-BXINCbxZ.js","/assets/archive-iD9MaKHt.js","/assets/chart-column-D050iyOp.js","/assets/bell-B9CCC1Ut.js","/assets/brain-Cl3E8XdJ.js","/assets/calendar-clock-C8wp2O-z.js","/assets/calendar-days-BQOKSY3g.js","/assets/clock-CJvHwLys.js","/assets/cloud-BfHwOYVC.js","/assets/code-xml-CbzvgmSy.js","/assets/network-CRhSs2Mc.js","/assets/download-PW4FyIic.js","/assets/file-Br08nlpo.js","/assets/file-text-DFxMDw0s.js","/assets/flag--6EcZWVH.js","/assets/folder-DIV8YI2h.js","/assets/gauge-bJfilsn1.js","/assets/globe-BS9gqdOh.js","/assets/hammer-kG1_UyNu.js","/assets/house-BbtSErKI.js","/assets/inbox-DBQderEJ.js","/assets/star-DHoJiphR.js","/assets/layout-grid-Bf9HHPlX.js","/assets/list-BeQpI9rc.js","/assets/list-checks-3IjCelA8.js","/assets/lock-C3vJXYsg.js","/assets/mail-DqRPeiEF.js","/assets/message-square-BCGQfx1V.js","/assets/messages-square-R7L7qBGG.js","/assets/mic-DSjO_kAk.js","/assets/monitor-CaNYXW-o.js","/assets/rss-BgO2nr4_.js","/assets/search-BF35u0UY.js","/assets/send-CBfqiqsL.js","/assets/server-DkBw6O42.js","/assets/shopping-bag-C-vye3mt.js","/assets/tag-BprayOOO.js","/assets/terminal-tU_rKBiS.js","/assets/timer-D6v2zlCU.js","/assets/upload-CjBc7lt7.js","/assets/user-048T3gU1.js","/assets/users-BqD367hS.js","/assets/wrench-CkVph9pz.js","/assets/zap-tSCNFWvg.js","/assets/notebook-pen-BZvTxzj3.js","/assets/book-open-DS1OpOlP.js","/assets/bug-BoR6Xbpe.js","/assets/image-BLXAOuDm.js","/assets/clapperboard-C57fYDPn.js","/assets/graduation-cap-OL5z9xNg.js","/assets/folder-plus-BVleXonR.js","/assets/credit-card-BVKPWScP.js","/assets/app-window-Cpr1n9sL.js","/assets/arrow-right-CVVdcVtJ.js","/assets/external-link-DgUHTmPH.js","/assets/plus-M15JVFAl.js","/assets/pencil-BORYIWJM.js","/assets/trash-Ddg-JXk0.js","/assets/funnel-kx_5Jae0.js","/assets/message-circle-C_q5Fi3E.js","/assets/lightbulb-DRfw-meU.js","/assets/file-plus-M-ulZjLa.js","/assets/rotate-ccw-clock-DTx2H5Fl.js","/assets/play-DVffInis.js","/assets/plug-FKlR8n6H.js","/assets/users-round-DVALjzs5.js","/assets/JarvisIcon-CKsaiMJN.js","/assets/format-BQgQerYt.js","/assets/index-yW2Kedri.css","/assets/inter-latin-wght-normal-B-_oQOMI.woff2"]
const SHELL = `mx-shell-${VERSION}`
const ASSETS = `mx-assets-${VERSION}`
const OFFLINE = '/offline.html'

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const shell = await caches.open(SHELL)
      await shell.addAll([OFFLINE, '/manifest.webmanifest', '/favicon.svg', '/icons/icon-192.png'])
      const assets = await caches.open(ASSETS)
      await assets.addAll(PRECACHE)
      // First install: take over immediately. Updates wait for the page to ask (SKIP_WAITING).
      if (!self.registration.active) await self.skipWaiting()
    })(),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keep = new Set([SHELL, ASSETS])
      for (const k of await caches.keys()) if (k.startsWith('mx-') && !keep.has(k)) await caches.delete(k)
      if (self.registration.navigationPreload) await self.registration.navigationPreload.enable().catch(() => {})
      await self.clients.claim()
    })(),
  )
})

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') self.skipWaiting()
  if (event.data && event.data.type === 'VERSION') event.ports[0] && event.ports[0].postMessage(VERSION)
})

const bypass = (url) => url.pathname.startsWith('/api/') || url.pathname === '/api' || url.pathname.startsWith('/ext/') || url.pathname === '/sw.js'

// Shared to the installed app from another one (manifest share_target: a photo, a file, a link, a text): kept in a
// cache of this browser, then the app opens a new session with it (web/src/pwa/share.ts). Nothing is sent before the
// user sends the message.
const SHARE = 'mx-share'
const keepShare = async (req) => {
  const id = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  try {
    const form = await req.formData()
    const files = form.getAll('files').filter((f) => f && typeof f === 'object' && 'name' in f).slice(0, 10)
    const words = ['title', 'text', 'url'].map((k) => String(form.get(k) || '').trim()).filter((v, i, a) => v && a.indexOf(v) === i)
    // One cache per share, named in the redirect: a second share arriving while the app reads the first one
    // neither replaces nor deletes it (web/src/pwa/share.ts)
    const cache = await caches.open(`${SHARE}-${id}`)
    for (let i = 0; i < files.length; i++) await cache.put(`/__share/${i}`, new Response(files[i]))
    await cache.put('/__share/meta', new Response(JSON.stringify({ text: words.join('\n'), files: files.map((f) => ({ name: f.name || 'file', type: f.type || '' })) })))
  } catch (e) {
    /* nothing kept: the app opens anyway */
  }
  return Response.redirect(`/sessions?shared=${id}`, 303)
}

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method === 'POST' && new URL(req.url).origin === self.location.origin && new URL(req.url).pathname === '/share') {
    event.respondWith(keepShare(req))
    return
  }
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== self.location.origin || bypass(url)) return

  if (req.mode === 'navigate') {
    event.respondWith(
      (async () => {
        try {
          const preload = await event.preloadResponse
          if (preload) return preload
          return await fetch(req)
        } catch (e) {
          return (await caches.match(OFFLINE)) || new Response('You are offline - the server could not be reached.', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } })
        }
      })(),
    )
    return
  }

  if (url.pathname.startsWith('/assets/')) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(ASSETS)
        const hit = await cache.match(req)
        if (hit) return hit
        const res = await fetch(req)
        if (res.ok && !(res.headers.get('content-type') || '').startsWith('text/html'))
          cache.put(req, res.clone()).catch(() => {})
        return res
      })(),
    )
    return
  }

  // Other same-origin static files (icons, fonts, manifest…): stale-while-revalidate.
  // Anything without a file extension or ending in .html is left to the network (SPA routes, documents).
  if (!/\.[a-z0-9]+$/i.test(url.pathname) || url.pathname.endsWith('.html')) return
  event.respondWith(
    (async () => {
      const cache = await caches.open(SHELL)
      const hit = await cache.match(req)
      const net = fetch(req)
        .then((res) => {
          if (res.ok && res.type === 'basic') cache.put(req, res.clone()).catch(() => {})
          return res
        })
        .catch(() => hit || Response.error())
      if (hit) {
        event.waitUntil(net.catch(() => {}))
        return hit
      }
      return net
    })(),
  )
})

// ---- Web Push --------------------------------------------------------------------------------------------
const deviceId = async (endpoint) => {
  const h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint))
  return Array.from(new Uint8Array(h)).map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 16)
}

self.addEventListener('push', (event) => {
  event.waitUntil(
    (async () => {
      let items = null // null = the server could not be asked: a generic notification (every push must show one)
      try {
        const sub = await self.registration.pushManager.getSubscription()
        if (sub) {
          const r = await fetch('/api/push/pending', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-Maxxing': '1' },
            body: JSON.stringify({ device: await deviceId(sub.endpoint) }),
          })
          if (r.ok) items = (await r.json()).items || []
        }
      } catch (e) {
        items = null
      }
      if (items && !items.length) return // already shown by a push that came before this one
      // The page being looked at rings by itself (toast), except on iOS where every push must show a notification.
      const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      if (items && !/iPad|iPhone|iPod/.test(self.navigator.userAgent) && wins.some((c) => c.visibilityState === 'visible' && c.focused)) return
      for (const m of items || [{ title: 'Harness', body: '', url: '/', tag: 'mx-push' }]) {
        await self.registration.showNotification(m.title, {
          body: m.body,
          tag: m.tag || undefined,
          icon: '/icons/icon-192.png',
          badge: '/icons/icon-192.png',
          data: { url: m.url || '/', event: m.event || 0 },
          // the buttons of a request waiting for an answer (Android and computers; an iPhone shows none: a tap opens it)
          ...(m.event && m.actions && m.actions.length ? { actions: m.actions.map((a) => ({ action: a.id, title: a.label })), requireInteraction: true } : {}),
        })
      }
    })(),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const data = event.notification.data || {}
  const url = new URL(data.url || '/', self.location.origin)
  if (url.origin !== self.location.origin) return
  event.waitUntil(
    (async () => {
      // A button (Allow, Deny...): answer the event of the feed from here. Not signed in any more, or it failed:
      // open the app on it instead, the answer is given there.
      if (event.action && data.event) {
        try {
          const r = await fetch(`/api/feed/${data.event}/act/${encodeURIComponent(event.action)}`, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'X-Maxxing': '1' },
          })
          if (r.ok) return
        } catch (e) {
          /* opened below */
        }
      }
      const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      const open = wins.find((c) => new URL(c.url).origin === url.origin)
      if (open) {
        await open.focus().catch(() => {})
        if ('navigate' in open) await open.navigate(url.href).catch(() => {})
      } else await self.clients.openWindow(url.href)
    })(),
  )
})
