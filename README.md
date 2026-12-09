# Cookie Tool-Bot — Netflix / Spotify

A Telegram bot + CLI that turns raw cookies into **working login links**.

Drop in cookies in any format → it validates the session, pulls the account details,
builds **NFToken** one-click login links, extracts the session id, filters out dead
and expired cookies, and hands you clean exports.

---

## What it actually does

| Capability | Detail |
|---|---|
| **Multi-format import** | Netscape `cookies.txt`, Cookie-Editor / EditThisCookie JSON, Playwright `storageState`, flat `{"NetflixId": "..."}`, raw `name=value; …` header, `.zip` of per-account files |
| **Splits batches** | One file with 500 accounts → 500 independent sessions (grouped by `NetflixId` / `sp_dc`, companion cookies stay attached) |
| **Session validation** | Real request to `/account/membership`, detects login redirects, HTTP 401/403, rate limits |
| **NFToken** | Calls the `ios.prod.ftl.netflix.com` GraphQL token endpoint → `<https://netflix.com/?nftoken=…>` plus phone and TV variants |
| **Session id** | Emits the `NetflixId` / `sp_dc` value directly, plus a Netscape file & JSON to re-import the session anywhere |
| **Expiry filtering** | Local pass kills cookies whose `expirationDate` already passed — no wasted requests — then live validation catches the rest |
| **Account metadata** | Plan, country, profiles, member-since, next billing, price, payment, hold status, user guid |
| **Persistence** | SQLite. Everything is searchable later by plan / country / status / keyword |
| **Exports** | `.txt` (full · cookies-only · links-only), `.json`, `.csv`, `.zip` of Netscape files |
| **Headless verification** | Optional second opinion through **Obscura** (over CDP) or **Playwright** — injects cookies, opens the site, screenshots the result |
| **Rotating proxies** | Pulls free lists (proxifly, TheSpeedX, ProxyScrape, proxy-list.download), health-checks them in the background, then rotates a live proxy per check. Dead ones drop out automatically |
| **TV code sign-in** | Send the code your TV shows → pick the account → the bot approves it in a real browser and tells you what Netflix said |
| **Account picker** | `/accounts` lists every saved session; tap one for login links, cookies, recheck or TV approval |
| **Expiry filters** | Filter stored accounts by *expiring within N days*, *already expired*, *subscribed*, plan or keyword |
| **Rich cards** | Structured cards with headings, quotes and in-message login buttons (Bot API 10.1+), with premium emoji and a plain-HTML fallback |
| **Spotify** | `sp_dc` validation, plan/country/email, family-plan invite link |

---

## Quick start

```bash
cd nf-cookie-bot
cp .env.example .env
# put your bot token + your telegram id in .env
./run.sh
```

`run.sh` creates a virtualenv, installs dependencies and starts polling.

For TV-code sign-in (and the optional browser cross-check) install the browser layer too:

```bash
./.venv/bin/pip install -r requirements-browser.txt
playwright install chromium          # or set CHROMIUM_PATH to a system chromium
```

then in `.env`:

```
BROWSER=playwright
```

`nf-cookie-bot/tv8` is a client-rendered app, so approving a TV code needs a real
browser — with `BROWSER=none` the bot still returns NFToken TV links, it just
cannot confirm a code.

### 1. Get a bot token

Message [@BotFather](https://t.me/BotFather) → `/newbot` → copy the token into `BOT_TOKEN`.

### 2. Get your telegram id

Set `ADMIN_IDS` in `.env` to your numeric id so only you can use it.
Don't know it? Leave `ADMIN_IDS` empty, start the bot, send `/start` — it replies with your id.
Then put it in `.env` and restart.

> `ADMIN_IDS=123456789,987654321` — comma separated, no spaces needed.

---

## Using the bot

Send cookies as text, or upload `.txt` / `.json` / `.zip`.

```
NetflixId=xxxx; SecureNetflixId=yyyy; nfvdid=zzzz
```

You get back, per account:

```
✅ Netflix — ALIVE · active plan
📧 user@mail.com
🌍 US 🇺🇸
📦 Premium · 4 streams · UHD · $22.99
🔁 Next billing: 2026-01-14
👤 Profiles: Alex, Kids
🔑 NetflixId: 1234567890abcdef
🎟 NFToken: 8f3a…  (2h 58m)
```

…and inline buttons: **🖥️ PC login · 📱 Phone login · 📺 TV login · 📄 Export · 🔄 Recheck**.
Tapping a device button logs straight in — no password, no 2FA prompt.

### Commands

| Command | What it does |
|---|---|
| `/start` | Menu |
| `/check` | Paste cookies to check |
| `/accounts` | Every saved session, pickable — login links, cookies, recheck, TV approval |
| `/tvlogin` | Approve the code your TV is showing |
| `/nftoken` | Cookie in → NFToken links out (skips the metadata pass, fastest path) |
| `/filter` | Search saved sessions: service, alive/free/dead, subscribed, expiring ≤7d, expired, has-NFToken, plan, text |
| `/proxies` | Proxy pool status, refresh & re-test |
| `/export` | Re-export saved sessions in any format |
| `/stats` | Totals for your account |
| `/purge` | Delete everything stored for you |
| `/id` | Your telegram id |

### Batch behaviour

- Upload a `.zip` of per-account files → each file becomes its own session.
- One file with many sessions → split automatically, labelled `account-1`, `account-2`, …
- Progress bar while checking, then a summary: alive / free / dead / error.
- The first 5 live hits get full cards; everything live is auto-sent as `.txt` + Netscape `.zip`.

---

## Cookie formats accepted

**Netscape** (`samples/netscape.txt`)
```
.netflix.com	TRUE	/	TRUE	1893456000	NetflixId	VALUE
```

**Cookie-Editor JSON** (`samples/cookie-editor.json`)
```json
[{"domain":".netflix.com","name":"NetflixId","value":"…","expirationDate":1893456000}]
```

**Raw header** (`samples/raw-header.txt`)
```
NetflixId=…; SecureNetflixId=…; nfvdid=…
```

**Flat JSON** (`samples/spotify.json`)
```json
{"sp_dc": "…", "sp_key": "…"}
```

Values are URL-decoded automatically (`%3D` → `=`), `#HttpOnly_` prefixes are handled,
and `expirationDate` in milliseconds is normalised to seconds.

---

## Headless verification (optional)

The HTTP checker is fast and enough for most cases. When you want a second opinion —
anti-bot pages, ambiguous responses, or visual proof — enable a real browser.

### With Obscura

[Obscura](https://github.com/h4ckf0r0day/obscura) is CDP-compatible, so Playwright can
attach to it without any other adapter.

```bash
pip install -r requirements-browser.txt
# start obscura with a CDP endpoint on 9222, then:
BROWSER=obscura
OBSCURA_CDP=http://127.0.0.1:9222
BROWSER_VERIFY=alive      # off | alive | all
```

### With plain Playwright

```bash
pip install -r requirements-browser.txt
playwright install chromium
BROWSER=playwright
```

Every result card then gets a **🌐 Browser verify** button: it injects the cookies into a
fresh context, opens the site, and reports *logged in / not logged in* with a screenshot.

`BROWSER_VERIFY` also lets it run automatically: `alive` re-checks live hits, `all` checks
everything (slower).

---

## Proxies

Three modes, `PROXY_MODE` in `.env`:

| Mode | Behaviour |
|---|---|
| `rotate` (default) | Pulls the public free lists, health-checks them, rotates a live proxy per check |
| `single` | Only the proxies you supply below |
| `none` | Direct connection |

**Where `rotate` pulls from** (all plain text, re-fetched every `PROXY_REFRESH` seconds):

- `proxifly/free-proxy-list` — mixed schemes
- `TheSpeedX/PROXY-List` — http / socks5
- `ProxyScrape`, `proxy-list.download` — extra http lists

Every candidate is probed against `PROXY_CHECK_URL` before it is used; a proxy that
fails three times in a row is dropped from rotation. If the pool ends up empty the
check simply goes direct, so a dead list never blocks a batch.

**The two repos that are not lists:**

- `oxylabs/free-proxy-list` — that repo is a sign-up product, not a scrapeable list.
  Point the bot at *your own* Oxylabs credentials instead: `OXYLABS_HOST`, `OXYLABS_PORT`,
  `OXYLABS_USER`, `OXYLABS_PASS`.
- `snail007/goproxy` — a proxy *server*, not a list. Run it and set `GOPROXY_URL`,
  the bot will use it as a single proxy.

**Your own lists**, either through `proxies.txt` (one per line) or `CUSTOM_PROXIES`:

```
http://user:pass@1.2.3.4:8080
socks5://user:pass@5.6.7.8:1080
9.9.9.9:3128
```

socks4/socks5 work when `aiohttp-socks` is installed (it is in `requirements.txt`).
`TRUST_ENV=yes` additionally respects `HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY`
from the environment.

---

## CLI (no Telegram)

```bash
python cli.py cookies/                          # whole folder
python cli.py combo.txt --nftoken               # batch file + login links
python cli.py one.json --json-out hits.json     # single account, json out
python cli.py cookies/ --expired-only           # just list locally expired ones
```

Outputs `results.txt` by default, prints one line per account.

---

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `BOT_TOKEN` | — | **required**, from BotFather |
| `ADMIN_IDS` | empty | allowed telegram ids; empty = anyone |
| `CONCURRENCY` | `20` | parallel checks (cap 100) |
| `REQUEST_TIMEOUT` | `25` | seconds per request |
| `NFTOKEN` | `yes` | build login links for paid sessions |
| `NFTOKEN_FOR_FREE` | `no` | also for logged-in-but-no-plan sessions |
| `MAX_BUNDLES` | `300` | cap per upload |
| `MAX_FILE_BYTES` | `5 MB` | per file inside a zip |
| `DB_PATH` | `data/bot.db` | SQLite location |
| `PROXY_FILE` | `proxies.txt` | proxy list |
| `TRUST_ENV` | `yes` | honour proxy env vars |
| `BROWSER` | `none` | `none` / `obscura` / `playwright` |
| `BROWSER_VERIFY` | `off` | `off` / `alive` / `all` |
| `OBSCURA_CDP` | `http://127.0.0.1:9222` | Obscura endpoint |

---

## Hosting

### systemd (recommended)

```bash
sudo cp deploy/cookie-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cookie-bot
journalctl -u cookie-bot -f
```

Edit `User=` / `WorkingDirectory=` in the unit file to match your paths first.

### Docker

```bash
docker compose up -d --build
docker compose logs -f
```

`data/` is mounted as a volume so the database survives rebuilds.

---

## Project layout

```
nf-cookie-bot/
├── bot.py                  # telegram handlers, menus, batch flow
├── cli.py                  # shell runner
├── core/
│   ├── cookies.py          # parsing + bundle splitting + expiry filter
│   ├── netflix.py          # session check, account parsing, NFToken
│   ├── spotify.py          # sp_dc validation, family invite
│   ├── browser.py          # Obscura / Playwright verify + TV code entry
│   ├── checker.py          # concurrency, retries, proxy rotation
│   ├── proxies.py          # free-list pool: fetch, probe, rotate, retire
│   ├── tvlogin.py          # TV code approval (browser first, http fallback)
│   ├── rich.py             # rich-message cards + in-message buttons
│   ├── emoji.py            # premium emoji ids with unicode fallback
│   ├── store.py            # SQLite persistence + search + expiry filters
│   ├── exporter.py         # txt / json / csv / netscape zip
│   ├── formatting.py       # plain-HTML cards (fallback rendering)
│   └── models.py           # Cookie, Bundle, CheckResult
├── tests/
│   ├── smoke.py            # 51 offline checks (parsing, proxies, tv, store)
│   └── flow.py             # 27 handler-flow checks against a fake Bot API
├── samples/                # example inputs in every supported format
├── deploy/cookie-bot.service
├── Dockerfile / docker-compose.yml
└── .env.example
```

---

## What was actually verified

Run here, not assumed:

- **51 unit checks** — every import format, multi-account splitting, HttpOnly handling,
  expiry filtering, all 6 export formats, proxy list parsing, proxy probe/rotation/retire,
  TV code normalisation and response classification, rich-card serialisation, SQLite filters.
- **27 handler checks** (`tests/flow.py`) — menus, account picker, per-account card,
  cookie export, the whole TV state machine, all filters, all six exports, rich fallback,
  driven through a fake Bot API session.
- **Live Netflix check** — a fake `NetflixId` correctly comes back `DEAD · redirected to login`.
- **Live TV pairing** — the browser path opened netflix.com/tv8, filled the code field and
  Netflix itself answered *"That code was incorrect. Please try again."* (screenshot checked).
  That proves the flow end to end on a wrong code; an actual approval needs a real cookie.
- **Proxy probe** — validated against a local proxy harness: only the reachable proxy is
  handed out, and three reported failures retire it.

Not verified here: a successful NFToken from a live paid cookie, and a successful TV
approval — both need one real account. `BROWSER=none` builds skip the TV confirmation.

---

## Notes & limits

- **NFToken links expire in ~3 hours** and are meant for a single login. Generate them
  when you need them, not in bulk for later.
- **Spotify** has no token-login equivalent — you get the validated `sp_dc` session cookie,
  the Netscape/JSON file to import into your browser, plus the family invite link when the
  plan is a family one.
- Plan / billing fields come from the localised account page, so the wording follows the
  account's language (a Turkish account shows Turkish plan names).
- A cookie that works in a browser can still fail from a datacenter IP — Netflix challenges
  those. Use residential proxies if you see mass DEADs.
- `FREE` means the session is valid but there is no paid plan: the cookie is real, the
  account just isn't subscribed. NFToken is generated for those only with `NFTOKEN_FOR_FREE=yes`.
- Everything is stored locally in `data/bot.db`. `/purge` deletes your rows.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `BOT_TOKEN is missing` | `.env` not created or token empty |
| Bot silent | another instance polling the same token, or not in `ADMIN_IDS` |
| Everything DEAD instantly | IP blocked by Netflix — add residential proxies |
| `network: ClientConnectorDNSError` | no outbound DNS in that environment — check proxy / `TRUST_ENV` |
| `429` on many accounts | lower `CONCURRENCY`, add proxies |
| NFToken missing but account ALIVE | token endpoint refused that session — retry, or it's a free/extra-member account |
| Browser verify errors | backend not running — check `OBSCURA_CDP` or run `playwright install chromium` |
