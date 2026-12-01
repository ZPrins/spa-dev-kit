# Contract 05 — Performance and Scalability

This contract governs what a read, a write, a cache, a background job and a page are allowed to
cost, and how a speed claim is proven. Read it before writing or changing a query, an index, a bulk
write, a cache, a paged or filtered list, a background job that reads data a user can edit, or a
route's bundle, and whenever a page or a job is slow. Where data lives and how the schema changes
is Contract 07; what is logged is Contract 09; tenant scope is Contract 12.

Every **MUST** is mandatory. Every **SHOULD** is the default unless the change says why not.

---

## 1. Scale targets

The product **MUST** state the volumes it is built for, as numbers, in one table that lives in this
section. Use real customer volumes with headroom, not aspirations, and record the largest measured
figure beside each target so a reader can tell proven from hoped-for.

| Dimension | Target | Largest measured |
|---|---|---|
| Rows in the largest table | *fill in* | *fill in* |
| Rows written by one background job | *fill in* | *fill in* |
| Rows in one import or bulk upload | *fill in* | *fill in* |
| Rows behind one list view | *fill in* (for example 200,000) | *fill in* |
| Concurrent active users | *fill in* (for example 50) | *fill in* |

A target above the largest measured figure is unproven. Say so; do not let the table read as met.

**A benchmark on a subset answers "how long", not "which design".** Before trusting a benchmark to
choose between two implementations, ask whether both scale the same way: one indexed probe per row
does, anything that returns rows per match does not. A 1-million-row benchmark once ranked two
import designs backwards, and the better one was reverted on that basis. Only the real feed, about
eight times larger and merged into a table of the same size, showed it was worth more than a minute
and a half per import. The cost grew with the size of the table being merged into, which the small
fixture did not have.

---

## 2. The recurring defect: the whole dataset for one page

Nearly every slow read path has the same shape: **load the whole dataset to return one page.** It
passes every test on a small fixture and every review that reads only the endpoint's signature.

**The cost of a paged read MUST scale with the requested page size.** If one row costs the same as
a hundred, or page 1 costs what the whole tenant costs, it is this defect. When a page is slow,
check that first.

A new paged endpoint **SHOULD** ship with a test that measures its first page and a deep page
(§9.5), so it cannot land unmeasured. One list page that had never been measured turned out to sort
a tenant's entire level of rows for every page; an index on its filter and then its order took it
from about 20 ms to 0.3 ms.

*Enforce with:* an architecture test that lists every paged operation in the OpenAPI document and
requires each to name its page-cost test, with a shrink-only list for the ones not yet measured.

---

## 3. Caps are reported, never silent

**A background job, or any read that builds an answer from a tenant's whole dataset, MUST NOT cap
how many rows it reads.** A partial read is a wrong answer however loudly it is reported. A
reference table of about 900,000 rows was once classified from its first 500,000, so everything
computed downstream worked from half the rules. Scale by streaming, by grouping in the database, or
by reading only the columns needed, never by stopping early.

A cap is legitimate only where it bounds what is **shown or sampled**, not what is computed: a page
size, a drawing limit for a chart, an error-row list, a sample used to discover keys, the size of a
cache entry.

**A read path that can return fewer rows than the caller asked for MUST say so.** The cheapest
mechanism is an ambient notice sink, so no DTO or method signature changes:

```csharp
_dataLimitNotices.Report(new DataLimitNotice {
    Scope = "orders.export", Limit = Cap, Observed = actual,
    Setting = "OrderExport.MaxRows", Message = "Showing the first 50,000 of 61,204 orders." });
```

Notices ride out on a response header (for example `X-Data-Limits`) and one shared banner component
renders them. Outside a request the sink logs. A cached answer that was truncated **MUST** carry
its notice to every later reader of the cache entry, not only to the request that built it.

**Before trusting a total, check whether it and a fetch limit come from the same query.** If they
do, they are the same number, and the cap is indistinguishable from the end of the data. One screen
served 100,000 of 134,000 records this way and showed "100,000" as the total. Another check derived
its totals from a top-10,000-by-volume slice, and the discarded tail was exactly where the rows it
was looking for lived. Neither failed a build, a test or a review.

*Enforce with:* tests on the sink, the header and the cached-truncation case; review for "does
every capped read report".

---

## 4. Caching

1. **Background work MUST read the database, never a cache.** A background job's answer is acted
   on: an invoice is issued, an order is placed, an email is sent. A service that a job reads
   through **MUST** offer an uncached path and the job **MUST** take it. In order of preference: an
   explicit uncached read (`useCache: false`), dropping the tenant's entries before the read, a
   cache generation scoped to the job, or invalidation at the write site. Never decide this by TTL.
   The signature of getting it wrong is that **your change appears to have no effect**: a user
   switches a record off, every cache-freshness test is green, and the next job still processes it.
2. **Invalidation MUST come before the read**, **MUST** remove a key the service actually writes,
   and something **MUST** actually call it. All three have failed independently.
3. Caching a job's own completed, immutable output is fine. Caching an input a user edits between
   jobs is the defect.
4. A `static` dictionary that a job reads is the same defect in a different container. Tell a cache
   from a constant by who writes it: a constant is filled by the static constructor, a cache by
   ordinary code at runtime.
5. **A cache MUST hand out clones.** Cached DTOs are mutable and callers mutate them: share the
   cached object inside the cache, copy what leaves it.
6. **A cache key MUST distinguish requests whose responses differ.** If a code path branches on a
   value, that value belongs in the key in its un-normalised form. The tenant always belongs in the
   key (Contract 12).
7. Where more than one process serves the product (an API process and a worker), a write in one
   **MUST** invalidate the others. State kept in process memory by the worker and read by the API
   is frozen where the users are; the signature is a status that never leaves `queued`.

For the speed of a cache, as opposed to its freshness:

- Size an entry in bytes, not in item count, and refuse or split one that is too large.
- Give each key one build in flight (single-flight); the same index was once built nine times in a
  minute by nine concurrent requests.
- Keep a whole-tenant build in the shared cache; never rebuild it per request.
- A scoped service over a rarely written table **SHOULD** cache its rows keyed on a database stamp
  that follows the writing transaction (for example an aggregate over `xmin`), read first, not on a
  wall clock. One small configuration table was read in full by every request scope, about two
  million times in two weeks; the stamp costs a fraction of a millisecond and still sees a raw-SQL
  write.

*Enforce with:* an architecture test that walks from each background entry point to every cache it
can reach and requires an uncached path with a caller; a test per job that the cached inputs are
dropped before they are read; a test on the key builder.

---

## 5. Execution rules

- All I/O **MUST** be async. No `.Result`, no `.Wait()`, no `.GetAwaiter().GetResult()` in new
  code. A `Task.Result` read after `await Task.WhenAll` does not block and is fine. *Enforce with:*
  an analyzer, or a counted grep that may only go down.
- Every loop **MUST** have a stated bound. A loop nested over two large dimensions (every record
  for every day) needs a written justification.
- An expensive whole-dataset computation **MUST** run as a batch job. No request recalculates a
  global result.
- Lazy loading **MUST** stay off (`UseLazyLoadingProxies` is never called). A list endpoint
  projects what it returns; it **MUST NOT** issue a query per row. This includes save interceptors
  and per-parent reads: a save once read each parent once per child, and a tree view read one
  reference table once per node.
- Bulk writes **MUST** be batched or COPY-based (`BeginBinaryImportAsync`), never row-at-a-time
  inserts or a `SaveChanges` inside a loop over rows. *Enforce with:* an architecture test that
  finds every `SaveChanges` call inside a loop body and allows only a named, shrinking list. It
  cannot see a per-row save made through a helper called in a loop; that stays a review finding.
- A long read **SHOULD NOT** hold a write transaction.
- A hot path **SHOULD** get its index in the same change as the query (§9.3).

---

## 6. Measuring a change

- **A performance claim MUST carry a before and an after on real data**, in the commit message.
  Keep the measuring harnesses in one place under `tests/` and extend them; do not write a new one
  per change.
- **Measure only on a quiet host.** A timing taken while CI, the landing train
  (`scripts/landing/land.sh`) or another session's test run is using the machine measures the
  neighbours. Check the host is idle first, and say in the result that it was.
- **Both sides of a benchmark MUST run with the same background-worker setting.** A workers-on run
  against a workers-off baseline once reported a 96% regression that was entirely background load.
  A benchmark host that pins workers off for every run makes this true by construction.
- **To measure a background job, execute it in-process, never through the queue.** A queued job is
  taken by whichever worker leases it first, and on a shared machine that can be another process
  running an older build. The measurement then describes code you did not change.
- **Measure what the server did, not only the clock**: the query plan, the buffers and rows read,
  the number of statements, the bytes returned. Take cold, warm and repeat separately, each leg in
  its own process, with a monotonic clock, on the largest tenant. Prove the output is identical
  before and after; a faster wrong answer is not a speed-up.
- **Verify a tenant-scoped change per tenant.** Tenant scope is fail-closed (Contract 12): a
  request that omits it admits nothing, so a benchmark that omits it measures nothing, quickly.
- Do not use a small benchmark to choose between designs whose costs scale differently (§1).

Scripted load tests of the main user journeys (k6 or similar, against a non-production
environment) are worth having once the product has concurrent users to protect. Until a team has
chosen a tool and a cadence, do not write a rule that pretends one exists.

---

## 7. Logging

A background job **SHOULD** log its execution time, the version of the rules or model it applied,
and a hash of its inputs and outputs, so two runs can be compared without storing their data.

A log line **MUST NOT** carry raw business data: customer records, prices, order contents, uploaded
file rows. Log counts, ids and hashes.

How a log line is written (message templates with named properties, never string interpolation) is
Contract 09, which owns that rule.

---

## 8. Frontend performance

These are design rules for the SPA. Do not invent numeric limits here; add a budget only when the
tool that measures it is in CI.

- **Routes MUST be code-split.** Every component a `<Route element={…}>` renders is bound with
  `React.lazy`. A heavy dependency (charting, a rich editor, a phone-number or date library used by
  one screen) loads with the route that uses it, never in the shell. "In the shell" means
  statically reachable from the entry module, whichever output chunk the bundler finally chooses.
  A count of `lazy(` calls is not evidence: a charting library was once in the shell, reached
  through an eagerly imported dashboard page, while the count read as "met".
- The screens a signed-out visitor paints first (sign-in and its siblings) may be eager. List them
  by name; the list may only shrink.
- Keep the route-to-loader map in one module (for example `frontend/src/routeChunks.ts`) so
  navigation can prefetch the same chunk on hover.
- A page's stylesheet is imported by the page or component that uses it. A stylesheet that later
  shell styles override at equal specificity is a global layer and stays in the shell: a route
  chunk's CSS is inserted after the whole shell stylesheet, so moving such a sheet into a route
  reverses those ties. Moving a page's JavaScript out of the shell is not licence to move shared
  CSS with it.
- Expensive computation **SHOULD** run off the render path: `useMemo` where measured, a web worker
  where large.
- Memoise derived data per record set; derive a filter menu's values only while the menu is open
  (one grid's scroll went from about 2.8 s to 0.14 s); virtualise a grid above roughly 2,000
  cells; keep cell handlers stable so a click recomputes one cell, not the grid.
- Compress responses at the optimal level. Brotli at its fastest setting once made a streamed
  response more than five times larger than at optimal.

*Enforce with:* a script in the frontend verify step that (1) requires every routed component to
be lazy, (2) fails when a module under `frontend/src/pages/` is statically reachable from
`frontend/src/main.tsx` other than through a listed eager page, and (3) fails when a dependency
classed as route-only is reachable that way. Bundle-size budgets, Lighthouse CI and web-vitals
gates are a later step.

---

## 9. Database performance

How a query, an index or a bulk write is built. §9.1 holds the principles, §9.2 the checklist to
answer before writing a query, §9.3 to §9.4 the techniques, §9.5 how to prove the cost.

### 9.1 Principles

| | Principle | The signature of breaking it |
|---|---|---|
| P1 | **Cost scales with what the request returns, never with what the table holds.** | One row costs what a hundred cost. |
| P2 | **The work MUST be done in the database.** Filter, sort, page, sum and group where the data is; return the answer, not rows for C# to reduce. | A C# loop over a million fetched rows. One such select-all took 485 s and 38 GB of process memory; grouped in the database it took 6 s. |
| P3 | **Read only what is shown, for only the rows shown.** | A hidden column, or a whole-dataset index built to read one label, paid by every page. |
| P4 | **One resolver decides a cell, its filter, its search, its sort and its filter menu.** Speed **MUST NOT** come from a second, approximate path: a filter keeps exactly the rows whose displayed cell matches. | A "fast" search path admitted 97,000 rows where 11 matched. A filter returns 0 rows for a value visible on screen. |
| P5 | **Never truncate to be fast** (§3). | A total that equals a fetch limit. |
| P6 | **Measure what the server did**, cold, warm and repeated, on the largest tenant (§6). | A wall-clock time on a small fixture. |

### 9.2 Before you write a query — the checklist

Answer all six in the commit message or a code comment on a new read path. "Not applicable" needs a
reason.

1. **Ratio.** How many rows does this return, and how many does it read?
2. **Index.** Which index serves the `WHERE` **and** the `ORDER BY`?
3. **Page first.** Are the page's keys chosen before anything is joined, enriched or labelled?
4. **Growth.** Does the cost grow with page size only, or with tenant size, history length or the
   number of past jobs?
5. **Writes.** Is a bulk write COPY or batched, in one transaction, with a no-op guard on upserts?
6. **Cold path.** What do cold, warm and repeat cost, and does anything the page needs wait on a
   cold whole-tenant build?

### 9.3 Reads

Five of these are rules; the rest are the techniques that satisfy them.

1. **A paged read's page MUST come from an index that serves its filter and then its order.** The
   plan has no `Sort` beneath its `LIMIT`. "It uses the index" is not enough: a query can use an
   index to find rows and still sort every one of them to return twenty. Judge by the plan of the
   SQL the code really sent, never by wall time on a small fixture.
2. **The work MUST be done in the database** (P2). No new endpoint fetches rows only to aggregate
   or page them in memory.
3. **JSONB MUST NOT be matched as text** (`ILIKE` on a `jsonb::text` cast). No index can answer it,
   and it matches across key boundaries. Store the searched values in a values-only text column
   with a `gin_trgm_ops` index.
4. **A list of values MUST be one array parameter**, `= ANY(@values)`, never a literal list built
   with `string.Join`.
5. **A date range MUST be a sargable bound on the stored column**:
   `created_at_utc >= @from AND created_at_utc < @to`, never a function of the column
   (`date_trunc('day', col) = …`), which defeats the index.

| Technique | How the slow code looks |
|---|---|
| Choose the page's keys first, then enrich exactly those keys, in that order. | An in-memory `Skip` / `Take` after a whole-tenant read. One sorted page went from 13.9 s to 0.6 s. |
| One query per page with every key in it, never one per record. | The statement count grows with the page size. |
| What every record of a batch shares is read once for the batch. | The same statement N times in `pg_stat_statements` for an N-record request; a schema lookup repeated per list item. |
| A column costs a page only when it is shown: the request names its columns, and the cache key carries them. | A grid gets slower when the column chooser gains options (0.03 s to 3.0 s in one case). |
| A detail view reads one record, not the tenant. | Opening one record builds a tenant-wide map. |
| Totals for "select all" and "all except" are summed on the server. | The client posts every selected key (tens of thousands of keys, megabytes). |
| Independent reads run in parallel, and nothing the first paint does not need sits in front of it. | A page waits on setup data it renders below the fold. |
| Two blocks of one page that fold the same whole read join one read in flight. | Two identical whole-tenant queries fired together on every load, slowing each other. |
| A whole-structure answer (levels, counts, summaries) is stored when its inputs change, behind a fingerprint, with the exact live path as the fallback when stale. | A tree's depth recomputed per request. |
| Filter menus search on the server (field, search text, page size capped at for example 500, debounced, superseded requests aborted) and report a cut. | Menu values computed from the rows on screen, so the menu shrinks as you filter and a value past the first page cannot be reached. |
| A filter or search waits for the index it needs; a plain page load never does. Warm it in the background, once per process. | One slow column stalls the whole grid. |
| When no index serves a sort, sort ids only, then fetch the page's rows by id. | Whole rows, JSON columns included, dragged through a sort. |
| An `Incremental Sort` beneath the `LIMIT` is the same defect as a `Sort` unless its presorted groups are page-sized. | `Limit → Incremental Sort` presorted on a column with a handful of values. |
| A JSONB or token lookup uses a predicate the GIN index can answer (`@>`, `&&`), then refines exactly in code. | A join to `unnest(...)`, or `->>` chains per row; a Parallel Seq Scan in the plan. One lookup on about 900,000 rows went from 280 ms to 0.13 ms. |
| A GIN containment probe names only the selective tokens; check the whole array on the rows it returns. | A probe whose tuple carries a value most rows hold reads hundreds of buffers to return two rows. Choose by `pg_stats`, not by guess. |
| When a filter covers most of a table, read it in one pass. Decide by the planner's estimated coverage, not by how many values were passed. | A nested loop over `unnest` above a `Gather Merge`; `temp_blks_written` on a read. |
| An `= ANY` lookup on a column no b-tree leads with gets a hash index. | A bitmap scan on a trigram index answering an equality, with hundreds of thousands of buffers for a handful of rows. A new b-tree on the column is also an `ORDER BY` path and can move unrelated paged reads onto it; a hash index orders nothing. |
| A latest-row-per-key read (`DISTINCT ON (key) … ORDER BY key, time DESC`) orders both columns the same way, so the `(key, time)` index serves it walked backwards. | An `Incremental Sort`, or a sort spilling to disk, under a `Unique`. |
| A fold over JSONB reads a number by value and lifts each key once per row. | A regular expression guarding a cast for every key of every row; it was the whole cost of one 4.6 s query. |
| A stored copy's row count is recorded by its build, in the same transaction. Count the copy only for a search. | `COUNT(*)` over a large table for every first page. |
| Status chips are one `GROUP BY` over a narrow index on the grouped columns. | One `CountAsync` per chip, in a poller. A count over a value most rows hold cannot use an index on that column. |
| Hot parameterless probes (column exists, table exists) are cached per process. | The same catalog query on every request. |
| Page a big read (an export) on a keyset cursor, for example 50,000 rows a page. | The database client holds the whole result, so streaming the file you write does not stream the read. |

Dates are UTC end to end. Parse with `DateTimeStyles.AssumeUniversal | AdjustToUniversal`; a
development host in a non-UTC zone has shipped a skew of exactly its offset.

### 9.4 Writes

1. **A bulk write MUST be COPY or batched, in one transaction**, and announce one change after
   commit. Reserve ids up front (`nextval()` over `generate_series`); let `ON DELETE CASCADE`
   delete child rows. Hundreds of thousands of single-row `INSERT`s in `pg_stat_statements` is the
   signature; one write went from 97 s to 5 s.
2. **An upsert MUST carry a no-op guard** so an unchanged row writes nothing:

   ```sql
   ON CONFLICT (tenant_id, order_number) DO UPDATE
      SET status = EXCLUDED.status, total = EXCLUDED.total, received_at_utc = now()
    WHERE (orders.status, orders.total) IS DISTINCT FROM (EXCLUDED.status, EXCLUDED.total)
   ```

   Compare the payload, not a write stamp. Re-importing an identical file once issued 7.3 million
   updates; with the guard it issued none.
3. Size follow-on work by what changed (the merge's affected rows, `RETURNING`), not by what the
   file held.
4. Merge a staging table into the live one; never copy the live table and swap it. Merging 64,000
   rows into 5 million took 155 s by copy-and-swap and 20 s by merge.
5. **No idempotent DDL on a hot path.** `CREATE INDEX IF NOT EXISTS` still takes a lock; issued
   once per batch it tripled a load time. A scoped service that "ensures" its table per instance
   is the same defect. Schema belongs in migrations (Contract 07).
6. **Watch the fast branch execute** before trusting it. The same investigation found a COPY
   branch that had never run.
7. A table of millions of rows needs its own autovacuum thresholds. The default trigger is 20% of
   live rows (10% for analyze), so a big table is vacuumed and analysed rarely or never and the
   planner works from stale estimates. Set the per-table scale factors in a migration. The
   signature is `pg_stat_user_tables.autovacuum_count = 0` on a large table.

### 9.5 Proving a read's cost

**A new hot read path SHOULD get a plan test in the same change**, or the commit says why none can
be written. The shape:

1. Run against a real Postgres (`scripts/landing/with-postgres.sh` provides a throwaway one through
   `TEST_POSTGRES_CONNECTION`), seeded so the data outnumbers the page about a hundred to one.
2. Call the **real method** and capture the SQL it sent. Do not retype the query in the test: the
   retyped copy is what stays fast.
3. `SET enable_seqscan = off`, run `EXPLAIN (FORMAT JSON)` on the captured SQL, and assert on the
   plan: no `Sort` or `Incremental Sort` beneath the `LIMIT`, the intended index is used, no
   sequential scan.
4. Add a control that fails the same assertion: drop the index inside a rolled-back transaction, or
   run the replaced query shape. A plan test that cannot fail proves nothing.
5. See it red once: plant the violation in the real code, run, restore.

In production, preload `pg_stat_statements` and alert on a route whose p90 passes a threshold (for
example 1 s). A call rate no user action explains is as much a finding as a slow statement.

**Turn a technique into a check when it has failed twice.** Keep this section current: a
performance commit that finds a new technique adds one row to §9.3 or §9.4, with its signature.

---

## 10. Definition of Done

Satisfy Contract 04, plus:

1. Page cost scales with page size.
2. Every display cap is reported; no whole-dataset computation caps its rows.
3. Background reads are uncached, and invalidation is called before the read.
4. A speed claim carries a before and after on real data, taken on a quiet host, with the same
   background-worker setting on both sides and a named tenant, or a documented deviation.
5. A new or changed query answers the checklist in §9.2, and a new hot read path carries a plan
   test (§9.5) or a stated reason why none can be written.

---

## How to adopt this contract

- Fill in the scale table in §1 with your own targets and your largest measured figures, and decide
  which tenant or dataset is "the largest" for measurements.
- Build the data-limit notice mechanism of §3 once (sink, response header, banner) before the first
  capped list ships; retrofitting it means finding every cap by hand.
- Decide the setting that turns background workers off, and make the benchmark host pin it (§6).
- Name where measuring harnesses live under `tests/`, and how a session checks the host is quiet.
- First checks worth writing: the route code-split script (§8); the paged-endpoint census with a
  plan test per endpoint (§2, §9.5); the background-reaches-a-cache architecture test (§4); the
  in-loop `SaveChanges` census (§5). Add them as gates in `scripts/landing/gates.conf`.
