# Contract 11 — Security

This contract governs authentication and the session, authorization, input handling, transport and
headers, secrets, and dependencies, for an ASP.NET Core API with a React single-page app behind a
reverse proxy. Read it before you touch sign-in, sessions, cookies, API keys, single sign-on, an
authorization attribute, CORS, a security header, an upload, a secret or a package reference. A
violation of this contract is a bug with incident priority, not style feedback. The shape of the
HTTP boundary is Contract 10; who may see which rows is Contract 12; the gateway and the header
tier are Contract 13.

## 1. Authentication and the session

**The session**

1. A browser session **MUST** be backed by a server-side session record that is validated on every
   request, so that sign-out, deactivating a user and revoking a session take effect at once. The
   cookie may hold an opaque id or a signed token; either way the server-side record decides. A
   signed token trusted on its own until it expires cannot be revoked.
2. The session cookie **MUST** be `HttpOnly`, `Secure` on every request that is not local
   development, and `SameSite=Strict`. Relax to `Lax` only for a documented reason, such as a
   sign-in flow that must survive a cross-site navigation.
3. The credential **MUST NOT** be readable by JavaScript, and the frontend **MUST NOT** store one:
   no token in `localStorage`, `sessionStorage` or application state. Hold the count of such writes
   at zero.
4. The sign-in response **MUST NOT** carry the token in its body. It is written to the cookie
   only, and the response DTO has no token property. Check both the type and its serialised shape.
5. If the token is signed, the signing secret **MUST** be validated at start-up, before the host
   is built: the application refuses to start on a missing, short or placeholder secret (§5).
6. Passwords **MUST** be stored only as a salted, deliberately slow hash from a vetted library:
   PBKDF2-SHA256 at no fewer than 210,000 iterations, or Argon2id. Never a fast hash, and never
   your own construction.
7. Rotating refresh tokens with reuse detection are not required when rule 1 holds: there is no
   refresh-token family to detect reuse in. If you issue refresh tokens anyway, rotation and reuse
   detection are **MUST**.

*Enforce with:* a unit test of the cookie's attributes; a test of the sign-in response's type and
JSON; a lint rule or script that fails on a token written to browser storage; a start-up guard
with its own tests.

**Machine clients**

8. A machine client (a script, an integration, a test harness) **MUST** authenticate with a
   scoped API key, never with a user's password.
9. A key is a bearer secret with a recognisable prefix (for example `myapp_k_`), so the
   authentication scheme can route it and a secret scanner can find it. Only its hash is stored.
   It is shown once, when created.
10. A key is bound to the user who owns it and is **never wider than that user**. The owner's role
    policies still decide the ceiling. A revoked or expired key, or the key of a deactivated owner,
    authenticates nothing.
11. Scopes are deny-by-default for writes. For example, with scopes `read`, a feature scope and
    `admin`: any key may issue a safe method; an unsafe method needs `admin` or a scope the
    endpoint explicitly declares. A new endpoint therefore accepts writes only from admin keys
    until someone decides otherwise.
12. Session management, key management and password change **MUST** be cookie-only: they refuse
    every key, whatever its scope and whatever the method. A leaked key must not be able to mint
    another key or lock the owner out.
13. Scope enforcement lives in one place (one middleware or one authorization handler), and a test
    **MUST** prove it is registered in the real pipeline. Unit tests of the middleware prove what
    it decides, not that it runs.

**Single sign-on** (when offered)

14. A provider response (OIDC or SAML) **MUST** become a session only through a one-time ticket
    bound to the browser that started the sign-in, and only for an active user whose identity
    passes an allow rule, such as an allowed email domain. Test forged, tampered, replayed and
    misdirected responses.
15. An unknown identity **MUST NOT** become an account silently. It becomes an access request
    that an administrator approves. If automatic approval is offered, it is off by default and
    bounded: only into a tenant that every existing user at that email domain already shares,
    never with an administrator role (the settings save refuses that choice), and never for an
    identity whose request was declined.
16. When "require SSO" is on, every password route **MUST** refuse, for everyone except a
    break-glass administrator. Password sign-in, password reset and password change are all
    password routes.
17. Only an administrator may change the provider configuration, and the provider's client
    secret is stored as a secret (§5), never as plain configuration.

**Second factor** (when offered)

18. A two-factor secret, a pending code or challenge, and recovery codes are credentials. They
    **MUST NOT** appear in any API response after enrolment (§5), recovery codes are stored hashed
    and are single-use, and verification attempts are rate limited (§4).

**Cross-site request forgery and real-time connections**

19. Cookie authentication requires a CSRF defence. Unsafe methods driven by the cookie, and the
    endpoints that issue a session, **MUST** require evidence the browser will not attach to a
    cross-site request: a custom header such as `X-Requested-With`, or an antiforgery token. A
    request whose `Sec-Fetch-Site` is `cross-site` or `same-site` **MUST** be refused; `same-site`
    means a sibling host, which is not your origin.
20. The CSRF check **MUST** sit in the pipeline where it sees every cookie-driven request, and a
    test **MUST** pin that position.
21. WebSocket and SignalR endpoints **MUST** check `Origin` against the same policy as CORS,
    because a browser sends cookies on a cross-site WebSocket handshake. They **MUST** also require
    authorization. Do not read the origin check as the thing that protects a hub: asking where a
    handshake came from is not asking who is making it.

## 2. Authorization

1. Authorization is decided on the server, on **every mapped endpoint**, deny by default. Every
   endpoint carries authorization metadata or sits in a short list of deliberately anonymous
   endpoints with a written reason each. Contract 10 §6 describes the audit.
2. Know which of two states you are in, and pin it with a test:
   - **A fallback policy that requires an authenticated user.** A forgotten attribute then fails
     closed. This is the better default for a new application.
   - **No fallback policy.** An endpoint with no authorization metadata is then reachable
     unauthenticated, and the endpoint audit is all that stands between a forgotten attribute and
     an open endpoint. Assert that the fallback policy is null, so that adding one later is a
     deliberate change.
3. The audit's population **MUST** be the endpoint surface, not the controller list. Minimal-API
   maps, health probes, a metrics endpoint and hubs are endpoints too (Contract 10 §6 has the
   incident).
4. Authorizing the route is not authorizing the resource. An endpoint that accepts an id **MUST**
   also establish that the row belongs to the caller's tenant. Contract 12 owns that rule and its
   tests; without it, any authenticated user can read any tenant's row by guessing an id.
5. Role checks in the frontend are **UX only and never a boundary**. Hiding a button is not
   denying an action. If the frontend mirrors role names from the backend, generate the mirror or
   pin it with a test, and treat any reliance on it for protection as a defect.

## 3. Input handling

**Validation**

1. The backend **MUST** validate every request at the boundary (data annotations, a validator, or
   explicit checks in the handler), whatever the frontend already checked. Frontend validation is
   for the user's convenience.

**HTML and script injection**

2. React's default escaping is the defence. `dangerouslySetInnerHTML` **MUST NOT** be used. If the
   product must render user-supplied HTML, do it in one component, through a maintained sanitiser,
   as a recorded exception.
3. A direct DOM HTML write (`innerHTML` or `outerHTML` assignment, `insertAdjacentHTML`,
   `setHTMLUnsafe`, `createContextualFragment`, `document.write`, JSX `srcDoc`) **MUST NOT** appear
   outside a per-file allowlist, and each entry states why every interpolated value is safe.
4. Chart and grid libraries that take HTML strings (tooltips, cell renderers) are where this is
   missed. Every value interpolated into such a string **MUST** be escaped, including values that
   look like configuration: a tenant-editable currency symbol once reached a chart tooltip
   unescaped.

*Enforce with:* an ESLint `no-restricted-syntax` rule for the JSX attribute and the props-object
key, bare or quoted; a second rule for DOM HTML writes with the allowlist in the lint config; a
unit test on each HTML-string formatter. A new write inside an already-allowlisted file is caught
only by review.

**SQL**

5. **Every value that reaches the database is a parameter.** Turn the compiler diagnostic for
   interpolated raw SQL into an error (`EF1002` in `WarningsAsErrors`), so the raw-SQL APIs refuse
   string interpolation.
6. The rule is deliberately not "never build SQL". Some products build identifiers at run time,
   because a table or column name is data. A **value** is always a parameter. A dynamic
   **identifier** **MUST** come from the schema catalogue or an explicit allowlist, and be quoted
   by one shared helper, never taken from the request and concatenated.
7. If string literals must ever be escaped by hand, there **MUST** be one shared, tested helper,
   and the count of hand-rolled escape functions may only fall. An escape helper that handled the
   quote but not the backslash before it was an injection, found in exactly such a private copy.

**Uploads**

8. An upload **MUST** be checked on the server by an extension allowlist and a size cap (set at
   the application server and at the reverse proxy, Contract 13), and by its content: sniff the
   leading bytes rather than trusting the client's file name or MIME type.
9. A stored upload **MUST** have a generated name, never the client's, and **MUST** be stored
   outside the web root.
10. Keeping uploads under the web root and blocking the path with middleware order is not a
    substitute. It is one pipeline reorder from serving them.
11. A file served back to a user **SHOULD** go out with `Content-Disposition: attachment` and
    `X-Content-Type-Options: nosniff`, so a browser never renders an uploaded file as a page of
    your origin.

## 4. Transport and headers

1. **HTTPS everywhere, HSTS in production.** TLS termination, the HTTP-to-HTTPS redirect and
   `Strict-Transport-Security: max-age=31536000; includeSubDomains` belong to the edge
   (Contract 13). The backend behind it does neither, so the header is not sent twice.
2. **Security headers are set in one tier**, the gateway (Contract 13): a Content-Security-Policy
   with no `'unsafe-inline'` in `script-src` or `style-src` (a per-response nonce admits a
   necessary `<style>`), `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`,
   `Referrer-Policy: strict-origin-when-cross-origin` and a `Permissions-Policy`. The backend and
   the static-file container **MUST NOT** set their own copies, and the gateway drops any copy an
   upstream sends. `X-Frame-Options` and `X-XSS-Protection` are not needed alongside that policy.
3. Adding an origin to the CSP is a decision for the product owner, not for the developer who
   needs a script to load. Each origin is a party that can run code in, or receive data from,
   every user's session.
4. **CORS** **MUST** use an explicit origin list. Never any-origin together with credentials, and
   never a wildcard in production. A relaxation for local development is limited to the
   development environment and tested. `UseCors` runs before `UseAuthentication`; pin the order
   and the policy's shape with a test.
5. **Rate limiting** **MUST** cover the authentication endpoints (sign-in, password reset,
   second-factor verification, SSO callbacks) and expensive operations. Every anonymous endpoint
   that is not a GET **MUST** carry a named limiter and **MUST NOT** opt out of limiting;
   exceptions are listed with reasons. Pin the limiter's pipeline position with a test.
6. The limiter, the audit log and anything else that uses the client address **MUST** see the real
   client behind the proxy. Configure forwarded-headers trust for the gateway's actual address or
   network. One deployment left the trusted-proxy list at its loopback default, so the gateway's
   forwarded header was ignored and every user shared one rate-limit bucket: a single noisy client
   could lock everyone out of sign-in.
7. A forwarded address is only as trustworthy as the hop that set it. Behind a CDN, take the
   client address from the CDN's own header only after verifying that the request came from the
   provider's published ranges. Otherwise the address is plausible, not attributable.

*Enforce with:* a script that requests each route through the gateway and compares the delivered
headers, one copy each; a pipeline test that the backend sets none; an endpoint-audit rule for
rule 5; tests of forwarded-header resolution with the deployed proxy configuration.

## 5. Secrets

1. No secret in source, in a tracked configuration file, in a container image or in a log. Secrets
   reach the process through the environment or a secret store at run time.
2. The application **MUST** refuse to start on an unusable secret (missing, too short, or a known
   placeholder), before the host is built. A test **MUST** assert that no tracked settings file
   contains a value that guard would accept. A real signing secret committed in a development
   settings file, and a default database password shipped in the base settings file, are the two
   forms this has taken.
3. A default credential in a tracked settings file is a secret in source, even when it is "only
   for development". Ship the key with no value.
4. Tracked test fixtures are source too. Recorded browser storage states holding live session
   tokens were once committed with an end-to-end suite.
5. A secret scanner (for example gitleaks) **MUST** run in CI over the commits each run is
   responsible for. When a secret is found in history, **rotate it**; rewriting history does not
   un-leak it. Start the scan range after the rotation commit, because a scanner that scans
   history that can never be clean can never be green, and a check that is always red is ignored.
6. Check the built image for secrets as well as the source tree.

**No user credential in an API response**

7. An action **MUST NOT** return the user or role entity, or anything that reaches one. It returns
   a DTO. In one application the role entity carried a navigation collection of its users, the
   request's database context had already filled it, and three ordinary user-management actions
   sent every loaded user's password hash to the caller.
8. No response schema may contain a field named for a password hash, a password-reset token, a
   two-factor secret, a pending two-factor code or challenge, or a recovery code. Keep the list of
   names in one place.
9. Settings entities that hold secrets (an SMTP password, a provider client secret) **MUST** have
   those fields blanked before they are returned.

*Enforce with:* a test that walks every response in the committed OpenAPI document (Contract 10)
and fails on a credential field name or an identity entity schema; a serialiser guard that refuses
to write the user entity; and, because a check that reads the spec cannot see an answer the spec
does not describe, an HTTP test of the user endpoints' real answers.

**Logs**

10. Credentials, tokens, session cookies, full `Authorization` headers and request bodies that may
    contain them **MUST NOT** reach a log (Contract 09).
11. Scrub centrally, at the one place the request log is written, not per endpoint. A query-string
    scrubber with a denylist of keys is the minimum.
12. A fixed denylist does not cover a **new** secret-bearing key until someone adds it. Adding a
    token to a URL therefore includes adding its key to the denylist. Better, keep secrets out of
    URLs altogether: URLs are logged by every hop.
13. The same leak happens in response bodies. An error message that echoes the request or the
    configuration echoes its secrets.

## 6. Dependencies

1. **Lockfile-exact installs.** npm: `npm ci` in CI and in the image build, never `npm install`.
   NuGet: commit `packages.lock.json` and restore in locked mode. Without it, two builds of one
   commit are not guaranteed to resolve the same package graph. Turning locked mode on changes how
   the build restores; land it as its own BUILD-class change.
2. **Automated updates** **MUST** be configured for npm, NuGet and CI actions (for example
   Dependabot, grouped weekly: minor and patch updates for packages, every update for actions
   referenced by major tag). A person merges them. Database images are left out; upgrading a store
   is a planned operation, not a merge.
3. **Vulnerability audit in CI.** npm: `npm audit` at a set severity. .NET:
   `dotnet list package --vulnerable --include-transitive`. A High or Critical advisory, direct or
   transitive, **MUST** fail the build; Low and Moderate print as warnings.
4. **Justify a new dependency.** Before adding a package, state the need, check that the platform
   or an existing dependency does not already cover it, and check that the package is actively
   maintained and has no known critical vulnerability.

## 7. Review triggers

Any change that touches §1 to §5 is high risk (Contract 01). It carries a short threat note saying
what could go wrong and what stops it, and negative-path tests are mandatory (Contract 04):

| Test | Proves |
|---|---|
| The denied request | An authenticated user without the permission gets 403 |
| The missing, invalid or revoked credential | 401, and nothing is done |
| The wrong-scope read | A read scoped to tenant B never returns tenant A's rows, and a read with no scope returns nothing rather than everything (Contract 12) |

A test that shows only the permitted path proves that the feature works, not that it is protected.

## How to adopt this contract

- Record your authentication design in one document: the session store, the cookie's name and
  lifetime, the password hash and its parameters, whether you offer API keys, single sign-on or a
  second factor. Subsections of §1 marked "when offered" apply only if you do.
- Decide between a fallback authorization policy and none (§2 rule 2), pin the choice with a test,
  and write the list of deliberately anonymous endpoints with reasons.
- Fill in your values: the API key prefix and scope vocabulary, the CORS origin list, the CSP
  origins and who approves a new one, the trusted proxy addresses, the upload extension allowlist
  and size cap.
- Turn these into checks first, because each is cheap and each has failed silently somewhere: the
  endpoint authorization audit, the cookie-attribute and no-token-in-response tests, the
  `EF1002`-as-error setting, the `dangerouslySetInnerHTML` lint rule, the secret scanner, and the
  two vulnerability audits. Declare them in `scripts/landing/gates.conf`.
- Then add the response-credential-field test over the OpenAPI document and the forwarded-header
  test against your real proxy configuration.
- Agree who is told, and how fast, when a rule here is found broken. This contract treats that as
  an incident.
