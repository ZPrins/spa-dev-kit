# Contract 04 — Testing Strategy

This contract governs which tests a change needs, where they live, what a green result is and is
not evidence of, and when a change is done. It holds the canonical **Definition of Done** (§8). Read
it before writing a test, before trusting a green run, and before calling a change complete.

Testing is part of implementation, not a follow-up task. When you change code, you change or add
tests in the same changeset.

## 1. Mandatory testing rules

1. Every non-trivial behaviour change **MUST** include new or updated tests in the same changeset.
2. A defect fix **MUST** add a regression test that would have caught the defect.
3. Tests **MUST** cover the happy path, at least one failure path, and the key edge cases.
4. If a required test cannot be added now, document why and define a concrete follow-up.
5. You **MUST NOT** write a test that passes whatever the implementation does. Verify that the test
   can fail: run it without your fix and watch it go red. You **MUST NOT** assert on a value the
   test itself set the system up to echo back, and **MUST NOT** mock the unit under test.
6. A test that cannot run **MUST** fail. It **MUST NOT** return early and pass. A test that returns
   when its database, its data or a table is missing passes without asserting anything, which is the
   defect rule 5 forbids (§6.4).

## 2. What type of test to write

Choose by what the change affects.

| Change | Required test | Tool |
|---|---|---|
| Utility function, data transformation (frontend) | Unit test | Vitest |
| React component behaviour (render, interaction, state) | Unit test with Testing Library | Vitest + `@testing-library/react` |
| Form validation, input handling | Unit test | Vitest |
| API contract shape (request and response DTO) | Contract test against the committed OpenAPI document (Contract 10) | `dotnet test`, Vitest |
| Service method, business logic (backend) | Unit test | xUnit, `dotnet test` |
| Query, read path, write path, migration | Database test against real Postgres, marked with the project's database category | `bash scripts/landing/with-postgres.sh dotnet test --filter "Category=Database"` |
| Architecture invariant (what may reference what) | Architecture test that computes the invariant from the compiled code; do not keep a prose list | xUnit, in the fast suite |
| Module boundary, cross-module change | Boundary check (Contract 06) | Script or architecture test |
| API endpoint behaviour | Test through the HTTP pipeline (`WebApplicationFactory<T>`) asserting status, response shape, authorization and tenant scope | xUnit |
| User journey (sign in, navigate, act) | End-to-end test | Playwright |
| Sign-in flow, permission gating, routing | End-to-end test | Playwright |

Three rules sit behind the table:

- **Query logic MUST be tested on real Postgres, not on the in-memory EF Core provider.** The
  in-memory provider passes what Postgres fails: it does not translate the query to SQL, and it has
  no collation, no transactions and no constraints. A test of translation, ordering, uniqueness or
  transactional behaviour on that provider proves nothing about production.
  *Enforce with:* a count of test files that reference `UseInMemoryDatabase`, held so that it can
  only fall.
- **An API endpoint SHOULD be tested through the HTTP pipeline.** A manual `curl` check is an
  allowance for a team that has not built the test host yet, and it **MUST** be described in the
  change summary when used. A direct call to the controller method skips routing, model binding,
  authorization and filters, which is where endpoint defects live. Every test host **SHOULD** be
  built through one shared helper, so that no test host can reach a real database or a real
  external service.
- **End-to-end tests SHOULD run in CI.** A Playwright suite that runs only on developers' machines
  is verified locally or not at all. A reasonable target: a Chromium smoke run on every change, the
  full suite on `main`, and a cross-browser matrix nightly.

## 3. Risk-based test depth

Scale the effort to the risk.

- **Low risk** (cosmetic, local refactor): existing tests pass. New tests are usually not needed.
- **Medium risk** (business logic): unit tests and contract tests. Add an integration or end-to-end
  test if a user-facing flow is affected.
- **High risk** (authentication, schema, middleware, cross-module): unit, integration and end-to-end
  evidence. It **MUST** include negative-path assertions: what happens when authentication fails,
  input is invalid, or permission is denied.

## 4. Test file conventions

### 4.1 Unit tests (Vitest)

- Location: co-located beside the source as `{Module}.test.ts` when the test targets one module; in
  a separate test folder (for example `frontend/tests/`) when it renders a page or spans modules. A
  project picks its locations and states them once.
- A test of a TypeScript module is TypeScript too (`.test.ts` / `.test.tsx`). Lint and the type
  check **MUST** cover the test files as well as the source: a tree the type check does not include
  reports no errors because nothing looked.
- Mocks: `vi.mock()` for services, context and external dependencies; never for the unit under
  test.
- Render with `@testing-library/react` (`render`, `screen`, `fireEvent`, `waitFor`).
- One setup file, named in the Vitest configuration.

### 4.2 End-to-end tests (Playwright)

- Location: one folder, `{feature}.spec.ts`.
- Authentication: a setup project signs in once and stores the session state; tests reuse it.
- Browser: Chromium by default. Tests that depend on shared state run serially on one worker and
  are kept in their own project.
- Scripts: a full run and a smoke run of the key flows.

### 4.3 Test quality

- Tests are first-class code. Keep them clean, readable and maintained.
- When the same setup appears in several tests, extract a shared helper or fixture.
- If you meet a flaky test during your work, stabilise it in the same changeset when practical.
  Contract 03 §3 has the quarantine rule for one you cannot fix at once.
- A new module or feature **SHOULD** include test scaffolding when it is created, even if full
  coverage comes later.
- Test data **SHOULD** be built by builders or named data packs with the relevant fields explicit,
  not by large fixture blobs where the one meaningful value hides in noise. Database state a test
  needs beyond the baseline is applied by a named pack to that test's own database.

## 5. Database tests

Database tests **MUST** run against a throwaway database built from a known baseline, never against
the database a developer's connection string names. Contract 03 §2.1 states the five rules: the
baseline is what a real installation has and is proved before use; tests do not share state; a
shared connection string is an administrative endpoint only; extra state is added per test class.

`scripts/landing/with-postgres.sh` is the kit's simple version: one Postgres container per command,
removed afterwards, reached through `TEST_POSTGRES_CONNECTION`.

Why these rules exist. In one product, nothing provisioned the one database all the database tests
shared. Measured on a fresh container, about three quarters of those tests **passed against a
completely unmigrated database**: some returned early behind a "does the schema exist" check, others
asserted over zero rows, which is trivially true, and one guard passed on an empty database and
failed the moment the schema was real. Three runs of the same command against identical fresh
containers produced three different sets of failures, with only a third of them in common, because
the result depended on which test class ran first. A green run was evidence of almost nothing.

What a green database run is evidence of, once the rules hold:

- The baseline was built by the application's own first-boot path and proved. A failed proof fails
  every dependent test with the reason.
- Each verdict is a statement about the code, not about the order the classes were scheduled in.
- An **unreachable server is a loud failure** of every test that needs it, not a quiet pass. A
  fixture that fails when it cannot provide a database replaces the
  `if (database is null) return;` opening that once let a single class report forty-five passes over
  assertions that never executed.

What it does not settle: a test that still returns early on absent **data** passes exactly as
before. Making "no database" loud does not make "no rows" loud. Find those tests and convert them
to build the state they need (§1 rule 6).

*Enforce with:* a count of early-return guards in test code, held so that it can only fall; a ban
on per-test opt-out environment variables.

## 6. Verification traps: read before trusting a green result

The tooling on this stack has several ways to **report success while running nothing, or while
running something other than what you just wrote.** Each has cost real time.

### 6.1 A filter that matches zero tests exits 0

`dotnet test --filter "Category=Databse"` (a typo) matches nothing and succeeds. So does a correct
filter combined with a `.runsettings` file that carries its own filter: vstest **ANDs** a
command-line `--filter` with the runsettings one and does not replace it, so asking for a category
the settings file excludes runs zero tests and exits 0. Pass the settings file that admits the
category.

Vitest fails when no test file matches, and a gate **MUST NOT** turn that off (`passWithNoTests`
in Vitest, `--pass-with-no-tests` in Playwright). A name pattern is different: `vitest run -t
<name>` that matches no test inside the files it loaded reports them skipped and still exits 0.
Always read how many tests executed.

### 6.2 The default run excludes categories

If the fast run excludes database tests, benchmarks or end-to-end tests, a bare green `dotnet test`
or `npm test` says nothing about any of them. Know which suites the command you ran covers, and say
which you ran.

### 6.3 `--no-build` runs the last binary that built

`dotnet test --no-build` after a failed build tests the previous binary. It has produced "thousands
passed" over a test project that did not compile, and it has made a correct fix look ineffective.
Read `Build succeeded` first, and treat any result from a run whose build failed as void.

Related: `dotnet build` prints `0 Warning(s)` when it compiled nothing, because an incremental build
that is up to date emits no diagnostics. Use `dotnet build -t:Rebuild` (or `--no-incremental`) to
list warnings.

### 6.4 A test that stands down passes

A test that begins `if (!await CanRunAsync()) return;` is green when there is no database, no
schema or no data. xUnit reports it as passed, not skipped. In one audit, a class of nineteen tests
had eighteen behind such a guard. A test that needs something **MUST** create it or fail (§1
rule 6, §5).

### 6.5 A broken settings file aborts every test

A literal `--` inside an XML comment is illegal XML. In a `.runsettings` file it aborts the run
before one test executes. This has broken four settings files in one repository. Keep comments in
settings files free of command-line flags.

### 6.6 A suite that is green over wrong output

A feature was recorded as shipped with 42 passing tests for 18 days while the table it wrote held
**zero rows**. Every test was a unit test over synthetic input; nothing exercised the path real
data arrives by, which is where the first real file failed. Before trusting a feature's status,
check that at least one test covers the path real input takes, and that the feature has in fact
processed real input.

For the same reason "the tests are green" does not prove a refactor preserved behaviour. The proof
is a before-and-after comparison of the output (Contract 03 §7).

### 6.7 A shared checkout vouches for more than your change

A green suite in a checkout that several sessions share vouches for your change *combined with*
whatever else was on disk at the time, not for your change alone. Work in your own worktree.

In a shared checkout you **MUST NOT** run an unscoped `git stash`, `git checkout .`,
`git reset --hard` or `git clean`: they are whole-tree operations that silently discard other
sessions' work in progress. To prove a test fails without your fix, copy the file aside, revert it,
run, and restore. Stage and commit by explicit path, never `git add -A`. The
`git-shared-checkout-guard` hook refuses the whole-tree commands.

## 7. What a green run must prove

A green result is evidence only of what executed. Know what ran before you trust it.

- **Every suite MUST assert an executed-count floor, so that zero matched tests fails the job.**
  This applies to each suite separately: the fast backend suite, the database suite, Vitest (files
  and tests) and Playwright. A floor is the count CI last executed; a result with any test that did
  not execute (skipped, not run) is refused.
- **A floor MUST NOT be lowered without a stated reason.** Compare the floors file with its copy at
  the merge-base with `main` and refuse an unexplained drop. Slack above a floor is reported, not
  enforced.
- **Coverage SHOULD be collected per suite and held at its high-water mark**: it may rise, and may
  not fall below the recorded mark less a small tolerance. Do not set an absolute threshold.

*Enforce with:* a CI step after each suite that reads the result file (TRX, Vitest JSON, Playwright
JSON), compares the executed count with a committed floor, and fails on zero, on a shortfall, or on
any test that did not execute.

## 8. Definition of Done

A change is done **only** when all of these are true:

1. The code compiles for every touched layer (`dotnet build`, `npm run build`).
2. The relevant quality gates pass (Contract 03 §2): `dotnet test`, and for frontend work
   `npm run lint`, `npm run typecheck` and `npm test`; the module boundary check when a module
   boundary was touched (Contract 06); the contract reference check when a contract was edited
   (Contract 03 §2.4). You stated which ones you ran.
3. Behaviour changes are covered by automated tests, or a justified exception is documented.
4. A high-risk change includes a rollback or containment note.
5. API, DTO and database contract changes are documented, and the committed OpenAPI document is
   regenerated when the API surface changed (Contract 10).
6. The verification commands and their outcomes are stated, including how many tests executed.
7. **A change with a database test has run the database suite and says so.** That suite runs against
   a throwaway database built from the baseline, not the database a connection string names (§5).
   A new database test class gets its database from the shared fixture or provisions its own; there
   is no third way.
8. **A change on a data path states which tenants it was verified against** (Contract 12). Tenant
   scope is fail-closed: a probe or page sweep that selects no tenant measures nothing, and its
   empty result reads as a pass. Name at least one concrete tenant; "all tenants" names none.
9. **A change to runtime behaviour states where its telemetry appears**: which log channel or
   metric shows it (Contract 09). This matters most for a new endpoint, a new background job type
   or a new hosted service.

*Enforce with:* a check on the commit message or pull request description that requires a
`Tenants verified:` line when the diff touches data access, controllers or raw SQL, and a telemetry
line when it adds an endpoint, a job type or a hosted service; each accepts `n/a — <reason>`.
Whether the named tenants were really checked stays a matter for review.

### 8.1 Additional criteria for security-sensitive changes

When the change touches authentication, permissions, sensitive data or migrations (Contract 11):

1. Threat and regression risks are stated.
2. Negative paths are validated, not only happy paths.
3. Logs do not leak secrets, tokens, passwords or sensitive payloads.
4. Permission checks are enforced on the server, not only in the UI.

### 8.2 Documentation updates

Update the relevant documents when any of these change:

- the developer workflow, or the build and run commands;
- API behaviour or shape (endpoints, request and response formats);
- the database schema or the migration procedure;
- operational runbooks or troubleshooting steps.

## How to adopt this contract

- Name the suites and their commands in `scripts/landing/gates.conf`: the fast backend suite, the
  database suite (through `scripts/landing/with-postgres.sh`), Vitest, and Playwright if it runs as
  a gate. Pick the category that marks a database test and use it everywhere.
- Decide where frontend tests live (§4.1) and where end-to-end tests live (§4.2), and write the
  paths into this file.
- Decide what "tenant" means for Definition of Done item 8 (Contract 12). A single-tenant product
  deletes the item.
- Build the executed-count floor first (§7). It is the one check that turns every "ran nothing"
  trap in §6 from a silent pass into a red job.
- Next, make the database fixture fail when it cannot provide a database, and count the remaining
  early-return guards (§5, §6.4) so the number can only fall.
- Then add the HTTP-pipeline test host (§2) so that endpoint tests stop depending on manual checks.
