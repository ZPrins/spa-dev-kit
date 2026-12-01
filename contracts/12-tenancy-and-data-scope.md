# Contract 12 — Tenancy and Data Scope

Which tenant's rows a code path may read or write. **This contract applies only to a product that
holds more than one tenant's data in one database. A single-tenant product can skip it**, and
should say so in its README so nobody imports half of it later. "Tenant" is the neutral word here;
your product may call it a company, an organisation or a workspace. Read this before touching any
endpoint, query, job or cache that handles tenant-owned data. Authentication and authorization
mechanics are in Contract 11, caching mechanics in Contract 05, table design and migrations in
Contract 07, page-level scope in Contract 08. This contract outranks the others where they
conflict: a fast, well-tested path that returns another tenant's rows is wrong.

---

## 1. The model

Write the model down before writing code against it. A team that imports "the usual" tenancy rules
without stating its own model ends up with two models in one codebase.

- **Scope is a type with three states, never a nullable string.** `Unspecified` admits nothing.
  `All` admits everything and **MUST** be written out at the call site. `For(tenant)` admits that
  tenant's rows (plus shared rows, if the product has them: §3). A blank or missing tenant is
  `Unspecified`, never `All`. That distinction is the whole point of the type: with a nullable
  string, "no tenant given" and "every tenant" are the same value, and the widening bug that
  follows shipped four separate times in one product before the type existed.
- **Scope is established once, at the request boundary, and carried.** One component resolves the
  tenant for a request (from the authenticated principal, or from a tenant the client names and the
  server verifies: §8), and everything below receives the resolved scope. Code deep in a service or
  repository **MUST NOT** re-derive the tenant from a query value, a header or a request body. Two
  resolutions of the same request will eventually disagree.
- **State where the tenant comes from.** Either the token carries it, or the client names it per
  request (a `tenant` query value, a header, a route value) and the boundary validates it. Both
  work; a mixture decided per endpoint does not.
- **State what an untagged row means** (§3), and whether any data is install-wide (users, settings,
  reference data) and so outside tenant scope altogether.

```csharp
// The shape, not a prescribed implementation.
public readonly record struct TenantScope
{
    public static TenantScope Unspecified { get; }          // admits nothing
    public static TenantScope All { get; }                  // admits everything; write it out
    public static TenantScope For(string tenant);           // throws on blank
    public bool Admits(string? rowTenant);
}
```

## 2. Scope is fail-closed — MUST

An unspecified scope admits nothing. A path that loses the tenant returns **empty**, not
everything. Two consequences follow, and both have cost real time:

- **An empty screen may be a scope miss, not missing data.** Check the scope first.
- **A probe, sweep, page load or benchmark that names no tenant measures nothing.** Its empty
  result reads as a pass, and its timing is the timing of returning zero rows.

### 2.1 Reads

- A list endpoint **MUST** return only rows the requested scope admits.
- **A read addressed by one row's id takes the scope too**, and **MUST** answer another tenant's
  row exactly as it answers an id that does not exist: a 404 where a missing row is a 404, an empty
  answer where a missing row is empty. The answer never tells a caller the row exists.
- A row with no tenant column of its own is judged by its owner: an order line by its order, an
  attachment by the record it hangs from, a job's status by what the job works on. Decide the owner
  once per table and resolve it the same way everywhere that table is read.
- A read that sweeps or cleans up as a side effect (expiring stale records, say) sweeps only the
  rows the requesting scope may read.

**Deliberate widenings are listed, never memorised.** Some call sites will widen an unspecified
scope to `All` on purpose: a maintenance listing where an extra row cannot corrupt anything, a
cache invalidation over data that is shared anyway, a deliberate "check every tenant" run. Each
**MUST** state its reason beside it, and the list **MUST** be producible by one command, for
example:

```bash
git grep -nE "\?\s*TenantScope\.All\b" -- 'backend/*.cs' | grep -vE ':\s*(//|\*)'
```

Their reasons differ, so read the site. A probe or allowlist written from the flat sentence
"unspecified returns nothing", or from a one-line summary of the exceptions instead of from the
exceptions themselves, goes red on its first run.

*Enforce with:* a unit test of the scope type; then a probe over the route table that seeds rows
for tenant A, tenant B and shared, requests every read endpoint as A, as B and with no tenant, and
fails when B receives A's rows, when a request naming no tenant receives any tenant's rows, or when
a request as A sees nothing (which means the probe cannot see that endpoint at all). Compute the
endpoint list from the route table so a new endpoint is covered or fails; an endpoint that returns
no tenant data is registered as install-wide with its reason.

### 2.2 Writes

**Unscoped writes are the dangerous case.** A read that loses its scope shows an empty screen; a
write that loses its scope stores a row no tenant owns, or one every tenant sees (§3), or changes
another tenant's row.

- A write endpoint (any non-GET action) whose request names no tenant **MUST** be refused before it
  runs, for example with 400 and a stable error code such as `tenant_scope_required` (error bodies:
  Contract 10).
- The refusal **SHOULD** be one global filter or middleware, so that a new write endpoint is guarded
  without anyone annotating it. A guard that each endpoint opts into is forgotten on the endpoint
  that matters.
- That guard checks that a tenant is **present**. Whether the addressed row belongs to that tenant
  stays the action's job, and whether the caller may name that tenant is §8.
- A write that may legitimately run with no tenant **MUST** be listed by name, with its reason, in
  **one place** in the code. List it, never memorise it: the file is the list. Useful categories:

| Category | Meaning | Examples |
|---|---|---|
| Install-wide | State that belongs to the installation, not to a tenant | sign-in, users, roles, API keys, install settings, backups |
| Shared scope by design | A blank tenant is a documented scope, not an omission | shared reference data every tenant inherits |
| Resolved from key | The request addresses an existing row by id; the guard resolves the tenant from that row | cancel job 42, update order 17 |
| Not a write | A POST-shaped read or preview; §2.1 governs it | search with a body, dry-run validation |

- For *resolved from key*: a request naming a tenant that does not own the row is refused, answered
  exactly as the action answers a missing row. Resolve the owner the same way the reads addressed
  by that key do (§2.1). The resolved tenant decides **admission only**; it **SHOULD NOT** be
  pushed into the ambient request scope, because other things hang off the ambient scope (a
  live-update channel, a log label) and would silently move with it.

*Enforce with:* a test that pins the refusal (the write with no tenant is rejected before the
action runs), and an architecture test that computes every non-GET action from the endpoint surface
and fails on one that can neither take a tenant nor is on the list, and on a list entry whose
endpoint no longer exists.

## 3. An untagged row is shared with every tenant — MUST know

If the product allows a row with a blank tenant tag, decide what blank means and hold it
everywhere. The usual meaning is **shared**: every specific scope admits it.

- Blank is what a new entity gets by omission, and for a new entity it is **usually wrong**. Tag it
  when you create it.
- An untagged row is not a missing filter waiting to be added. It is visible to every tenant and no
  scope will hide it.
- State what a list shows for a request with no tenant: nothing, or the shared rows alone. If the
  product has a "shared" view, the rule is: a specific tenant sees its own rows and the shared
  ones; a blank tenant sees the shared rows alone; and where one row is wanted (the active
  configuration, say) the tenant's own row is preferred over a shared one.
- A computation, as opposed to a listing a person looks at, keeps `Unspecified`, which admits
  nothing.

A product that needs no shared rows **SHOULD** make the tenant column `NOT NULL` with a foreign key
and delete this section; that removes a whole class of defect.

*Enforce with:* the scope type's unit test for the admission behaviour. Nothing mechanical checks
that a new entity is tagged, so make it a review question.

## 4. Background work carries its tenant explicitly — MUST

A background job, a scheduled task or a message handler has no HTTP request, so it has no ambient
scope to inherit.

- A queued job **MUST** take its tenant from the **job payload**, or derive it from the key of the
  thing it works on. It never reads an ambient scope.
- Code on a job's path **MUST NOT** push a scope into the ambient context. A scope left pushed
  around a job loop makes one tenant's job read another's rows, silently, on the next iteration.
- A scheduled task that works across tenants enumerates them and runs once per tenant with
  `For(tenant)`, or is a named elevation (§6). It does not run once with no scope: under §2 that
  processes nothing and reports success.
- Remember where enforcement lives. Anything enforced only in HTTP middleware (scope resolution,
  the write guard, a quota) is not applied to scheduled work, which never touches the HTTP
  pipeline. Job conventions are in Contract 06.

*Enforce with:* an architecture test that walks from every job entry point and fails on a read of
the ambient scope. A static walk cannot follow framework callbacks or lambdas reliably, so also
keep a short register of every method that reads the ambient scope, each with its reason. Callbacks
that only label output (a log enricher, a realtime channel name) are acceptable entries; one that
chooses rows is not.

## 5. A cache key includes the tenant — MUST

Contract 05 requires a cache key to distinguish requests whose responses differ. Tenant is the
value that always does.

- Every cache key for tenant-owned data **MUST** include the tenant. Fail-closed scope protects the
  *server* and does nothing for a cache the server never consults: a key without the tenant hands
  one tenant's cached rows to another, and the endpoint's scope check is never reached.
- A genuinely install-wide entry **MUST** say so with an explicit marker (a `Global` key), never by
  omitting the value. Omission and "install-wide" must not look the same.
- The same holds on the client: a React Query key for tenant data includes the tenant, or switching
  tenant shows the previous tenant's rows until refetch.
- Build keys through one helper that throws on a blank tenant. Hand-built keys are where the tenant
  goes missing.

*Enforce with:* a unit test of the key helper, and a lint rule or architecture test that fails on a
cache call not going through it.

## 6. Elevation is explicit, named and audited — MUST

Work that is tenant-agnostic or cross-tenant (maintenance sweeps, cache-generation bumps,
install-wide secrets, an operator's listing across tenants, support access) is the exception, and
has to look like one.

- It **MUST** name `TenantScope.All` at the call site. It is never reachable by omitting an
  argument or passing a blank.
- Adding one is a decision. Say in the commit message why the work is tenant-agnostic.
- An endpoint that deliberately returns every tenant's rows is registered by name with its reason
  and restricted to a role that may see every tenant (Contract 11).
- An elevation with a person behind it (an administrator or support user acting across tenants)
  **SHOULD** write an audit record: who, which tenant, what, why. Elevations with no principal
  behind them (startup maintenance, cache code) do not need one.
- Keep the count of `All` call sites visible and falling.

*Enforce with:* a CI step that counts `TenantScope.All` call sites in code (not comments) and fails
when the count rises without the baseline being raised in the same commit.

## 7. Verify per tenant, not once — MUST

- A change to a data path **MUST** be verified as at least two tenants, with disjoint results. One
  tenant proves the feature works; it proves nothing about isolation.
- Tests for a tenant-scoped read **MUST** seed a second tenant's rows and prove they are invisible:
  absent from lists, a 404 by id, absent from exports, counts and aggregates. A fixture holding one
  tenant's data cannot fail this way, so it cannot pass it either.
- Tests for a write prove that it is refused with no tenant and that it cannot change a second
  tenant's row.
- The change note states which tenants it was verified against (Definition of Done, Contract 04).
- Tenant scope survives a schema or storage change: after a migration that moves or reshapes
  tenant data, repeat the two-tenant check and compare values, not just row counts (Contract 07).
- Per-tenant configuration is read per tenant. Where each tenant configures its own field mappings,
  labels or rules, a read across all tenants lets one tenant's configuration change what a field
  means for the others.

Run database-backed tests against a throwaway Postgres (`scripts/landing/with-postgres.sh`, which
sets `TEST_POSTGRES_CONNECTION`), never against a database that holds real tenants.

## 8. Scope is not authorization — MUST

Scope answers "which rows does this request address". Authorization answers "may this caller
address them". They are separate checks, and the first does not imply the second.

- Where the client names the tenant per request, the boundary **MUST** check that the authenticated
  principal may act for that tenant (a tenant claim in the token, or a membership lookup) before
  the scope is established. Validating only that the tenant exists is not enough: any signed-in
  user can then read any tenant by changing a query value.
- A product that has not built that check has a **correctness partition, not a security boundary**.
  That is tolerable only where every user is trusted with every tenant (an internal tool, a
  one-tenant-per-install deployment), and it is a hard blocker before any deployment where tenants
  do not trust each other. Write the state down so it is not mistaken for isolation.
- Mechanisms have limits; know them before relying on one. An ORM global query filter does not
  reach raw SQL, and it hides shared rows unless written for them. Postgres row-level security
  needs the tenant on every table and set on every pooled connection, including the ones jobs use.
  Either can be a good second layer; neither replaces carrying the scope explicitly.

## How to adopt this contract

- Decide first whether it applies. One tenant per database: skip it and record that decision.
- Fill in §1 for your product: the tenant key and its type, where the tenant comes from on a
  request, whether shared (untagged) rows exist, and which data is install-wide.
- Decide §8 before the first deployment that holds two tenants who must not see each other, and
  write down which state you are in.
- Create the single list of writes allowed with no tenant (§2.2) as a file in the backend, empty
  apart from the install-wide entries, and make every addition a reviewed change.
- Checks worth writing first, in order: the scope type's unit test; the global write guard and its
  pinning test; the two-tenant read probe over the route table; the cache-key helper that throws on
  a blank tenant. Declare them in `scripts/landing/gates.conf` so every landing runs them.
