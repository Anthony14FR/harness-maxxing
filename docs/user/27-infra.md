---
section: Using Harness Maxxing
---
# Infra: sites, apps, databases, buckets, domains, servers

The **Infra page** answers "where is what, and is it working?": every site, app, database, bucket, domain and server -
on this server, on your other servers, on Cloudflare and on Hostinger - with its status, its links (this domain ->
this server -> this site -> this app -> this repository) and the Harness project it belongs to.

On **this server** it is also a simple hosting panel, like cPanel or Coolify: **New** puts a site online, installs
an app in one click, creates a database or a bucket; the page of each one deploys, updates, backs up, restores or
removes it. Everything can be done from the page or by asking Claude, the result is the same.

It is **off by default**: turn it on in **Settings -> Features -> Infra**. An **Infra** entry appears in the
sidebar (shortcut G then I).

## How it works

1. **Harness reads everything**: this server directly, your other servers over SSH (read-only), Cloudflare and
   Hostinger with their API keys. It links what it finds: a domain to its site, a site to its app, its database and
   its git repository.
2. **It watches it for you**: every address is checked (does it answer, is its certificate valid), so are domain
   expiry dates and disk space, every 15 minutes (`infra_refresh_min`) or when you click **Refresh**. A problem goes
   to the top of its list and to your notifications, once per incident.
3. **You create and manage, by hand or by asking Claude**: the **New** button and the buttons of each resource
   (see [Hosting on this server](#hosting-on-this-server)), or in plain words to Claude ("put this folder online",
   "install n8n"). Both follow the same standard recipes, and the result appears on the page.

Only what runs on **this server** can be changed from the page. Your other servers, Cloudflare and Hostinger are read
only (connecting a server is the one exception, see [Other servers](#other-servers)); to change something there, use
the **Ask Claude** box of its page.

## The page

Five tabs at the top, each one a single list. What needs a look comes first (**To look at**: down or to check, with the
reason), then the rest. A red or orange number on a tab says how many of its lines need a look.

- **Sites & apps** (where the page opens): the sites and the Docker apps, wherever they run - this server, your other
  servers, Cloudflare, Vercel... An app and the address in front of it are one line. The arrow at the end of a line
  opens the site.
- **Data**: databases, then file storage (S3 buckets).
- **Domains**: when each one expires, where it was bought, who serves its DNS. **Add a domain** follows a domain of any
  registrar.
- **E-mail**: the mail server of this machine ([Mail server](32-mail.md#your-own-mail-server)), then where each of your
  addresses comes from (see [E-mail](#e-mail) below).
- **Servers**: one card per server (memory, disk, processor, how much runs on it), then the **connected accounts**
  (Cloudflare, Hostinger, Vercel...), with a button for each one you can still connect.

**Choose the place.** As soon as you have more than this server (another server, Cloudflare, Hostinger, Vercel...), a list
opens on the left: **All**, **My servers**, **Hosting accounts**, each with how much it holds and a red or orange dot when
something there needs a look. Pick one and every tab shows only that place, until you pick another; a tab with nothing
there is not shown. A domain is in every place it depends on: where it was bought, where its DNS is and where it points
(a domain bought at Hostinger for a site of your server is in both). **Connect** adds a server or an account: pick Hostinger, Vercel...,
the form of its key opens with a button to create it, and once it is saved you come back here and the account appears by
itself. **Another service** saves the key of anything else for Claude; Infra only lists the accounts it can read (next
section). On a phone, the list opens with **☰**.

Search and the filter by project show when there is something to filter. The **⋯** menu shows the hidden and system lines, and this
page of the documentation.

**New** (top right) creates what the tab holds: a site or an app, a database or a storage space, a domain to follow, a
server to connect. It always creates on **this server**, whatever the place chosen on the left.

Click a line to open its page; the arrow at the top left goes back. Every page has the same order: its state, its
address and its buttons (**Restart**, **Stop**, **Update**, **Deploy now**...), then one line per subject that opens on
a click - **Logs**, **Settings**, **Deployment**, **Backups**, **Details** (what Harness knows about it), **Linked to**,
**Project and note** (also: hide it), **Ask Claude**, **Remove**. Only the lines that apply are there.

- **Presentation mode** (eye at the bottom of the sidebar, or Shift+P) blurs names, addresses, server names, projects, details
  and notes on this page too.

## What it reads

| Source | What you see | Needs |
|---|---|---|
| This server | Caddy (or nginx) sites and what is behind each one (folder, app port, systemd service, Docker container, git repository), PostgreSQL / MySQL databases (also inside Docker), SQLite files, Garage buckets, disk, memory | nothing |
| Your other servers | the same, read over SSH | `python3` there and SSH access: see [Other servers](#other-servers) |
| Any domain | registrar and expiry date (public RDAP service), who serves its DNS (OVH, GoDaddy, Namecheap, IONOS, Gandi, o2switch...), who hosts its address (one of your servers, Vercel, Netlify, GitHub Pages, Shopify, Cloudflare, Webflow, Wix, Squarespace...) | nothing (public DNS); add the domains no provider lists in **Domains -> Add a domain** |
| Cloudflare | domains (zones) and their DNS, Workers and their addresses, Pages, R2 buckets and their public addresses, D1 databases, Registrar domains | the key `CLOUDFLARE_API_TOKEN` (+ `CLOUDFLARE_ACCOUNT_ID`) |
| Hostinger | domains with their expiry date, VPS, DNS zones | the key `HOSTINGER_API_TOKEN` |
| Vercel *(beta)* | projects with their production deployment (state, date, git repository, framework), their domains; domains bought at Vercel with their expiry date; every team the token sees | the key `VERCEL_TOKEN` |
| Netlify *(beta)* | sites with their last deployment and git repository, Netlify DNS zones | the key `NETLIFY_AUTH_TOKEN` |
| Supabase *(beta)* | each project: its database (state, region, Postgres version; a paused free project shows "paused"), its Storage buckets, its Edge Functions, linked together | the key `SUPABASE_ACCESS_TOKEN` |
| GitHub Pages *(beta)* | the Pages sites of your repositories, their address and build state | the GitHub tokens already in your keys (Git page) |

Keys go in **Settings -> Keys** (the Infra page links to them). Harness only **reads** with them. Give read rights
where the provider allows it (Cloudflare, GitHub); Vercel, Netlify and Supabase tokens cannot be limited to reading:
leave them **not exposed** to sessions (the default in Keys) so only the Infra page uses them. A token without one of
the rights only hides that part: the page says which.

The public DNS lookups go through a public resolver over HTTPS (Cloudflare's 1.1.1.1 by default): it sees the domain
names asked, nothing else. Each name is looked up at most every 6 hours.

### Creating the keys

- **Cloudflare**: [dash.cloudflare.com/profile/api-tokens](https://dash.cloudflare.com/profile/api-tokens) ->
  Create token -> Custom, rights (Read): Zone, DNS, Workers Scripts, Workers Routes, Cloudflare Pages, Workers R2
  Storage, D1, Registrar; add **DNS Edit** if you want Claude to create DNS records for new sites.
- **Hostinger**: hPanel -> Profile -> API -> new token.
- **Vercel**: [vercel.com/account/settings/tokens](https://vercel.com/account/settings/tokens) -> Create token, scope
  "Full account" to see every team (Vercel has no read-only token: Harness only reads).
- **Netlify**: User settings -> Applications -> Personal access tokens -> New access token.
- **Supabase**: [supabase.com/dashboard/account/tokens](https://supabase.com/dashboard/account/tokens) -> Generate
  new token.
- **GitHub Pages**: nothing more if the Git page already shows your repositories.

*Beta* means written from the provider's official API reference and tested against its documented answers, not yet
seen on a real account: if a line shows an error, ask Claude from that line (it sees the error) and tell us.

### My provider is not listed

- **Domains**: nothing is needed. Add the domain in **Domains -> Add a domain** (or ask Claude "watch the domain
  example.com"): its registrar, expiry date, DNS provider and host are read from public information, and it is
  linked to your server when it points to it. Alerts before expiry work the same.
- **A server** (OVH, DigitalOcean, Hetzner, Scaleway...): **Servers -> Connect a server**, it is read over SSH like any other.
- **A platform** (Render, Railway, Fly.io, Firebase, AWS...): its sites still show through their domains (the page
  says who hosts each address). Full support is planned provider by provider.

## Other servers

- **A Hostinger VPS** shows up by itself once the Hostinger key is in the vault, named **VPS Hostinger**. If it
  already accepts an SSH key of this server, Harness connects it on its own (the Hostinger API says which key, so
  nothing is tried blindly). Otherwise open it and click **Connect**: Harness adds its own key
  (`harness-maxxing@<this server>`) to the VPS' `root` account through your Hostinger key, then reads it. That is the
  only change the Infra page makes on a provider; you can remove the key in hPanel -> VPS -> SSH keys.
- **Any other server**: **Servers -> Connect a server** with its address, SSH user and port. If none of this
  server's keys is accepted there, the page gives you one line to run on that server, then **Try again**.
- On the page of a connected server (line **Settings**): change the **name shown** (the internal name, used in links, never changes) or
  **Disconnect** it (nothing changes on the server).
- From the terminal: `maxxing infra server connect <IP or Hostinger VPS id>`, `server rename NAME "Label"`.

Harness only reads the other servers (sites, ports and services, Docker, databases, buckets, disk, memory). The
server needs `python3` (every usual Linux has it).

### Run a topic on another server

A topic can run its sessions on one of these servers (off by default): a GPU machine, a client's server, wherever the
files are. In Sessions, the topic's **⋯** menu -> **Run on a server** (Infra page on): choose the server and the
folder there, **Test**, **Save**. Its sessions and scheduled jobs then run Claude Code on that server, in that folder,
over SSH; you follow and steer them here as usual (answers, tools, stop, steer). The topic's memory stays here and
goes with each turn.

- The server needs **Claude Code** (`claude`) and `python3`. It uses its own Claude sign-in; tick **Send my Claude
  sign-in** to use this server's instead (sent for the turn only, never written there). No other key of the vault is
  ever sent.
- Only Claude Code, in **Full access** or **Accept edits**: the sandbox, asking before actions, the browser and the
  devices live on this server, so a topic set to them is refused with the reason (never run with less protection).
  Agents always run on this server.
- From the terminal: `maxxing infra remote TOPIC SERVER FOLDER [--credentials]`, `--check`, `--off`.

## Statuses

- **OK** (green), **To check** (orange): a page answering 404, a certificate or a domain expiring soon, a DNS record
  pointing to another server than the one serving the site, a disk almost full, a failed backup...
- **Down** (red): no answer, a server error (5xx), an expired domain, a resource created by a recipe that cannot be
  found any more.

**Alerts** go to the notifications feed (and Telegram when its feed thread is on): a site or a server going down
and back up, a certificate expiring within 14 days, a domain expiring within 30 then 7 days (when not
auto-renewed).

## Hosting on this server

**New** on **Sites & apps** asks what you want to put online: a site or a ready-made app, one tile each. Click it, give a
name and an address (one click on a suggestion such as `blog.example.com`, built on your own domains), and create it.
What has a good default (project, branch, build command) waits under **Options**. The action runs in the background and
its progress shows in place of the form; you can leave the page, **Last actions** on the page of **This server** keeps
it. When it is done, **Open it** shows the new resource. Anything else: **Something else?** hands it to Claude.

- **Site**, from:
  - **a blank site**: `/srv/sites/<name>/` with a first page; put your files there (Files page, Claude, SFTP);
  - **a Git repository**: cloned into `/srv/sites/<name>/`, built with your command (`npm ci && npm run build`)
    and its folder published (`dist`, `build`...), both under **Options**. On its page: **Deploy now**, and in
    **Deployment** the branch, the build command and **Deploy on each push** (a GitHub webhook, shown once with its secret to paste in GitHub: repository ->
    Settings -> Webhooks);
  - **an existing folder** of this server, or **an app already running** (it listens on a port of `127.0.0.1`).

  Its address: on the address of Harness (`https://<your Harness address>/<name>/`, no DNS, sandboxed: see below) or
  its own address (`blog.example.com`, with the DNS record created on Cloudflare when the domain is there and the key
  may). A site served by a service of this server (systemd) gets its **Logs** and **Restart** on its page.
- **App**: one click on an app of the catalogue - **n8n, Uptime Kuma, Vaultwarden, Umami, Gitea, WordPress, Ghost,
  Nextcloud, Memos, Metabase** - or **your compose file** (any app with a Docker image). Docker is installed the
  first time. Its passwords are generated and kept in **Keys**. See [Apps](#apps).
- **Database** (tab **Data**): PostgreSQL (installed the first time, reachable from this server only), one database and one user,
  its address in **Keys** (`DB_<NAME>_URL`); or the **SQLite file** of an app, to see it here and back it up.
- **File storage**: an S3 bucket on this server (Garage, installed the first time), its keys in **Keys** (`S3_<NAME>_...`),
  optionally public at `https://<your Harness address>/<name>/`. For big public files Cloudflare R2 is often better.
- **E-mail address**: the [mail server page](32-mail.md#your-own-mail-server), opened by **Manage** in the tab **E-mail**.

The same in plain words to Claude ("put this folder online", "install Plausible on stats.example.com", "create a
database for my app"): it follows the same recipe (skill `maxxing-infra`, command `maxxing infra`), checked before it
is applied, and the result appears on the page.

**Sites on the address of Harness** run **isolated** (sandboxed): they can never touch Harness or your session (an app
behind such a path never receives your Harness cookie and cannot set one; hidden files like `.env` or `.git` are never
served; the workspace root, the code, the state folder and `.ssh` cannot be published). Perfect for pages, demos,
reports, static sites. An app with a login, a cart or cookies needs its **own address**.

### Backups

The page of a database, of a site made here or of an app made here has a **Backups** line:

- **Back up now**, and the list of copies kept (7 per resource, in `/var/backups/maxxing-db`, readable by root only);
- **Restore** a copy: you type its name to confirm, the current state is backed up first, then the database, the
  file or the folder is replaced (an app is stopped, restored, started again);
- **every night** at 3:30 (job "Infra: backups"): every database and every site made here; an app when you switch on
  **Every night** (it stops for the time of the copy, so that its own database files are consistent).

**Off the server**: backups on this server are lost with it. On **This server**'s page, **Backups off the server**
sends each new backup to a bucket elsewhere too (Cloudflare R2 or any S3), under `harness-backups/<server name>/`:
add its keys in **Settings -> Keys** as `S3_<NAME>_ACCESS_KEY_ID`, `S3_<NAME>_SECRET_ACCESS_KEY`, `S3_<NAME>_ENDPOINT`,
`S3_<NAME>_BUCKET` (and `S3_<NAME>_REGION`), pick it, **Test**, **Save**. A bucket of this same server is refused. Old
copies there are not removed: set a lifecycle rule on the bucket (for example "delete after 30 days"). A failed
backup or copy is in your notifications.

### Remove

**Remove** (at the bottom of the page of what Infra made here) says what goes, and you type the name to confirm. A
backup is made first, and nothing is removed when it fails. A site keeps its folder and an app keeps its folder (data,
settings) unless you tick **Also delete its data**; a PostgreSQL database is dropped with its user and its address in
Keys (its backups stay); a SQLite file is only forgotten; a bucket must be empty.

## Apps

**Sites & apps** also lists every container of this server (and of your other servers), grouped by app (one compose
project = one app). Its page shows its image and the memory it uses (**Details**). An app installed by Harness (**New**,
or `maxxing infra app add`) also gets:

- **Start**, **Stop**, **Restart**, and **Logs** (the last lines, shown in the page and refreshed while they are open).
  An app you stopped raises no alert; one that stops by itself does ("Down: …" in your notifications);
- **Update**: pulls the newest build of the same version (the catalogue follows a major version: `n8nio/n8n:2`,
  `ghost:6-alpine`) and restarts it;
- **Settings**: its variables (`.env`), saved then the app restarted; the generated passwords stay in Keys and are not
  shown. A value reaches the app as you type it, `$` and `#` included; between quotes, it follows the syntax of
  Compose (`"${OTHER}/media"` takes the value of `OTHER`);
- **Page in Harness**: the app shows inside Harness, as a page of the sidebar (an extension named `app-<name>`, which you
  can pin, rename or remove like any other). Harness tells the app's address that Harness may show it. Some apps still
  refuse to be shown inside another page, and a sign-in inside the page only works when the app and Harness share the
  same domain (`kuma.example.com` and `ui.example.com`): the page always has an **Open in a tab** button.

The rules every app follows (the catalogue already does; Claude adapts another app's compose file; the check refuses
what breaks them):

- **No port open to the internet**: the app listens on `127.0.0.1` only; it is reached through its HTTPS address
  (Caddy). This holds even though Docker bypasses the `ufw` firewall.
- **Its own folder**: `/srv/apps/<name>/compose.yaml`, `.env` (secrets, readable by root only, also kept in Keys as
  `APP_<NAME>_...`) and `data/` for everything the app stores. No hidden Docker volume: backing up or removing an app is
  a plain folder.
- **Pinned versions** (no `latest`), **a memory limit** (512 MB unless the app needs more), restarted after a reboot.
- **No access to the rest of the server**: no host network, no privileged container, no devices, no system folder,
  and not the Docker socket unless you agree (`--allow-socket`: it gives the app full control of the server).

Containers that Harness did not install are shown read-only: ask Claude to take one over the standard way to get the
buttons.

## In conversations

When Claude talks about resources, it adds a small `infra` block that the app shows live (status, link to the page):

````
```infra
site: shop.example.com
database: shop
```
````

Lines: `site`, `database`, `bucket`, `domain`, `server`, `worker`, `pages`, `id` (one resource each), or filters
`project: acme`, `kind: database`, `location: <server>`. Shown when the Infra page is on (otherwise the text stays).

## E-mail

The **E-mail** tab shows, domain by domain, where each address comes from and where its mail goes. It only reads:
nothing is created or changed at your providers. At its top, the mail server of this machine and its number of
mailboxes: **Manage** (or **Set up**) opens its page ([Mail server](32-mail.md#your-own-mail-server)).

- **This server**: every mailbox, alias and catch-all already made on the mail server of this machine (the
  `postmaster@` and `abuse@` aliases it makes by itself are not listed).
- **Mailboxes of the E-mail page**: address, IMAP / SMTP servers, last check (OK or the error, and when). Click one to
  open it on the E-mail page.
- **Cloudflare Email Routing**: for each zone, whether routing is on, and its rules: `contact@example.com -> you@gmail.com`,
  the rules handled by a Worker or dropped, and the catch-all. A destination not verified at Cloudflare is flagged.
- **Hostinger Email**: your e-mail plans, their mailboxes, aliases, forwarders and catch-alls ("No Hostinger e-mail
  plan" when there is none).
- **The chain**: each forward ends with **in the E-mail page** when the destination is one of your mailboxes there,
  else with **Add to the E-mail page**.
- **DNS health** of every domain that receives mail (folded when all is well: click **DNS OK**): MX, SPF (one record, under 10 lookups), DKIM (looked up on a few
  common selectors), DMARC (its policy), each problem with what to change, for example "No DMARC record: add a TXT
  record `_dmarc.example.com` `v=DMARC1; p=none; rua=mailto:you@example.com`". A subdomain without its own record
  follows the policy of its parent domain (its `sp=` when it has one): Harness says so, never suggests `p=none` there
  (it would weaken it) and never suggests lowering the parent's `p=`. An invalid parent record (two records, no `p=`)
  protects nothing, and Harness says so. An SPF record must end with `~all` or `-all` (its own, or the one of its
  `redirect=` target): `+all`, `?all` or no `all` at all are flagged, and so is an `include:` loop. The suggested SPF
  record covers the SMTP server of your mailboxes on that domain; when the sending service is not known, Harness says
  which `include:` to add instead of offering a record built from the MX alone. The report address is always on the
  same domain (one of your mailboxes there, else `dmarc@<domain>`): reports sent to another domain never arrive.

Providers are read again after 5 minutes, the DNS after an hour; **Refresh** reads everything now.

**Permission missing** on a Cloudflare zone: the token sees the zone but not its Email Routing. Add the permission
**Zone -> Email Routing Rules -> Read** for all zones to the Cloudflare token (Settings -> Keys; edit the token on
Cloudflare, the value does not change). The destination addresses need **Account -> Email Routing Addresses -> Read**.
Other mail providers (Migadu, Purelymail, Zoho, OVHcloud, cPanel hosts) are not read yet: their addresses still show
when they are on the E-mail page.

## Terminal

`maxxing infra status`, `maxxing infra list [--kind site] [--json]`, `maxxing infra refresh`, and the recipes:
`site add (--dir|--port|--new|--git URL [--branch --build --output])|deploy|remove|list`, `reserved` (the names a site
cannot take), `db install|create|sqlite|backup|remove`, `bucket install|create|remove`,
`app catalog|add (--from ID|--compose FILE)|update|start|stop|restart|logs|page|remove`,
`backup run|now|list|restore|nightly|remote`, `server connect|add|rename|remove|list`, `domain add|remove|list`,
`annotate`, and `maxxing infra mail [--refresh] [--json]` (the E-mail tab). See `maxxing infra --help` and the CLI reference.

## Safety of `infra.json`

The servers of `<workspace>/infra.json` are reached through `ssh` by the server itself, so Claude may not edit that
file (it is in the deny rules of every turn, like the folder settings); use `maxxing infra server add` or the page.
An entry written by hand that the CLI would refuse (odd user, host or key path) is ignored. One provider that does
not answer (Cloudflare, Hostinger, a server) only leaves its own section empty: checks and alerts of the rest go on.
