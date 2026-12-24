import { defineConfig, loadEnv, transformWithOxc } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'
import fs from 'node:fs'
import crypto from 'node:crypto'
import zlib from 'node:zlib'
import type { Plugin } from 'vite'
import { GROUPS } from './src/i18n/groups'
import { ROUTE_GROUPS } from './src/pages/routeGroups'

/** Emits dist/sw.js from sw/sw.js with this build's version (hash of every output file name) and the app-shell
 *  precache list (entry chunk + its static imports + CSS). A new build ⇒ a new sw.js ⇒ the update toast. */
function serviceWorker(): Plugin {
  return {
    name: 'maxxing-sw',
    apply: 'build',
    generateBundle(_opts, bundle) {
      const files = Object.keys(bundle).sort()
      const version = crypto.createHash('sha256').update(files.join('\n')).digest('hex').slice(0, 12)
      const shell = new Set<string>()
      const visit = (name: string) => {
        const c = bundle[name]
        if (!c || shell.has(name)) return
        shell.add(name)
        if (c.type === 'chunk') {
          c.imports.forEach(visit)
          c.viteMetadata?.importedCss.forEach((css) => shell.add(css))
        }
      }
      for (const [name, c] of Object.entries(bundle)) if (c.type === 'chunk' && c.isEntry) visit(name)
      // The default font (Inter, Latin) is part of the shell too. The other fonts (Settings > Appearance, loaded on
      // demand) are cached by the service worker the first time they are used, like lazy chunks.
      for (const name of files) if (/^assets\/inter-latin-wght-normal.*\.woff2$/.test(name)) shell.add(name)
      const precache = [...shell].filter((f) => f.startsWith('assets/')).map((f) => '/' + f)
      const src = fs.readFileSync(path.resolve(import.meta.dirname, 'sw/sw.js'), 'utf8')
      this.emitFile({
        type: 'asset',
        fileName: 'sw.js',
        source: src
          .replace("const VERSION = '__MX_VERSION__'", `const VERSION = ${JSON.stringify(version)}`)
          .replace('const PRECACHE = __MX_PRECACHE__', `const PRECACHE = ${JSON.stringify(precache)}`),
      })
    },
  }
}

/** The interface languages: one dictionary per language in src/i18n/<lang>.ts. */
const I18N_DIR = path.resolve(import.meta.dirname, 'src/i18n')
const uiLanguages = () => fs.readdirSync(I18N_DIR).filter((f) => /^[a-z]{2}\.ts$/.test(f)).map((f) => f.slice(0, 2)).sort()
/** A Brotli twin is written when it saves at least this many bytes (the 1 KB floor left every small chunk raw). */
const MIN_BR_SAVING = 64

/** Copies the emoji data of the emoji picker (`emojibase-data`, the interface languages only, English always: the
 *  search falls back to it) to dist/emojibase/<lang>/: served by this server, never fetched from a CDN (see
 *  features/profile/EmojiPicker.tsx and emojiData.ts). */
function emojiData(): Plugin {
  return {
    name: 'maxxing-emoji-data',
    apply: 'build',
    generateBundle() {
      for (const lang of new Set(['en', ...uiLanguages()]))
        for (const file of ['data.json', 'messages.json'])
          this.emitFile({
            type: 'asset',
            fileName: `emojibase/${lang}/${file}`,
            source: fs.readFileSync(path.resolve(import.meta.dirname, 'node_modules/emojibase-data', lang, file)),
          })
    },
  }
}

/** Writes a Brotli twin (`<file>.br`, quality 11) next to every JS/CSS asset and the emoji data; the server sends it to browsers that
 *  accept `br` (~18 % smaller than the proxy's on-the-fly gzip). Also preloads the Latin Inter font, which the CSS
 *  would otherwise only discover after it is downloaded and parsed. */
function precompress(): Plugin {
  let outDir = 'dist'
  return {
    name: 'maxxing-precompress',
    apply: 'build',
    configResolved(c) {
      outDir = path.resolve(c.root, c.build.outDir)
    },
    transformIndexHtml: {
      order: 'post',
      handler(_html, ctx) {
        const font = Object.keys(ctx.bundle || {}).find((f) => /inter-latin-wght-normal.*\.woff2$/.test(f))
        return font ? [{ tag: 'link', attrs: { rel: 'preload', href: '/' + font, as: 'font', type: 'font/woff2', crossorigin: '' }, injectTo: 'head' }] : []
      },
    },
    writeBundle(_opts, bundle) {
      for (const name of Object.keys(bundle)) {
        if (!/^assets\/.+\.(js|css)$/.test(name) && !/^emojibase\/.+\.json$/.test(name)) continue
        const file = path.join(outDir, name)
        const src = fs.readFileSync(file)
        const br = zlib.brotliCompressSync(src, { params: { [zlib.constants.BROTLI_PARAM_QUALITY]: 11, [zlib.constants.BROTLI_PARAM_SIZE_HINT]: src.length } })
        // a twin only when it saves something worth a file (small chunks too: a dictionary group, an icon)
        if (src.length - br.length < MIN_BR_SAVING) continue
        fs.writeFileSync(file + '.br', br)
      }
    },
  }
}

/** Splits each dictionary (src/i18n/<lang>.ts) into chunks: `virtual:i18n/<lang>/<part>` is the core (every
 *  namespace not in src/i18n/groups.ts) or one group; `virtual:i18n-loaders` maps language -> part -> import(). The
 *  dictionary files stay whole for TypeScript (fr.ts must have every key of en.ts) and for editing. */
function i18nSplit(): Plugin {
  const dir = I18N_DIR
  const langs = uiLanguages
  const parts = ['core', ...Object.keys(GROUPS)]
  const groupOf = new Map<string, string>(Object.entries(GROUPS).flatMap(([g, names]) => names.map((n) => [n, g] as const)))
  const PREFIX = 'virtual:i18n/'
  // one read and transform per language (not per group): keyed by the file's mtime, so dev edits are seen
  const dicts = new Map<string, { mtime: number; dict: Promise<Record<string, string>> }>()
  const dictOf = (file: string) => {
    const mtime = fs.statSync(file).mtimeMs
    const hit = dicts.get(file)
    if (hit && hit.mtime === mtime) return hit.dict
    const dict = (async () => {
      const js = (await transformWithOxc(fs.readFileSync(file, 'utf8'), file, { lang: 'ts' })).code
      const mod = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'))
      return Object.values(mod)[0] as Record<string, string>
    })()
    dicts.set(file, { mtime, dict })
    return dict
  }
  return {
    name: 'maxxing-i18n-split',
    resolveId(id) {
      if (id === 'virtual:i18n-loaders') return '\0i18n-loaders'
      if (id.startsWith(PREFIX)) return '\0i18n-' + id.slice(PREFIX.length).replace('/', '-') + '.js'
    },
    async load(id) {
      if (id === '\0i18n-loaders') {
        const lines = langs().map((l) => `  ${l}: {\n${parts.map((p) => `    ${p}: () => import('${PREFIX}${l}/${p}'),`).join('\n')}\n  },`)
        return `export const loaders = {\n${lines.join('\n')}\n}\n`
      }
      const m = /^\0i18n-([a-z]{2})-([a-z]+)\.js$/.exec(id)
      if (!m) return
      const file = path.join(dir, `${m[1]}.ts`)
      this.addWatchFile(file)
      const dict = await dictOf(file)
      const keep = Object.entries(dict).filter(([k]) => (groupOf.get(k.split('.', 1)[0]) ?? 'core') === m[2])
      return `export default ${JSON.stringify(Object.fromEntries(keep))}\n`
    },
  }
}

/** Preloads, from index.html, the lazy chunks the first render will need: the page chunk of the URL being opened
 *  (+ its static imports) and the dictionary chunks of the UI language (core + the route's groups). Without this they are only requested once the
 *  entry chunk has been downloaded and run (one more round trip before the first useful paint). The route table
 *  is read from src/routes.tsx (`path: '…', lazy: page(() => import('./pages/…'), ['group', …])`). */
function routePreload(): Plugin {
  let root = ''
  return {
    name: 'maxxing-route-preload',
    apply: 'build',
    configResolved(c) {
      root = c.root
    },
    transformIndexHtml: {
      order: 'post',
      handler(html, ctx) {
        const bundle = ctx.bundle
        if (!bundle) return html
        const chunks = Object.values(bundle).filter((c) => c.type === 'chunk')
        const entryGraph = new Set<string>()
        const walk = (name: string, into: Set<string>) => {
          const c = bundle[name]
          if (!c || c.type !== 'chunk' || into.has(name)) return
          into.add(name)
          c.imports.forEach((n) => walk(n, into))
        }
        for (const c of chunks) if (c.isEntry) walk(c.fileName, entryGraph)
        const filesOf = (srcNoExt: string) => {
          const c = chunks.find((x) => x.facadeModuleId && x.isDynamicEntry && x.facadeModuleId.replace(/\.(tsx?|jsx?)$/, '').replace(/\/index$/, '') === srcNoExt)
          if (!c) return null
          const set = new Set<string>()
          walk(c.fileName, set)
          return [...set].filter((f) => !entryGraph.has(f)).map((f) => '/' + f)
        }
        const src = fs.readFileSync(path.join(root, 'src/routes.tsx'), 'utf8')
        const routes: [string, string[], string[]][] = []
        let seen = 0
        for (const m of src.matchAll(/\{\s*(?:index: true|path: '([^']*)')\s*,\s*lazy: page\(\(\) => import\('\.\/([^']+)'\)(?:, ROUTE_GROUPS\.([A-Za-z]+))?\)/g)) {
          seen++
          const files = filesOf(path.join(root, 'src', m[2]).replace(/\/index$/, ''))
          if (!files) continue
          // `settings/:section?`: the segment is optional (`/settings` too)
          const re = m[1] === undefined ? '' : m[1].replace(/\/:[^/?]+\?/g, '(/[^/]+)?').replace(/:[^/]+/g, '[^/]+').replace(/\/\*$/, '(/.*)?')
          const groups: readonly string[] = m[3] === undefined ? [] : ROUTE_GROUPS[m[3] as keyof typeof ROUTE_GROUPS]
          if (!groups) throw new Error(`routes.tsx: no ROUTE_GROUPS.${m[3]} in src/pages/routeGroups.ts`)
          routes.push([`^/${re}$`, files, [...groups]])
        }
        // a route this pattern does not read (groups as a literal array...) would get no preload: say it
        if (seen !== src.split('\n').filter((l) => !l.trim().startsWith('//') && l.includes('lazy: page(')).length) throw new Error('routes.tsx: a `lazy: page(...)` entry is not in the form routePreload reads')
        // Dictionary chunks (i18nSplit): language -> part (core or group) -> file.
        const langs: Record<string, Record<string, string>> = {}
        for (const c of chunks) {
          const m = c.facadeModuleId && /^\0i18n-([a-z]{2})-([a-z]+)\.js$/.exec(c.facadeModuleId)
          if (m && c.isDynamicEntry) (langs[m[1]] ??= {})[m[2]] = '/' + c.fileName
        }
        // Path: as the router matches it (any case, no trailing slash). Language: same rule as src/stores/ui.ts (the stored
        // choice when a dictionary exists for it, else the browser's, else English; unreadable preferences are ignored).
        const code = `(function(){try{var m=${JSON.stringify({ r: routes, l: langs })},p=location.pathname,l=[],G=['core'],i,s,n=(navigator.language||'').toLowerCase().slice(0,2),g=m.l[n]?n:'en';
while(p.length>1&&p.slice(-1)=='/')p=p.slice(0,-1);
for(i=0;i<m.r.length;i++)if(new RegExp(m.r[i][0],'i').test(p)){l=m.r[i][1];G=G.concat(m.r[i][2]);break}
try{s=JSON.parse(localStorage.getItem('mx-ui')).state.language}catch(e){}
if(typeof s=='string'&&m.l.hasOwnProperty(s))g=s;
var d=m.l[g]||{};for(i=0;i<G.length;i++)if(d[G[i]])l.push(d[G[i]]);for(i=0;i<l.length;i++){var k=document.createElement('link');k.rel='modulepreload';k.crossOrigin='';k.fetchPriority='low';k.href=l[i];document.head.appendChild(k)}}catch(e){}})()`
        // Right after the boot script, before the stylesheet: an inline script placed after a stylesheet waits for it.
        const at = html.indexOf('</script>') + '</script>'.length
        return html.slice(0, at) + `\n    <script>${code}</script>` + html.slice(at)
      },
    },
  }
}

/** The lucide icon modules the first screen imports (the static import graph of src/main.tsx): one chunk for them
 *  (`icons`) instead of one small file each, without the icons of the lazy pages (they stay with their page). */
function shellIconFiles(root: string): Set<string> {
  const src = path.join(root, 'src')
  const exts = ['.tsx', '.ts', '/index.tsx', '/index.ts']
  const resolve = (from: string, spec: string) => {
    const base = spec.startsWith('@/') ? path.join(src, spec.slice(2)) : spec.startsWith('.') ? path.resolve(path.dirname(from), spec) : null
    if (!base) return null
    if (/\.(tsx?|jsx?)$/.test(base) && fs.existsSync(base)) return base
    for (const e of exts) if (fs.existsSync(base + e)) return base + e
    return null
  }
  const read = (f: string) => fs.readFileSync(f, 'utf8')
  const exportsOf = (f: string) => {
    const src = read(f)
    const out = new Set([...src.matchAll(/export\s+(?:async\s+)?(?:function\*?|const|let|var|class)\s+(\w+)/g)].map((m) => m[1]))
    for (const m of src.matchAll(/export\s*\{([^}]*)\}/g)) for (const n of m[1].split(',')) out.add(n.trim().split(/\s+as\s+/).pop()!)
    return out
  }
  // a barrel (`export * from './button'`... only): follow the files that export one of the names imported, as the
  // build's tree-shaking keeps only those (vite.config treeshake of components/ui)
  const isBarrel = (f: string) => read(f).split('\n').every((l) => !l.trim() || l.trim().startsWith('//') || /^export \* from '[^']+'$/.test(l.trim()))
  const names = new Set<string>()
  const seen = new Set<string>()
  const todo = [path.join(src, 'main.tsx')]
  const follow = (from: string, spec: string, what: string) => {
    const r = resolve(from, spec)
    if (!r) return
    if (!isBarrel(r)) return void todo.push(r)
    const wanted = (/\{([^}]*)\}/.exec(what)?.[1] ?? '').split(',').map((n) => n.trim().replace(/^type\s+/, '').split(/\s+as\s+/)[0]).filter(Boolean)
    if (!wanted.length) return void todo.push(r) // `import * as`, side effects: all of it
    for (const m of read(r).matchAll(/export \* from '([^']+)'/g)) {
      const t = resolve(r, m[1])
      if (t && wanted.some((n) => exportsOf(t).has(n))) todo.push(t)
    }
  }
  while (todo.length) {
    const f = todo.pop()!
    if (seen.has(f)) continue
    seen.add(f)
    // static imports and re-exports only (`import()` is a lazy chunk); `import type` brings no code
    for (const m of read(f).matchAll(/(?:^|\n)\s*(?:import|export)\s+(type\s+)?([\w\s{},*$]*?)\s*from\s*'([^']+)'/g)) {
      if (m[1]) continue
      if (m[3] === 'lucide-react') {
        for (const n of /\{([^}]*)\}/.exec(m[2])?.[1].split(',') ?? []) {
          const name = n.trim().split(/\s+as\s+/)[0]
          if (name && !name.startsWith('type ')) names.add(name)
        }
      } else follow(f, m[3], m[2])
    }
  }
  // lucide's index: `export { default as ChevronRight, ... } from './icons/chevron-right.mjs'`
  const index = fs.readFileSync(path.join(root, 'node_modules/lucide-react/dist/esm/lucide-react.mjs'), 'utf8')
  const files = new Set<string>()
  for (const m of index.matchAll(/export \{([^}]*)\} from '\.\/icons\/([^']+)'/g))
    if (m[1].split(',').some((x) => names.has(x.trim().replace(/^default as /, '')))) files.add(m[2])
  return files
}

// Dev: `npm run dev` proxies /api and /ext to the backend.
// Override the target with MAXXING_API=http://127.0.0.1:8809 (mock) in the env or web/.env.local.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const shellIcons = shellIconFiles(import.meta.dirname)
  const target = env.MAXXING_API || 'http://127.0.0.1:8801'
  return {
    plugins: [i18nSplit(), react(), tailwindcss(), serviceWorker(), precompress(), routePreload(), emojiData()],
    resolve: { alias: { '@': path.resolve(import.meta.dirname, 'src') } },
    server: {
      port: 5173,
      proxy: {
        '/api': { target, changeOrigin: false, ws: false },
        '/ext': { target, changeOrigin: false },
      },
    },
    build: {
      outDir: 'dist',
      assetsDir: 'assets',
      emptyOutDir: true,
      chunkSizeWarningLimit: 900,
      sourcemap: false,
      // Stable vendor chunks: a release that only touches app code keeps these in the browser/service-worker
      // cache (their hashes do not change), and they download in parallel with the entry chunk.
      rolldownOptions: {
        // The design system files only define components: a barrel import (`@/components/ui`) keeps the ones it uses,
        // not all of them (and their Radix libraries) in the first load.
        treeshake: { moduleSideEffects: (id: string) => !/[\\/]src[\\/]components[\\/]ui[\\/][^\\/]+\.tsx?$/.test(id) },
        output: {
          advancedChunks: {
            groups: [
              { name: 'vendor-react', test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/, priority: 30 },
              { name: 'vendor-router', test: /node_modules[\\/](react-router|@remix-run|cookie|set-cookie-parser)[\\/]/, priority: 25 },
              { name: 'vendor-query', test: /node_modules[\\/]@tanstack[\\/]/, priority: 25 },
              // the shell's icons in one file (85 small ones else, each under the Brotli threshold)
              { name: 'icons', test: (id: string) => /lucide-react[\\/]dist[\\/]esm[\\/]icons[\\/]/.test(id) && shellIcons.has(path.basename(id)), priority: 22 },
              // The Radix parts no eager screen uses (selects, checkboxes, tabs, scroll areas, avatars...) stay out:
              // they load with the lazy pages that use them instead of riding in vendor-ui on every first load.
              {
                name: 'vendor-ui',
                test: /node_modules[\\/](@radix-ui[\\/](?!react-(select|checkbox|tabs|scroll-area|avatar|separator|label)[\\/]|number[\\/])|@floating-ui|sonner|react-remove-scroll|aria-hidden|class-variance-authority|tailwind-merge|clsx)/,
                priority: 20,
              },
            ],
          },
        },
      },
    },
  }
})
