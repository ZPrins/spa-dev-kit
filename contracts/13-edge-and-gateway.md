# Contract 13 — Edge and Gateway

How traffic reaches the application: the reverse proxy, TLS, routing, and the edge's share of the
security posture. It assumes an nginx (or equivalent) gateway in front of an ASP.NET Core API and a
static React build, possibly behind a CDN or a tunnel. The examples are nginx; the rules hold under
any proxy. Read it before changing a gateway config, anything in the deploy folder, a `*.conf`, a
cache or security header, or a proxy timeout.

---

## 1. The configurations

List every proxy configuration the product has, in one table in the repository, and keep it
current. A typical set:

| Config | Role |
|---|---|
| Production gateway | Terminates TLS; port 80 redirects to 443; proxies `/api/` to the API and the rest to the frontend |
| Tunnel or CDN gateway | Receives plain HTTP from a tunnel that terminated TLS at its own edge |
| Frontend container config | Serves the static build behind the gateway; cache headers only |
| Test or proof-stack gateway | A trimmed copy used by an integration test |

Also list the routes that stream (WebSocket or SignalR hubs, server-sent events), by path. Count
them before writing a rule that scopes to streaming routes: a rule written for "the hub" misses the
second and third.

## 2. One config, rendered per environment — MUST

- There **MUST** be **one gateway configuration source**, templated per environment with variables
  for port, TLS mode and upstream names. Sibling copies kept in step by a "changes here should be
  mirrored there" comment are banned. That comment is exactly the mechanism that fails: in one
  product a static-file route existed in two of three copies, and one gateway set four security
  headers while its sibling set none.
- Until the single source exists, **change one config and check the others**: every gateway change
  is made against the full list in §1, and the change note says which configs were examined and
  which needed nothing.
- The gateway config **MUST** live in the repository and deploy through the same pipeline as the
  application (Contract 03). No hand-edited config on servers.
- **A config bind-mounted from a working checkout is not deployed, it is merely present.** It goes
  live on the next gateway reload, whatever branch that checkout is on, outside any deploy; and
  rolling the application back does not roll it back. Likewise a change to a published port or a
  mount takes effect only when the gateway container is recreated. So "merged" does not mean "in
  force": check the running gateway (`nginx -T` inside the container, `docker port <gateway>`).
  The config **SHOULD** be built into the gateway image or copied from the deployed revision, so
  that the config in force is the one the deploy names.

*Enforce with:* a CI step that renders every config (templates expanded, includes inlined), runs
`nginx -t` on each, and diffs the renderings against a checked-in baseline. That makes drift
visible; only the single source removes it.

## 3. Environment isolation is absolute — MUST

No environment may route externally reachable traffic to a process of another environment. There is
no "temporary" proxy from a public-facing frontend to a development backend.

The lesson: a retired public config did exactly that, proxying internet traffic to a development
backend on the host, and survived as "a rollback" long after live traffic had moved. An environment
kept for rollback is still an environment: it is either safe to serve or it is deleted. Roll back
by deploying the previous revision, not by keeping an old route alive.

This rule governs **traffic**. Whether environments share a database is a separate decision
(Contract 07); do not read this rule as settling it either way.

## 4. Routing rules — MUST

1. **Two health endpoints, distinct jobs.** `/healthz` is the gateway's own liveness, answered by
   the proxy without touching an upstream; container healthchecks depend on it being cheap.
   `/health` proxies to the API (Contract 09). Route `/health` as a **prefix**, not an exact match.
   The failure this prevents: an unrouted health path falls through to the SPA fallback and answers
   200 `text/html` while the API is down. It happened with `location = /health`: the sub-paths
   (`/health/schema` and the like) fell through to the app shell and reported healthy.

   ```nginx
   location = /healthz { access_log off; return 200 "ok\n"; }
   location /health    { proxy_pass http://api; }
   ```

2. **The metrics endpoint is not reachable from the edge.** A scrape endpoint such as `/metrics` is
   unauthenticated by collector convention and publishes operational internals. Collectors reach it
   on the internal network only; the gateway returns 404 for it.

3. **"No route" is 404, never the app shell.** Asset-like and data namespaces (`/uploads/`,
   `/assets/`, downloadable files, map tiles, anything a client interprets by content type) return
   404 on a miss. An SPA fallback that serves `index.html` with status 200 for a missing file turns
   absent data into corrupt downloads and lying uptime checks. In one case a client library was
   handed HTML to parse as a binary archive and rendered nothing.

   ```nginx
   location /assets/  { try_files $uri =404; }
   location /uploads/ { try_files $uri =404; }
   location /         { try_files $uri /index.html; }
   ```

4. **The SPA fallback applies only to navigations.** The app shell (`index.html`) is `no-store`;
   content-hashed build assets are `public, max-age=31536000, immutable`.

5. **Cache headers are never attached to error responses.** Cache directives apply to success
   responses only; security headers apply to every response, including errors. The two header
   classes have opposite scope, so **never configure them with one mechanism**. In nginx that
   means: `always` on a security header, and **never `always` on a caching directive**. The lesson:
   a 404 for a hashed asset once went out marked `immutable, max-age=31536000`, and the CDN pinned
   it.

   ```nginx
   add_header Cache-Control "public, max-age=31536000, immutable";    # no `always`
   add_header X-Content-Type-Options "nosniff" always;                # every response
   ```

*Enforce with:* a script over the rendered configs that fails when `/healthz` is not answered by
the gateway, when `/health` is an exact match, when `/metrics` is routed, when an asset namespace
can fall back to the shell, or when a cacheable `Cache-Control` (`immutable`, `public`, a non-zero
`max-age`) is set with `always`. After a deploy, a smoke script that requests those paths on the
running gateway and checks the status and content type.

## 5. Security posture at the edge — MUST

- **Security headers are set in exactly one tier: the edge.** Two tiers means duplicates and two
  places that must agree. Keep them in one include file used by every gateway. Two nginx facts
  shape it. A location that declares any `add_header` of its own does not inherit the server-level
  ones, so the include is repeated in each such location. And an upstream can become a second tier
  by accident, so the include also drops any copy the API or frontend container sends
  (`proxy_hide_header`). The API and the frontend container set none. See Contract 11 for what the
  headers must say.
- **A Content-Security-Policy with nonces or hashes**, no `'unsafe-inline'` in `script-src` or
  `style-src`, plus `nosniff`, `Referrer-Policy`, and `frame-ancestors` through the CSP. Do not send
  obsolete headers (`X-XSS-Protection`; `X-Frame-Options` once `frame-ancestors` is set). HSTS on
  every environment a browser reaches over HTTPS, including one where a CDN terminates the TLS.
  Where inline `<style>` is needed, use a per-response nonce: the gateway writes it into the shell
  in place of a placeholder the build stamps (Vite's `html.cspNonce`), and code that injects a
  `<style>` at run time reads it from the `<meta property="csp-nonce">` tag. The shell is
  `no-store`, so no cache hands one response's nonce to another. A new origin in the CSP is a
  security review, not a config tweak (Contract 11).
- **The real client IP comes from a header you can trust.** Behind a CDN that is the CDN's own
  header (for example `CF-Connecting-IP`), accepted only from the provider's published address
  ranges. In the API, configure forwarded headers with the gateway's network as a known network so
  `X-Forwarded-For` from the gateway is honoured and from anyone else is ignored. The symptom when
  this is wrong: every login is recorded with the gateway's or the tunnel daemon's address, and all
  clients share one rate-limit bucket.
- **`X-Forwarded-Proto` reflects the *external* scheme.** Where the gateway terminates TLS it is
  `$scheme`. Where a tunnel or CDN delivers plain HTTP it is set explicitly to `https`, with the
  reason in a comment. That is only true if nothing else can reach the port: a plain-HTTP gateway
  port behind a tunnel **MUST** be bound to loopback or the internal network, or a direct caller on
  plain HTTP is also told its request was secure.
- **Request body caps and rate limits exist at the edge as well as in the app**: defence in depth,
  and the edge answers cheaper. Set a body cap (`client_max_body_size`) on every config that fronts
  the API, sized to the largest legitimate upload; a container that only serves static files needs
  none. Add an edge rate limit only once the client IP above is trustworthy. A limiter keyed on the
  tunnel's address limits everyone at once.
- **The gateway changes what the API wrote.** nginx strips trailing whitespace from a response
  header value, so a header the API emits with a stray trailing space never reaches a client that
  way. A defect report once claimed such a header "ships to every client"; it did not, and the claim
  stood for a week because the only test read the API directly. Assert on what the gateway
  delivers, and before claiming a header change reaches users, read the header at the gateway as
  well as at the API. Some HTTP libraries trim header whitespace too, so read the raw response when
  a byte matters.

*Enforce with:* an integration check that boots each gateway over a stub upstream which sends a
rogue copy of every security header, requests a set of routes (shell, asset, API, a 404, an error),
and compares the delivered headers, duplicates included, with a checked-in expectation. A change to
that file is then a visible change to what clients receive. Add a test that the shell's nonce
equals the header's and differs between two requests.

## 6. Streaming and timeouts — MUST

- Long timeouts and unbuffered proxying apply **only to routes that stream** (WebSocket or SignalR
  hubs, server-sent events), scoped to those paths (§1). Everything else keeps default timeouts.
- An API request that needs an hour is a background job (Contract 06) wearing a request costume. A
  blanket long timeout on all of `/api/` hides that defect and removes slow-client protection.
- **A long-running request needs a deliberate read timeout.** If the product has requests that
  legitimately outlast the default (a large upload, an export, a report build) and they are not yet
  queued, **decide the timeout once and write it down** beside the directive: the value, which
  requests need it, and what would let it come down. Hold every gateway config to that one value. A
  timeout that differs between configs, or that someone lowers to tidy up, breaks a real request in
  one environment only. The fix for a large value is at the other end: queue the long work, then
  scope the long timeout to the streaming paths.
- Know the limits in front of the gateway. A CDN or tunnel commonly cuts a request after a fixed
  time (100 seconds on one widely used CDN) whatever the gateway allows, so a request that works on a
  direct environment can fail behind the CDN.

*Enforce with:* a check over the rendered configs that the read timeout on `/api/` equals the
documented value in every config, with any per-config exception named and reasoned.

## 7. TLS

- **Where the gateway terminates TLS:** certificates renewed automatically (the ACME challenge path
  routed to its webroot), TLS 1.2 and 1.3 only, port 80 redirecting to 443, HSTS set.
- **Where a tunnel or CDN terminates TLS:** the gateway terminates none and performs no HTTPS
  redirect, because the tunnel did both at its edge and delivers plain HTTP. That **MUST** be a
  deliberate choice stated in the config file's header, never a half-configured default. The API
  then relies on `X-Forwarded-Proto` (§5) for its own HTTPS behaviour.
- State which case each config in §1 is.

## 8. Definition of Done for a gateway change

In addition to Contract 04:

1. `nginx -t` on every config touched, and the other configs in §1 checked for the same change.
2. The post-deploy smoke check of §4 run against the running gateway, after confirming the running
   gateway has the new config (§2). Deploys follow Contract 03.
3. A streaming connection checked by hand. A connected-but-silent hub is worse than none: clients
   stand their polling fallback down on the strength of the connection.
4. For any caching change, §4 rule 5 re-checked explicitly: request a missing asset and read its
   response headers.
5. For any header change, the delivered headers compared on a success, a 404 and an API error.

## How to adopt this contract

- Fill in §1: every proxy config in the repository with its role, and every streaming route by path.
- Decide and record the API read timeout (§6) and the body cap (§5), each with its reason, and which
  TLS case (§7) each environment is.
- Record how the config reaches the running gateway (built into the image, or mounted) and
  therefore what puts a change in force: a deploy, a reload, or a container recreate.
- If more than one gateway config exists, plan the move to a single templated source; until then,
  render and diff them in CI.
- Checks worth writing first: `nginx -t` on every rendered config; the rendered-config script for
  health routing, `/metrics`, 404-on-miss and no `always` on a cache directive; then the
  delivered-headers comparison. Declare them in `scripts/landing/gates.conf`.
