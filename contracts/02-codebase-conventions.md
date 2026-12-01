# Contract 02 — Codebase Conventions

This contract governs where files go, what they are called, and the patterns backend and frontend
code follow: dependency injection, error handling, API documentation, configuration, server state,
linting and the TypeScript policy. Read it before adding a file or introducing a pattern. Follow
the established pattern; do not introduce a new one unless the change request explicitly asks for
it.

## 1. Backend structure

Backend code is organised as a modular monolith. Contract 06 governs the module structure: what a
module contains, what it exposes and what may depend on what. This section covers only naming and
the code that belongs to the host, not to a module.

```text
backend/
  Modules/<Module>/        one folder per module; its internal layout is Contract 06's
    DependencyInjection.cs
  Shared/                  cross-cutting code that is generic, not business logic
  Middleware/
  Extensions/
  Security/
  Program.cs
tests/
  Backend.Tests/
```

| Purpose | Naming pattern | Example |
|---|---|---|
| API endpoints | `{Resource}Controller.cs` | `OrdersController.cs` |
| Business logic | `{Domain}Service.cs` | `InvoiceService.cs` |
| EF Core entities | PascalCase singular noun | `Customer.cs` |
| Request and response shapes | `{Domain}Dtos.cs` (grouped) or `{Name}Dto.cs` | `OrderDtos.cs` |
| Schema migrations | `{yyyyMMddHHmmss}_{Name}.cs` (Contract 07) | `20250114093000_AddInvoiceDueDate.cs` |
| Middleware | `{Name}Middleware.cs` | `ExceptionMiddleware.cs` |
| DI registration | `DependencyInjection.cs` per module; `{Scope}Extensions.cs` for the host | `ServiceCollectionExtensions.cs` |
| Auth utilities | Descriptive PascalCase | `RoleConstants.cs` |
| Validation attributes | `Valid{Rule}Attribute.cs` | `ValidPhoneNumberAttribute.cs` |
| One-off SQL scripts (not migrations) | Descriptive lowercase, in a `sql/` folder | `backfill_invoice_totals.sql` |

A script in `sql/` is never the way a schema change reaches a database; that is a migration
(Contract 07).

### 1.1 Backend patterns

- **Dependency injection.** Each module registers its services in its own `DependencyInjection.cs`,
  called from `Program.cs` (Contract 06). Use `AddScoped` for request-scoped services,
  `AddSingleton` for application-level services and `AddHostedService` for background workers.
- **Controller routing.** Controllers **MUST** carry `[ApiController]` and an explicit route
  (`[Route("api/[controller]")]`). JSON is camelCase, set once globally
  (`JsonNamingPolicy.CamelCase`), never per action.
- **DTOs.** API input and output **MUST** be DTOs. You **MUST NOT** expose an EF Core entity in a
  response: the entity's shape then becomes a public contract, and a column added for one feature
  leaks to every caller. Group related DTOs in one `{Domain}Dtos.cs` file. Contract 10 governs the
  shapes themselves.
- **Error handling.** You **MUST NOT** add a general `try`/`catch` to a controller; the global
  exception middleware turns an unhandled exception into the standard error body (Contract 10).
  Catch only where there is specific recovery logic. Throw exceptions with a message that says
  what was wrong.
- **Logging.** Use `ILogger<T>`. `Information` for business events, `Warning` for recoverable
  issues, `Error` for failures. You **MUST NOT** log secrets, tokens, passwords or request bodies
  that carry sensitive data (Contracts 09 and 11).
- **Auth checks.** Use policy attributes (`[Authorize(Policy = "AdminOnly")]`,
  `[Authorize(Policy = "CanWrite")]`). You **MUST NOT** write a manual role check in a controller
  method; a check in a method body is invisible to anything that reads endpoint metadata, including
  the API document and any test that audits which endpoints are protected.
- **Nullable reference types.** New projects **SHOULD** set `<Nullable>enable</Nullable>` and mark
  nullable references with `?`.
- **Database changes.** A change to an entity model goes with the `DbContext` mapping and a
  migration in the same changeset. How a migration is written and applied is Contract 07.

### 1.2 API documentation (OpenAPI)

The OpenAPI document **SHOULD** be served only in Development and Testing, not in Production. Turn
on `GenerateDocumentationFile` so that the `///` summary on an action becomes its description. If
you suppress the missing-comment warnings (CS1591, CS1573), leave on the warnings for comments that
are *wrong* (CS1570, CS1574, CS1587, CS1734).

Declare each status code where it originates. A code that middleware or an attribute produces is
added by one operation filter that reads endpoint metadata, so it cannot drift when a controller's
posture changes; a code the action body decides is declared on the action.

| Code | Declared by | Why |
|---|---|---|
| 429 | The operation filter | Comes from rate-limiting middleware. Never declare it on an action. |
| 500 | The operation filter | Comes from the exception middleware. Never declare it on an action. |
| 401, 403 *from authorization* | The operation filter | Come from `[Authorize]`, usually at class level, not from any action body. |
| 401, 403 *returned by the action* | `[ProducesResponseType]` on the action | An `[AllowAnonymous]` action that returns `Unauthorized()`, such as login, would otherwise lose a code it really returns. The filter **MUST NOT** overwrite a response the action already declares. |
| 200, 201, 202, 204, 400, 404, 409, 422, 503 | `[ProducesResponseType]` on the action | The action decides these. |

The filter **SHOULD** also attach the bearer or cookie security requirement **per operation**, not
through a document-level `AddSecurityRequirement`. A document-level requirement can be waived only
by an operation that emits `"security": []`, and the serialiser omits empty collections, so with a
global requirement every anonymous endpoint (login, password reset) still renders as requiring a
credential.

**The trap: one attribute silently deletes the response schema.** ApiExplorer infers the implicit
200 only while an action declares *no* `[ProducesResponseType]` at all. Adding a single attribute,
say a 404, turns the inference off for that action, and its success response becomes a bare 200
with no schema. Nothing fails: the build is clean, the tests pass, the page renders. The schema is
just gone.

So an action that declares one `[ProducesResponseType]` **MUST** declare its success response too,
with the payload type:

```csharp
[HttpGet("{orderId:int}")]
[ProducesResponseType(typeof(OrderDto), StatusCodes.Status200OK)]   // required once 404 is declared
[ProducesResponseType(StatusCodes.Status404NotFound)]
public async Task<ActionResult<OrderDto>> Get(int orderId, CancellationToken ct)
```

This was once found only by diffing the generated document before and after a well-meant
documentation change, which had removed the schema from nearly half of all operations. When you
change anything that affects the document, you **MUST** diff the document; do not review the
attributes and assume. The generated document **SHOULD** be committed to the repository so that
the diff appears in review: read the operation count, the per-code counts, and how many 200s still
carry a schema.

*Enforce with:* a test that generates the document in-process and fails when the committed copy is
stale. If an environment variable makes the test rewrite the file, the test must still fail on
that run, so a run can never pass by writing.

### 1.3 Configuration

Settings resolve in this order; later overrides earlier:

1. `appsettings.json`: defaults.
2. `appsettings.{Environment}.json`: Development, Testing, Production.
3. Environment variables: runtime overrides and every secret.

Many products add a fourth layer: settings an administrator edits in the application, stored in a
table or a file. Two rules keep that layer safe.

- Where a key can come from both a stored setting and configuration, one resolver **MUST** decide
  the precedence, and every reader goes through it. Two readers with two orders give two answers.
- **Deployment identity**, meaning the keys that say which database and which external services
  the process talks to, **MUST** come only from environment variables or `appsettings*.json`,
  never from a stored setting. A process must know where its store is before it can read anything
  from it, and a stored value that outranks the deployment's own configuration lets a restored
  backup point an instance at another instance's data.

New configuration **MUST** be read through a typed options class (`IOptions<T>`) validated at
startup with `ValidateOnStart`, so a missing or malformed setting fails boot loudly instead of
failing at first use, which may be days later in a background job. A new setting **MUST NOT** be
another direct `IConfiguration["Key"]` or `GetValue<T>` read.

*Enforce with:* a count of direct `IConfiguration` reads that CI allows to fall and never to rise.

## 2. Frontend structure

| Purpose | Location | Naming pattern | Example |
|---|---|---|---|
| Route-level pages | `frontend/src/pages/` | PascalCase `.tsx` + co-located `.css` | `Orders.tsx`, `Orders.css` |
| Reusable UI components | `frontend/src/components/` | PascalCase `.tsx` + co-located `.css` | `PageTable.tsx` |
| React Context providers | `frontend/src/context/` | `{Name}Context.tsx` | `AuthContext.tsx` |
| Custom hooks | `frontend/src/hooks/` | `use{Name}.ts` | `useDebouncedValue.ts` |
| API client, query client, query keys | `frontend/src/services/` | camelCase `.ts` | `api.ts`, `queryClient.ts`, `queryKeys.ts` |
| Utility functions | `frontend/src/utils/` | camelCase `.ts` | `accessUtils.ts` |
| Static constants and data | `frontend/src/data/` | camelCase `.ts` | `countries.ts` |
| Global styles and theme tokens | `frontend/src/styles/` | lowercase `.css` | `themes.css` |
| Unit tests | beside the source | `{Module}.test.ts` / `.test.tsx` | `PageTable.test.tsx` |
| End-to-end tests | `tests/e2e/` | `{feature}.spec.ts` | `orders.spec.ts` |

### 2.1 Frontend patterns

- **Functional components only.** Use hooks. No class components, with one exception: an error
  boundary, which React can express only as a class (`getDerivedStateFromError` and
  `componentDidCatch` have no hook). Write it once and share it.
- **Client state.** Use React Context for global client state (the signed-in user, the theme, the
  current tenant) and `useState` for local state. You **MUST NOT** introduce Redux, Zustand or
  another state library unless the change request asks for it.
- **Server state.** Data fetching **MUST** go through TanStack Query, with the query function
  calling the API client. Set the defaults once in `queryClient.ts`, each with its reason written
  beside it (for example `retry: 0`, `refetchOnWindowFocus: false`, a non-zero `staleTime`); a
  query overrides a default only where it has a reason of its own. Components **MUST NOT**
  hand-roll caching, retries or refetch-on-focus around `useEffect`. Pin the TanStack Query version
  exactly: a second copy in the bundle gives a second cache that the first cannot see.
  *Enforce with:* a count of components that call `useEffect`, import the API client and use no
  query hook, which CI allows only to fall.
- **Query keys.** Define keys in one file. You **MUST NOT** reuse another component's key for data
  of a different shape: the second reader receives the first one's cached object and crashes on a
  field that is not there. A test client with a zero cache lifetime hides this, so it shows up
  only in the running app.
- **API calls.** Every HTTP request **MUST** go through the one client in
  `frontend/src/services/api.ts`. It sends the auth cookie (`withCredentials: true`; the frontend
  stores no token) and handles the 401 redirect. You **MUST NOT** create another client instance
  or call `fetch` directly for an API route. Legitimate exceptions are few and each is recorded
  where it is made: an interceptor-free client for a "backend unavailable" overlay, an anonymous
  status probe on the login page, and `fetch` for static non-API assets such as a version file.
- **Routing.** Define routes in one place (`App.tsx`). Protected routes check authentication
  through one hook (`useAuth()`).
- **Permission checks.** Gate UI by role through shared helpers (for example `hasMenuAccess()`,
  `hasFeatureAccess()`). You **MUST NOT** hard-code a role comparison in a component. These checks
  are a convenience for the user, not a security boundary (§3).
- **Styling.** Co-locate a component's CSS beside it. Take colours from the theme's CSS custom
  properties, never from literals. Inline styles are for trivial dynamic values only. Contract 08
  governs page design.
- **Rendering untrusted values.** Render values as text or build the elements.
  `dangerouslySetInnerHTML` is banned, and a direct DOM HTML write (`innerHTML`,
  `insertAdjacentHTML`) is allowed only in a file on a short allowlist whose entry says why each
  interpolated value is safe. Contract 11 governs.

### 2.2 Linting and formatting

ESLint **MUST** run as the first stage of the frontend's verify script and as a landing gate
(`scripts/landing/gates.conf`). Keep it a defect finder, not a style guide: `no-undef` for
JavaScript, the react-hooks rules, and `no-restricted-syntax` bans for `dangerouslySetInnerHTML`
and direct DOM HTML writes. For `.ts` and `.tsx`, use `@typescript-eslint/parser` and turn
`no-undef` off, because the compiler's "Cannot find name" is that guard for TypeScript and the
type check runs in the same verify script.

Whether to run a formatter is a team decision; make it once, at the start. Without one, match the
surrounding code (for example 2-space indentation, single quotes, semicolons). You **MUST NOT**
reformat a file as part of an unrelated change: the diff hides the real edit from the reviewer.

## 3. Security conventions

Contract 11 is the security contract; where the two differ, Contract 11 governs. These rules are
repeated here because they shape everyday code. A violation is a bug.

**Authentication and authorization**

- Backend endpoints **MUST** use `[Authorize]` policy attributes, not manual role checks.
- Permission enforcement **MUST** happen on the server. Frontend permission checks are
  conveniences for the user, not security boundaries.
- You **MUST NOT** store or transmit a secret in client-side code, in `localStorage` or in a
  Git-tracked file. The frontend stores no auth token; it travels in an `httpOnly` cookie.

**Input validation and injection**

- Validate all user input at the API boundary (controllers and DTOs), with data annotations or
  validation attributes.
- Use LINQ or parameterised queries. You **MUST NOT** concatenate user input into a SQL string.
- You **MUST NOT** render user-generated HTML on the frontend (§2.1).
- Validate and restrict file uploads: check type, size and content. Do not trust the
  client-provided filename or MIME type.

**Secrets and configuration**

- You **MUST NOT** hard-code a secret, connection string or credential in source.
- Secrets reach the process through environment variables at runtime (§1.3).
- You **MUST NOT** log secrets, tokens, passwords, full authorization headers or request bodies
  that carry sensitive data.

**Dependencies**

- Before adding an npm or NuGet package, verify that it is actively maintained and has no known
  critical vulnerability (Contract 01, Rule 6).
- Check for vulnerable dependencies regularly: `npm audit` (frontend),
  `dotnet list package --vulnerable` (backend).

**CORS and transport**

- CORS is one named policy. You **MUST NOT** add a wildcard (`*`) origin for production.
- All production traffic is HTTPS, terminated at the gateway (Contract 13). Do not weaken
  transport security.

## 4. Shared conventions

- **API contract.** The backend returns camelCase JSON and the frontend expects it. You **MUST
  NOT** break this for one endpoint.
- **Role hierarchy.** Define the roles and their order once on the backend (`RoleConstants.cs`)
  and mirror them in exactly one frontend file. A role name typed as a string anywhere else is a
  defect waiting for the next rename.
- **Dates and time.** The backend stores UTC, and the frontend formats for display. Backend code
  **MUST NOT** call `DateTime.Now`, `DateTime.Today` or `DateTimeOffset.Now`; use `DateTime.UtcNow`
  or an injected `TimeProvider`. Local-clock reads make a value depend on the server's time zone,
  which differs between a developer's machine, CI and production.
  *Enforce with:* an architecture test that fails on the local-clock getters in backend code,
  with `DateTime.UtcNow` as a canary proving that the test sees property getters at all.
- **Correlation IDs.** Every request gets a correlation ID from middleware at the front of the
  pipeline. Preserve it when you add middleware, and carry it into log scopes (Contract 09).

## 5. TypeScript policy

New frontend files **MUST** be TypeScript (`.ts` / `.tsx`) under a strict `tsconfig.json`
(`"strict": true`, `noEmit`; Vite builds, `tsc` only checks). The type check **MUST** run in the
frontend's verify script and as a landing gate. `any` needs a written reason (Contract 01, Rule 8).

A project that carries legacy `.js` / `.jsx` files follows three further rules.

- A legacy file **MUST** be converted when it is substantially edited, never in bulk. Agree what
  "substantially" means and write it down, for example a change of at least 50 lines or at least
  20 % of the file. Where nothing measured the size of an edit, feature work kept editing legacy
  files in place and no conversion was ever asked for.
- A conversion commit renames the file and adds types, and **MUST NOT** do anything else, so a
  reviewer can see that no behaviour moved with it. The conversion lands before the feature edit,
  as its own commit.
- While both kinds of file exist, set `verbatimModuleSyntax` in `tsconfig.json`. Without it the
  bundler may drop an import it guesses is type-only when a `.jsx` becomes `.tsx`, and a lost
  side-effect import is a behaviour change that no type check reports. A `.ts` file that imports a
  `.jsx` module gets inferred types; that is expected.

*Enforce with:* a CI count of `.js` / `.jsx` files under `frontend/src` that may only fall, and a
landing gate that compares each legacy file's diff size with the threshold.

## 6. Stack policy

- Version numbers live in the manifests (`global.json`, the `.csproj`, `package.json`), not in
  prose. A document that states a version is wrong after the next upgrade.
- Compiler warnings become errors one ID at a time: add an ID to `WarningsAsErrors` in the
  `.csproj` when the tree is clean of it. You **SHOULD NOT** turn on a blanket
  `TreatWarningsAsErrors` or an analyser bundle over a tree that is not already clean; the result
  is a wave of suppressions, and a suppression hides the next real warning as well as the old one.

## How to adopt this contract

- Fix the folder names in §1 and §2 to your repository's and keep the naming patterns. Decide
  where tests live (`tests/` beside `backend/` and `frontend/`, unit tests co-located) and say so.
- Name your authorization policies and your role hierarchy, and the one frontend file that
  mirrors them.
- Decide formatter or no formatter (§2.2), and, if you carry legacy JavaScript, the
  "substantially edited" threshold (§5).
- Write the OpenAPI operation filter and commit the generated document early. The missing-schema
  trap (§1.2) is far cheaper to prevent on ten endpoints than to repair on three hundred.
- Turn these into checks first: the stale-OpenAPI-document test, the local-clock architecture
  test, and typed options with `ValidateOnStart` for the first setting you add.
