# Hosting Axcess

Axcess is [local-first](./glossary.md#local-first), and by default it runs as
a single-user app on `127.0.0.1` with no sign-in. That's the right default,
but you can host it for yourself and a small team on an always-on machine with
a few minutes of setup. This is the runbook for that ("Path A").

> **Before you expose it to anything beyond `localhost`, read the
> [Security](#security) section.** The app has no per-user accounts; the
> shared-token guard below is what keeps a network-reachable instance
> from being wide open.

---

## What "hosting" means here, and the honest caveats

* **One crawl at a time.** The server tracks the running crawl in a
  single process-global (`crawl_state` in `server.py`). If two people
  start scans at once, the second is rejected until the first finishes.
  Fine for a coordinating team; not multi-tenant. (Lifting this is
  "Path B": replacing the global with the per-scan job queue.)
* **Heavy runtime.** Most checks need a real browser: axe-core and the
  keyboard, focus, zoom, motion and Click-Through checks run only on pages
  rendered in Chromium. So the host needs Playwright and Chromium installed
  (`make setup` does this). The optional AI checks also need an AI service
  that you run. One choice is an [Ollama](https://ollama.com) service with
  models pulled: `make fetch-models` pulls the vision models, and
  `make fetch-analyzer-models` pulls the recommended models for every AI
  check. The other is a llama.cpp server: set `AUDIT_MODEL_BACKEND=llama_cpp`
  and its address in `AUDIT_LLAMA_CPP_URL`, or its UNIX socket file in
  `AUDIT_LLAMA_CPP_SOCKET`. You can run without either (see
  [Running without an AI service](#running-without-an-ai-service)).
* **It's a crawler.** Anyone with access can point it at any URL. Keep
  access restricted to people you trust.

---

## Quick start (LAN, same network)

On the always-on machine, from the repo root:

```bash
# 1. One-time setup (deps, chromium, data dirs), if not already done.
make setup
make migrate

# 2. Pick a shared token so the instance isn't open on your LAN.
export AUDIT_ACCESS_TOKEN=$(openssl rand -hex 16)
echo "Your token: $AUDIT_ACCESS_TOKEN"   # share this with your team

# 3. Build the SPA once (served at /app/).
make frontend-build

# 4. Host it. Binds 0.0.0.0 so other devices on the LAN can reach it.
#    Without AUDIT_ACCESS_TOKEN it refuses to start.
make serve
```

Now anyone on the same network opens:

```
http://<machine-LAN-ip>:8765/app/?token=<the-token>
```

Find the machine's LAN IP with `ipconfig getifaddr en0` (macOS) or
`hostname -I` (Linux). The `?token=...` only needs to be pasted **once**:
the server sets a session cookie, so later navigation works without it.

A health check stays open without the token: `http://<machine-LAN-ip>:8765/health`.

---

## Reaching it off your network (Tailscale, recommended)

For team members who aren't on the same LAN, the cleanest path on your
own machine is [Tailscale](https://tailscale.com): a private mesh
network. No ports are exposed to the public internet, and only devices
you've added to your tailnet can connect.

```bash
# On the host machine:
#   1. Install Tailscale and sign in:  https://tailscale.com/download
#   2. Bring it up:
tailscale up
#   3. Note the machine's tailnet name / 100.x.y.z address:
tailscale ip -4
```

Run `make serve` as above. Team members (who've joined your tailnet)
reach it at:

```
http://<machine-tailscale-name>:8765/app/?token=<the-token>
```

Tailscale plus the access token gives you two independent layers: the
network is private, and even within it the token is required.

> **Avoid raw public port-forwarding.** Opening `8765` on your router to
> the internet exposes an unauthenticated-by-default crawler to the
> world. If you genuinely need a public URL, use a
> [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-apps/)
> with Cloudflare Access in front. That's closer to "Path C" territory
> and out of scope for this quick start.

---

## Security

| Layer | What it does | How |
|---|---|---|
| **Shared token** | Blocks every request without the token, except `/health` and the separate protected-scan APIs, which have their own checks. | `export AUDIT_ACCESS_TOKEN=...` before `make serve`. Without it, `make serve` (`audit serve` on an address other than this computer's) refuses to start. |
| **This computer only, without a token** | With no token set, the server answers only requests from this computer whose address names this computer (`localhost`, `127.0.0.1`, `::1`). Another device, or a web page using a look-alike name (DNS rebinding), is refused. | The default. |
| **A new key for each start, without a token** | Keeps out other people's accounts and programs on this computer. The server makes a random key when it starts and refuses a request without it, except `/health` and the separate protected-scan APIs. A browser gets in with a one-time link. Programs of the person who started it can read the key from `server.json` in the data folder; the file is removed when the server stops. | The default. `make run` and `audit serve` print the link, and `uv run axcess open` opens the app again. The desktop app does this by itself. |
| **Reports made with a sign-in stay out of programs** | A request with the token or the key in a header (a script, the `axcess` command, an AI agent) cannot use reports made with a sign-in. Browsers are not affected. | The default. To allow it: Settings, **Command and AI agents**. |
| **A record of changes** | Scans started and stopped, reports deleted and exported, statuses changed, and refused requests, with the time and whether it was the app, the `axcess` command, an AI agent or another program. It has no names of people: everyone shares one token. | Always on: `security-events.jsonl` in the log folder (`data/logs`). |
| **No changes from other websites** | A changing request (anything but GET, HEAD, OPTIONS) whose browser `Origin` is another site is refused, with or without the token. Programs that send no `Origin` (scripts, the command line) are not affected. | Always on. |
| **Private network** | Keeps the port off the public internet. | LAN-only, or Tailscale. |

The token can be supplied three ways (the middleware checks all):

* `?token=...` in the URL (sets a cookie so you only do this once),
* an `X-Access-Token: ...` request header (for API/CLI clients),
* an `Authorization: Bearer ...` header.

The comparison is constant-time, and a token with non-ASCII characters is refused rather than causing an error. The cookie is `HttpOnly` and
`SameSite=Lax`, and it is a session cookie (it clears when the browser
closes). Over HTTPS it is also `Secure`.

Behind a reverse proxy, forward the browser's `Host` header unchanged
(nginx: `proxy_set_header Host $host;`). The "no changes from other
websites" check compares the browser's `Origin` with `Host`; a proxy that
rewrites `Host` to `127.0.0.1:8765` makes every change look like it came
from another site, and the server refuses it with a 403.

Let the proxy pass requests of up to 16 MB (nginx:
`client_max_body_size 16m;`; without it, 1 MB). **Undo answer** in the page
inspector sends about 130 bytes for each answer it puts back, and one answer
can change thousands of repeats.

**This is deliberately a simple gate, not a multi-user auth system.**
It stops a network-reachable instance from being wide open. It does
*not* give people separate accounts, separate data, or audit logs;
that's Path B/C.

### Outbound links

The app makes no outbound request of its own beyond the site being
scanned and, when the AI checks are used, the AI service it is configured
for: Ollama (by default `http://localhost:11434`) or a llama.cpp server.
The one outbound *link* is **Give feedback** in the top bar, which
opens a hosted Asana form in a new tab. It carries no scan data (the form receives only
what the person types into it), and nothing happens until someone
clicks it. In the packaged desktop app the Electron shell hands
http(s) links to the system browser rather than opening a window
inside the app; see [Desktop app](./desktop-app.md).

### Framing headers behind a proxy

**Compare reports** shows two reports side by side. Each side is one of
Axcess's own pages in a frame (an `<iframe>`) from the same address. The
server sends no header that limits framing. If you put Axcess behind a
reverse proxy, the proxy must let Axcess frame its own pages:

* do not send `X-Frame-Options: DENY`; send `SAMEORIGIN`, or nothing;
* do not send `Content-Security-Policy: frame-ancestors 'none'`; use
  `frame-ancestors 'self'`, or leave it out.

With `DENY` or `'none'`, both sides of Compare reports stay blank. The
rest of the app still works. `SAMEORIGIN` and `'self'` still stop other
websites from framing Axcess. The desktop app sets its own policy, with
`frame-ancestors 'self'`.

## Protected authenticated scans are a separate deployment

The LAN/Tailscale and shared-token setup above is for **public scans only**.
It does not authorize a person to view protected evidence or a companion to
use an authenticated browser session. Do not enable protected scans on this
quick-start deployment.

Local login scans (the **Site with a login or 2FA** tab) are not available to
team members either: they run only in a browser on the host machine itself.

Protected scans require a U-M-approved identity-aware proxy with group claims,
short-lived signed identity assertions, mTLS termination and certificate
binding for each companion, a managed KMS/secret manager, and a private HTTPS
service path. The stock local development KMS adapter is not production key
management, and `AUDIT_ACCESS_TOKEN` is never a protected-report credential.

Protected deployments must also set the administrator-owned
`AUDIT_PROTECTED_KMS_VAULT_FACTORY` and schedule `audit protected-maintenance`
with catch-up and failure alerting; this performs the required seven-day
KMS-backed evidence crypto-erasure even when the web process has been offline.
See [the retention runbook for protected scans](./internal/protected-scans.md#required-retention-maintenance).

Set `AUDIT_PROTECTED_PUBLIC_ORIGIN` to the exact external HTTPS origin served
by that proxy. It is the authoritative browser Origin and companion-command
origin for protected operations; Axcess does not derive either from `Host`,
`Forwarded`, or `X-Forwarded-*` request headers.

The proxy must strip all client-supplied protected identity/JTI/signature and
companion-mTLS headers, then inject its verified values. It must mint a fresh
high-entropy JTI/nonce and HMAC assertion for every state-changing protected
browser request. On `/api/agents/*`, it must additionally HMAC-sign its
verified mTLS assertion with the separate
`AUDIT_PROTECTED_AGENT_PROXY_HMAC_SECRET`; Axcess rejects unsigned
`X-SSL-Client-*` headers. See [Protected scans](./internal/protected-scans.md)
for the exact method/path/timestamp/verification/fingerprint signing format.

Read [Protected scans](./internal/protected-scans.md) before deploying or
piloting this mode. It contains the required proxy header-stripping rules,
companion setup, egress boundary, retention/crypto-erasure model, and manual
WCAG 3.3.8 authentication review. Run a staging pilot with the target owner and
U-M security team before approving a production target.

---

## Running without an AI service

You can skip the local AI service: its models are large downloads and add
time to every page. Without it, Axcess still renders pages and runs axe-core,
Siteimprove Alfa (if installed), the keyboard, focus, zoom, and Click-Through
checks, and [OCR](./glossary.md#ocr) with Tesseract.

In the New scan form, the switches that use a model are already off. You find
them under **Local AI checks**: **Compare image text with alt text (vision
model)** and **AI review of wording**. **Check motion and animation** is off
too. Only its reading-order part uses the vision model. **Read text inside
images (OCR)** stays on, because it needs no model. The same switches are off
by default on the command line.

If the AI service isn't reachable when a scan starts, Axcess logs a warning
and continues without those checks. The report's **What was checked** table shows
whether the vision model, the wording check, and the motion and reading-order
check ran.

AI fix suggestions are off by default and also need the AI service. When
they are on and it is not reachable, the page details show one note saying so;
everything else works. See [AI fix suggestions](./ai-suggestions.md).

---

## Keeping it running (autostart)

`make serve` runs in the foreground. To keep it up across reboots:

**macOS (launchd):** create `~/Library/LaunchAgents/com.aa.serve.plist`
pointing at a small wrapper script that exports `AUDIT_ACCESS_TOKEN` and
runs `make serve` in the repo dir, then `launchctl load` it.

**Linux (systemd user service):** a `~/.config/systemd/user/aa.service`
with `Environment=AUDIT_ACCESS_TOKEN=...`, `WorkingDirectory=<repo>`,
`ExecStart=/usr/bin/make serve`, then `systemctl --user enable --now aa`.

**Simplest:** run it inside `tmux`/`screen` so it survives your SSH
session disconnecting:

```bash
tmux new -s aa
export AUDIT_ACCESS_TOKEN=...
make serve
# detach with Ctrl-b d; reattach with `tmux attach -t aa`
```

---

## Upgrading later (Path B / C)

When one-crawl-at-a-time or the shared token stops being enough:

* **Path B (internal multi-user):** replace the process-global
  `crawl_state` with the SQLite-backed per-scan job queue the schema
  already supports, and swap the shared token for real accounts.
* **Path C (public SaaS):** add tenant isolation, per-user quotas, abuse
  controls on the crawler, and a hosted-GPU or cloud-LLM story to
  replace the local AI service.

Both are real projects, not settings you can change, because much of Axcess
depends on running on one computer. The quick start above covers what most
teams need.
