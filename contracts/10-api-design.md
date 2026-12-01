# Contract 10 — API Design

This contract governs the HTTP boundary between an ASP.NET Core backend (controllers or minimal
APIs) and a typed React client: the OpenAPI document as the committed contract, the generated
TypeScript types, the client that uses them, payload shape and casing, error bodies, status codes,
paging and limits, versioning and breaking changes, and what an endpoint may and may not do. Read it
before you add or change an endpoint, a DTO, an error body or a call in the frontend API client.
Authentication and authorization rules are Contract 11; who may see which rows is Contract 12; the
reverse proxy in front of the API is Contract 13.

## 1. The specification

The OpenAPI document is the contract between backend and frontend. It is generated from the code,
committed to the repository, and proven equal to what the running application serves.

1. The OpenAPI document **MUST** be generated from the controllers, endpoint maps and DTOs, and the
   generated file **MUST** be committed (for example `tests/artifacts/openapi/api.v1.json`). The
   committed copy is the one to read and to diff in review: a payload change appears as a diff of
   that file, and that diff is where it is reviewed.
2. A stale committed copy **MUST** fail the fast test suite, and the failure **MUST** print the
   regeneration command. The regeneration switch **SHOULD** write the file and still fail that run,
   so a run can never pass by writing its own expected value.
3. Generation **SHOULD** run in-process, from a bare service collection with no host, database,
   secret or settings file. A generator CLI that executes the application's start-up runs it
   against whatever stores the configuration happens to name, and makes a fast test depend on a
   database.
4. The equality test **SHOULD** carry a floor (a minimum number of paths) so that an empty document
   compared with an empty document cannot pass.
5. One test in the database lane **SHOULD** boot the application and assert that the document it
   serves equals the committed file, so that generated == committed == served.
6. The interactive documentation UI and the served document **SHOULD** be switched off in
   production by configuration.
7. TypeScript types for the frontend **MUST** be generated from the committed document (for example
   with `openapi-typescript` into `frontend/src/types/api/`), and a check **MUST** fail when the
   generated file differs from the generator's output for the committed document.
8. Every call in the frontend API client that the document describes **MUST** take its types from
   the document: the response type names the spec path, a JSON request body is typed from the same
   operation, a call the spec answers with 204 is `void`, and a download is a `Blob`.

   ```ts
   // frontend/src/services/api.ts
   export const getOrders = (params: OrdersQuery) =>
     api.get<ApiGetResponse<'/api/orders'>>('/api/orders', { params });

   export const createOrder = (body: ApiRequestBody<'/api/orders', 'post'>) =>
     api.post<ApiPostResponse<'/api/orders'>>('/api/orders', body);
   ```

   A hand-written client typed this way is enough. A generated client is optional.
9. The path literal in the type argument **MUST** be the endpoint the call really sends to. A type
   borrowed from a neighbouring operation compiles and is wrong.
10. Code outside the API service folder **MUST NOT** import the HTTP client itself or call `fetch`
    or `axios` directly. It calls a typed wrapper. A call made anywhere else is one no check reads.
11. A call that cannot be typed yet **MUST** use one named escape type (for example `NotYetTyped`)
    with the reason written beside it, and the number of uses **MUST** only fall.

*Enforce with:* a backend test that regenerates and compares the document; a frontend script in the
verify chain that regenerates the types and compares; a second script that fails a client call with
no type argument, a path literal that does not match the URL sent, a URL it cannot read, a direct
client import outside the service folder, and any rise in the escape-type count.

Lessons that shaped these rules:

- **An operation whose response has no schema gives the client nothing to type.** Dozens of
  operations once declared a success status and no body schema, so every call to them was untyped
  whatever the client did. Declare the response type on every action
  (`[ProducesResponseType<OrderDto>(200)]`, `Produces<OrderDto>()`, or a typed result).
- **An empty 200 the spec does not describe.** An upload endpoint answered 200 with no body. The
  spec could not describe it and the client could not type it. An endpoint with nothing to return
  **MUST** answer 204.
- **A client call to a URL in no spec operation.** Typing the client found several wrappers calling
  routes the backend had never had. They had failed silently for months because nothing compared
  the client's URLs with the server's. Each call that goes somewhere the document does not describe
  (a different host, a maintenance endpoint) **MUST** say so beside it.
- **A check that reads the spec cannot see an answer the spec does not describe.** Any rule you
  enforce by reading the document (for example "no response carries a credential field",
  Contract 11) is only as wide as the document. Keep the document complete, and test the real
  answers of the endpoints that matter most.

## 2. Shape

1. JSON is **camelCase**. The naming policy **MUST** be set once, in the application's JSON
   options, and nowhere else.
2. The naming policy renames properties of typed objects and **not dictionary keys**. A payload
   built as a `Dictionary<string, object>`, or from a data reader's column names, emits whatever
   casing its source used. If you return a dictionary, you own its key casing, and you **MUST**
   make it camelCase at the emitting side.
3. The frontend **MUST NOT** compensate for casing at the call site.
   `row.orderNumber || row.OrderNumber || ''` is the anti-pattern. For a typed DTO the PascalCase
   arm is unreachable, so it cannot be tested; it spreads by imitation (one codebase grew several
   hundred such chains); and it turns a real field rename into a silent empty cell instead of an
   error. Fix the emitting side.
4. Instants **MUST** be UTC and ISO 8601 with a zone designator. A calendar date **MUST** travel as
   a plain `yyyy-MM-dd` date, never as an instant at midnight, which shifts by a day in some time
   zone.
5. A response **SHOULD** be a DTO, not a persistence entity. An entity serialises whatever the
   request's database context has already loaded into its navigation properties, which is how a
   credential column reaches a caller (Contract 11 §5).
6. Decide once, and record the decision, how money and identifiers travel:
   - **Money.** A string decimal is exact; a JSON number is convenient where grids, charts and
     totals do arithmetic in the browser. Either is acceptable. Mixing them is not, and changing
     later is a product-wide migration, not an API tweak.
   - **Identifiers.** Opaque strings leave room to change the key type; integers bind directly in
     routes. Pick one per resource and keep it.

*Enforce with:* a lint rule or script that counts casing-fallback chains and lets the count only
fall; a test that serialises one dictionary-shaped response and asserts its key casing.

## 3. Errors

1. Every non-2xx response **MUST** be an RFC 9457 problem details body (media type
   `application/problem+json`) produced by **one** handler: the exception handler for unexpected
   failures, and one global result filter or the framework's `ProblemDetailsFactory` for the bodies
   endpoints return themselves. No controller opts out.
2. A problem **MUST** carry a stable `type` slug (for example `urn:myapp:problem:order-locked`),
   `title`, `status`, and the trace id of the request. `detail` is the sentence a person can read.
3. The client **MUST** branch on `status` and `type`, never on the text of a message. One client
   keyword-matched the text of a 403 body to decide whether to show a permissions notice; a
   reworded sentence would have broken it silently, with every test green.
4. An **unexpected** failure **MUST NOT** be caught in the endpoint to be reshaped. Let it reach
   the exception handler, which logs it with its correlation id (Contract 09) and answers a 500
   that reveals nothing internal. Broad catching in a controller hides the failure from the one
   place that records it.
5. An **expected** failure (validation, a conflict, a refused state change) returns a 4xx problem
   with its own `type`. It is not an exception path.
6. A correlation id supplied by the client **MUST NOT** be reflected into a body unless it passes a
   strict format check (for example at most 64 characters of `[A-Za-z0-9._:-]`). The trace id the
   server generated is always safe to include.
7. An error body **MUST NOT** be a bare string. A bare string goes out as `text/plain`, and the
   first screen that expects an object renders `[object Object]`, or the first screen that expects
   text renders JSON.
8. Detailed error output (stack traces, exception messages) **MUST** be off in production.

Status codes:

| Status | Meaning |
|---|---|
| 400 | The request is invalid; the body lists field errors |
| 401 | Not authenticated |
| 403 | Authenticated and denied |
| 404 | No such resource, **or one the caller may not see** (Contract 12) |
| 409 | The request conflicts with the current state |
| 204 | Success with nothing to return |

A read addressed by an id **MUST** answer another tenant's row exactly as it answers a row that
does not exist: the same status and the same body, so no answer tells "not yours" from "not there".
Contract 12 owns that rule and the behaviour of list reads.

**Migrating an API that already has several error shapes.** A codebase commonly has three or four:
ad-hoc objects from controllers (`{ message }`, `{ error }`), the exception middleware's own body,
the framework's automatic model-state 400, and bare strings. Converging them is a VISIBLE change,
and the frontend is why: a `message` property is read across dozens of files. Do it in this order:

1. Enumerate the readers in the frontend first.
2. **Dual-emit.** Every error body keeps each member it had (name, value and order) and gains the
   problem members it lacks, appended after them. A member the endpoint already set under one of
   those names is the endpoint's own and is never overwritten. One global filter does this, so no
   controller is missed.
3. Give screens that render a whole error body one shared helper (the string as it is, else the
   object's `message` or `detail`, else the screen's own sentence), so both shapes show the same
   sentence.
4. Remove the legacy members later, as a separate, acknowledged breaking change (§5).

Until that migration is complete, a new error body **MUST** use the shape the client already reads.
A new body under a key nothing reads (`error` where every screen reads `message`) is a defect.

*Enforce with:* a test that calls representative failing endpoints and asserts the media type and
members; a count of broad `catch` blocks in controllers that may only fall; a test of the 401 and
403 answers for one protected endpoint.

## 4. Collections and limits

1. Paging is **offset-based** by default, with server-side sort and filter, because that is what
   the shared grid and pagination controls need (Contract 08). Sorting or filtering a page in the
   browser is a defect: it sorts the rows that happened to load.
2. Cursor (keyset) paging **SHOULD** be used only where a deep offset is measurably too slow
   (Contract 05). When it is used, only the cursor comes from the caller; the page size and key
   columns come from the server.
3. Every list endpoint **MUST** have a maximum page size (for example 200 rows) enforced on the
   server, and a request above it is clamped or refused, never honoured.
4. A cap bounds what is **shown**, never what is **computed**. A total, an export, a report or a
   background calculation reads every row. Contract 05 owns this rule and outranks any cap written
   here.
5. A read that can return fewer rows than the caller asked for **MUST** say so. Report it through
   one mechanism for the whole API (a response header the client surfaces as a notice, or one
   consistent envelope field), never an ad-hoc field the caller must remember to read. A cap that
   reports its fetched count as the total is indistinguishable from the end of the data.
6. A list response **MUST** take its total from a count query, not from the length of a capped
   fetch.
7. Request body size **MUST** be capped at the application server (Kestrel and form limits) and at
   the reverse proxy (Contract 13), from one configured value.

*Enforce with:* a test that requests an oversized page from each list endpoint; a table of list
endpoints and their maxima kept beside the tests.

## 5. Versioning and deprecation

1. Do not invent a versioned route (`/api/v2/...`) for a single-page app that ships with its API.
   Additive change needs no version, and a breaking change needs an acknowledgement.
2. A breaking change to the committed document **MUST** be acknowledged by a line in a commit
   message in the range being landed:

   ```
   API-Breaking: <reason, or the ticket that explains it>
   ```

   A commit message is used rather than a pull-request label because changes can reach `main`
   without a pull request (`landing/README.md`).
3. A gate **MUST** compare the committed document with its base (the merge base for a branch, the
   last green `main` for a landing) using an OpenAPI diff tool such as `oasdiff breaking`, and fail
   on a breaking change that carries no acknowledgement. With the line present it passes and prints
   the report as a warning. A failure of the tool itself is red whatever the commit messages say.

   Declare it in `scripts/landing/gates.conf` so it runs with every landing.

What counts as breaking:

| Change | Breaking? |
|---|---|
| Removing a path, a success status or a media type | Yes |
| Changing a response property's type | Yes |
| Removing or renaming **any** response property, required or optional | Yes |
| Adding a path or a property | No |
| Removing a request-body property | Warning: the server ignores members it does not know, so an old client still works |

Diff tools rate the removal of an *optional* response property as informational, and most
generators mark a property required only when the DTO says so, which is rare. At default severity,
a removed or renamed field that the client reads would pass. Raise that rule to an error.

4. A change that alters a payload **MUST** also say so in the commit message or pull request, in
   words, beside the spec diff.
5. A browser tab left open across a deploy runs an old bundle against a new API. The app **SHOULD**
   detect the newer build and prompt for a reload. That, not route versioning, is the answer to
   skew for an SPA.
6. When an endpoint is retired, it **SHOULD** carry a `Deprecation` header first and be removed
   only after its per-route traffic (Contract 09) has been zero for a set period, for example
   thirty days. This matters once anything other than your own SPA calls the API.

## 6. Endpoint hygiene

**Authorization is declared, never hand-rolled.**

1. Every mapped endpoint **MUST** carry authorization metadata (`[Authorize]` with a policy or
   role, `RequireAuthorization()`), or appear in a short list of deliberately anonymous endpoints
   with a written reason each. Contract 11 §2 states why this matters when there is no fallback
   policy.
2. A handler body **MUST NOT** decide access by calling `User.IsInRole(...)` or reading the role
   claim by name. Exceptions are listed by name with a reason.
3. The audit of rule 1 **MUST** read the built endpoint surface (`EndpointDataSource`), not the
   list of controller types. An audit that reflected over controllers alone left every minimal-API
   map outside it: health probes, a metrics endpoint and the real-time hubs. A planted `MapGet`
   that should have required a token passed every gate.
4. Endpoint maps **MUST** live where a test can build them without booting the application: in an
   extension method (for example `MapAppEndpoints`), never inline in the top-level statements of
   `Program.cs`. Those statements also migrate the database and start hosted services, so nothing
   in a fast suite can reach a map written there.

**Handlers are thin.**

5. A handler validates, authorizes, calls the application layer and shapes the response. Business
   rules and queries live below it (Contract 06). New controllers **MUST** be thin.
6. A controller **MUST NOT** reach the database itself: no `DbContext`, no Npgsql, no raw SQL in a
   controller-owned body. In an existing codebase, hold the controllers that still do in a register
   of exact site counts that may only fall, lowered in the change that lowers it.
7. A controller **MUST** run only inside the HTTP pipeline. Background work (a hosted service, a
   queued job, a scheduled task) calls the service the action calls. It never constructs a
   controller, whether with `new`, through `ActivatorUtilities`, or through a helper that fakes an
   `HttpContext`. A controller built that way has no authenticated user, no request scope and none
   of the filters its behaviour depends on.

**A GET or HEAD does not write.**

8. A GET or HEAD action **MUST NOT** write to the database. A GET is what a browser prefetches, a
   proxy retries, a monitor polls and a cache may store, so a read that also writes is a write on
   somebody else's schedule, with no CSRF defence in the picture and nobody having decided it.
9. The write is never in the action body. In one codebase a text search of GET actions found no
   `SaveChanges`, while more than a third of them reached one three services down, behind an
   interface, most through a single shared site. Check this by walking calls from every GET action
   through interface and virtual dispatch, into async state machines, lambdas and local functions,
   to `SaveChanges`, `ExecuteUpdate`/`ExecuteDelete`, `ExecuteSqlRaw` and kin, and
   `DbCommand.ExecuteNonQuery`.
10. Existing violations are grandfathered **by write site** (the method whose own body makes the
    call), not by action, in a list that may only shrink: a listed site no GET reaches any more
    fails as stale, and an unlisted site fails by name with the call path.
11. Raw SQL carries no static read/write signal, because the API takes a string. Judge a raw site
    by the leading verb of its SQL literals; a statement the check cannot see, because it arrives
    as a parameter, counts as a write, which is the safe direction.
12. Know what such a check cannot see, so nobody reads it as wider than it is: a write through a
    read API (`ExecuteReader` or `ExecuteScalar` over `INSERT ... RETURNING`, `SqlQueryRaw` over a
    mutating CTE), a method-group conversion (`rows.Select(MapAndSave)`), and a delegate stored in
    a field and invoked elsewhere. Review those by reading.
13. Work done later by a background job is not a write on the read path, but enqueuing the job is
    itself an insert and counts. Enqueue from a POST.

**Unsafe operations that may be retried are idempotent.**

14. An operation a client or a worker may retry (a payment, an enqueue, a send) **MUST** be
    deduplicated on the server: an `Idempotency-Key` request header, or an operation key the server
    derives (job type plus the natural key of the work). A retried enqueue **MUST NOT** start the
    work twice.

*Enforce with:* architecture tests over the built endpoint surface and the assembly's IL, each with
a population floor so a walk that silently finds nothing cannot pass; a line-count ceiling per
controller that may only fall.

## How to adopt this contract

- Choose where the committed OpenAPI document and the generated TypeScript types live, and write
  the two regeneration commands into the failure messages of their checks.
- Record your decisions for §2 rule 6 (money and identifier representation) and for §4 (the default
  and maximum page size, and the one mechanism that reports a truncated read).
- Pick your problem `type` namespace (`urn:<app>:problem:<slug>`) and name the one handler and the
  one filter that own error bodies. If you already have several shapes, plan the dual-emit
  migration in §3 before changing any of them.
- Add the breaking-change gate and the spec-equality test to `scripts/landing/gates.conf`. These
  two, with the generated-types check, are the rules worth turning into checks first: they are
  cheap and they make every later payload change visible.
- Next, write the endpoint-authorization audit (§6 rules 1 to 4) and the GET-does-not-write walk
  (§6 rules 8 to 12). Start each with a grandfather list that may only shrink.
- List your deliberately anonymous endpoints with a reason each. Expect the list to be short: the
  sign-in routes, health probes and little else.
