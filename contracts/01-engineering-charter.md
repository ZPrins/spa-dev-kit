# Contract 01 — Engineering Charter

This contract states the principles, the mandatory rules and the risk levels that every other
contract leans on. It applies to every change in the repository: backend, frontend, SQL,
configuration, and documentation that affects runtime behaviour. Read it before any non-trivial
change, and again whenever two rules seem to pull in different directions.

## 1. Tech stack

| Layer | Stack |
|---|---|
| Backend | ASP.NET Core, C#, Entity Framework Core, PostgreSQL (Npgsql), structured logging (for example Serilog) |
| Frontend | React, TypeScript, Vite, React Router, one HTTP client (for example Axios), TanStack Query for server state |
| Auth | Cookie-carried session or token, policy-based authorization, a fixed role hierarchy |
| Testing | xUnit (backend), Vitest + Testing Library (frontend unit), Playwright (end to end) |
| Hosting | Docker, a reverse proxy in front of the application (Contract 13) |

Version numbers live in the manifests, not here (Contract 02 §6).

## 2. The rule that outranks every other

**The implementation may change; existing observable behaviour may not, unless explicitly
approved.**

"Observable" means anything a user, an API caller, an export, a stored row or a downstream job can
see: a number on a screen, a response body, a status code, the order of rows, the timing of a side
effect. A refactor, a performance fix, a dependency upgrade and a file conversion all have the same
obligation: the behaviour after the change equals the behaviour before it, and you can show that.

"Tests are green" is not that proof. A green suite proves only what the suite asserts, and suites
have stayed green over wrong output for weeks. The proof is a before-and-after comparison of the
behaviour itself, captured before the first edit (Contract 03 describes what to capture for each
class of change). A change that is meant to alter behaviour **MUST** say so, and **MUST** be
approved by whoever owns that behaviour before it lands; in this kit that is the `VISIBLE` change
class and its `Owner-Sign-Off:` line (`landing/README.md`).

## 3. Core principles

Follow these in priority order. When two conflict, the higher one wins.

1. **Safety first.** Prefer a small, reversible change over a fast, risky one. You **MUST NOT**
   bypass a safety check; a guard's refusal is information, not an obstacle to route around.
2. **Verify locally.** Every non-trivial change **MUST** be shown correct by commands you ran
   yourself before it leaves your hands.
3. **Minimal blast radius.** Touch only what the change needs. Do not bundle unrelated changes.
4. **Deterministic behaviour.** No hidden side effects, and no environment-specific logic inside
   business code. Randomness in business logic **MUST** take an injectable seed, so a result can be
   reproduced in a test and in an investigation. Retry jitter is not business logic and is exempt.
   The opposite holds for secrets: a token, key or code **MUST** come from a cryptographic
   generator (`RandomNumberGenerator`), never from `System.Random`, seeded or not, because a
   reproducible seed mints reproducible secrets.
   *Enforce with:* an architecture test or lint step that fails on the parameterless
   `new Random()` and on `Random.Shared` in backend code, with a short allowlist for jitter.
5. **Observability.** Preserve or improve logging and diagnostics whenever you change runtime
   behaviour (Contract 09).

## 4. Mandatory rules

1. Every non-trivial change **MUST** include its verification: the commands run and a summary of
   their output.
2. A breaking change to an API, the database schema or observable behaviour **MUST** be called out
   explicitly (see §2; Contract 10 for API changes, Contract 07 for schema changes).
3. A change touching authentication, permissions, tenant scope (Contract 12) or data access
   **MUST** include a risk note saying what could go wrong and how it is contained. A note that
   says only "low" or "n/a" is not a risk note.
   *Enforce with:* a landing gate that requires a non-placeholder risk statement in the commit
   message when the diff touches auth, the request pipeline, controllers or data-access paths.
   Whether the note is true and about the change stays a matter for review.
4. You **MUST NOT** mix a pure refactor with a feature change in one changeset unless they are
   inseparable. A reviewer cannot confirm that a refactor moved no behaviour when behaviour
   changes sit in the same diff.
5. You **MUST NOT** leave `TODO`, `FIXME` or `HACK` placeholders in production code paths. Either
   implement it or record a tracked follow-up outside the code.
   *Enforce with:* a CI step that greps production source for the markers, with zero tolerance
   and no allowlist.
6. You **MUST NOT** add an npm or NuGet dependency without stating the justification and
   confirming that no existing dependency already covers the need (Contract 11 for the security
   side).
7. You **MUST NOT** modify or delete a file you have not read. Understand the current behaviour
   before editing it.
8. You **MUST NOT** introduce an `any` type, an `eslint-disable` comment or a
   `#pragma warning disable` without a written justification on the same line or the line above.
   *Enforce with:* a lint rule or grep that requires a reason after every suppression
   (`// eslint-disable-next-line rule -- reason`).

## 5. Risk classification

Every change falls into one of three levels. Assess honestly; under-stating risk to save effort
moves the cost to whoever finds the defect.

| Risk | Description | Examples |
|---|---|---|
| **Low** | Cosmetic or local refactor with zero behaviour change | A CSS fix, renaming a local variable, updating a comment |
| **Medium** | Business-logic change with existing test coverage | Adding a form field, modifying a service method, updating a DTO |
| **High** | Touches security, persistence, tenant scope, infrastructure or a cross-module contract | Auth and permissions, schema and migrations, the middleware pipeline, an API contract, the backend–frontend interface, which tenant's rows a path can read or write |

When the risk is High, you **MUST**:

1. State a rollback or containment approach: how the change is undone if it breaks.
2. Provide explicit test evidence: commands and results.
3. Flag the risk where a reviewer sees it immediately, not in the last paragraph.

## 6. High-risk areas: always flag these

If a change touches any of the following, you **MUST** state the risk and the mitigation, whatever
the size of the diff:

- Authentication or authorization logic: tokens, sessions, roles, permissions (Contract 11).
- The request pipeline or middleware ordering.
- Database schema, migrations or seed data (Contract 07).
- Cross-module contracts: an API shape, a module facade or an event (Contracts 06 and 10).
- Rate limiting or security headers (Contracts 11 and 13).
- Background services and hosted workers. They run outside the request pipeline, so nothing that
  the pipeline enforces protects them.
- File-system operations: backups, uploads, exports.
- Tenant scope: which tenant's rows a path can read or write (Contract 12).
- Object storage and anything else that holds a copy of production data outside the database.
- The product's core calculation: the logic whose output users act on without checking, such as
  pricing, billing or scheduling. Name yours when you adopt this contract.

## How to adopt this contract

- Replace the stack table with your own, and keep version numbers out of it.
- Decide who "explicitly approves" a behaviour change (§2) and record it; the kit's landing train
  expects that person's `Owner-Sign-Off:` on every `VISIBLE` commit.
- Add your product's core calculation and any other always-flag area to §6.
- Decide where a risk note lives (commit message or pull-request body) so that Rule 3 can be
  checked mechanically.
- Turn these into checks first: the `TODO`/`FIXME`/`HACK` grep (Rule 5), the unseeded-randomness
  test (Principle 4), and the reason-required rule for suppressions (Rule 8). All three are cheap
  and never need judgement.
