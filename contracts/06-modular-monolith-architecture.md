# Contract 06 — Modular monolith architecture

This contract governs the shape of the ASP.NET Core backend: one deployable application divided into
modules with enforced boundaries. Read it before adding a backend file, calling code that belongs to
another area, touching persistence, adding a background job, or introducing a new piece of
infrastructure. It overrides any older folder convention (Contract 02) for new backend work and for
code that is being moved.

## 1. The architecture decision

- The backend is **one application with one API surface and one Postgres database**. It is not a set
  of services, and there are **no distributed transactions**.
- It is a **strict modular monolith**: every module has a named owner, an isolated domain, its own
  application layer, its own infrastructure and its own public contract.
- A module is drawn so that it *could* be extracted into a service later. Extraction is a decision
  taken when a measured need justifies it, never a default.

The point is to avoid distributed-systems cost while still preventing the sprawl in which every class
may call every other class.

**One codebase is not one process.** The same build is often deployed as two processes: one serves
HTTP, one runs background work. State a process keeps in memory is invisible to the other.

- Module code **MUST NOT** rely on process-local state (a static field, an in-memory dictionary, a
  singleton's private list) to pass information from the code that does work to the code that
  reports on it. Shared state lives in the database.
- Lesson: a job's status was kept in memory by the worker and read by a controller. In development,
  where one process does both, everything worked. In production the status stayed at "queued" for
  good and its button stayed disabled, because the API process never saw the worker's memory.

## 2. Modules and ownership

A module is a business capability, not a technical layer. `Orders`, `Catalog`, `Billing` and
`Identity` are modules; `Services`, `Helpers` and `Repositories` are not.

- The team **MUST** keep a module catalogue: one table listing each module, its owner and its
  responsibilities. For example:

  | Module | Owner | Responsibilities |
  |---|---|---|
  | Identity | Platform | Sign-in, users, roles, permissions, sessions, two-factor |
  | Catalog | Core domain | Products, categories, prices |
  | Orders | Sales | Carts, orders, order lines, fulfilment status |
  | Billing | Finance | Invoices, payments, refunds |

- Every backend type **MUST** belong to exactly one module or to the shared kernel (§6). A change
  starts by naming the module it belongs to; "it does not fit any module" is a design question to
  settle before writing code, not a reason to create a miscellaneous folder.
- A catalogue describes the target. Where a module is listed but not yet built, say so in the
  catalogue. A document that states its target as if it were met sends readers looking for folders
  and tables that do not exist.

## 3. Module layout

```text
backend/
  Modules/
    <ModuleName>/
      Api/                  controllers or minimal-API endpoints
      Application/
        Facades/            the entry point other modules call
      Domain/               entities, value objects, domain rules
      Infrastructure/       EF Core mappings, repositories, external clients
      Contracts/            DTOs, commands, queries, enums: the public types
      IntegrationEvents/    events this module publishes to others
      BackgroundJobs/       hosted services and job handlers the module owns
      DependencyInjection.cs
  Shared/
    Kernel/
    Contracts/
    Observability/
    Exceptions/
```

- New backend work **MUST** be placed in a module folder of this shape. Legacy folders
  (`Controllers/`, `Services/`, `Models/`, `DTOs/`) remain valid only for areas not yet moved.
- A module registers its own services in its `DependencyInjection.cs`; the host calls one extension
  method per module. The host **SHOULD NOT** register a module's internal types one by one.
- Migration is module by module. Keep existing folders while a module moves; do not mix a move with
  a behaviour change in one commit.

## 4. A module's public contract

A module exposes exactly three things. Everything else is internal.

| Public | What it holds |
|---|---|
| `Contracts` | DTOs, commands, queries, enums and other types a caller needs |
| `Application.Facades` | The interfaces other modules call; the only entry point for a cross-module call |
| `IntegrationEvents` | Versioned events the module publishes |

- Code in one module **MUST** reach another module only through that module's `Contracts`,
  `Application.Facades` or `IntegrationEvents`.
- Code in one module **MUST NOT** reference another module's `Domain`, `Infrastructure`, `Api`,
  repositories, `DbContext` mappings, background jobs, or any `Application` type outside `Facades`.
- A facade takes and returns `Contracts` types. It **MUST NOT** leak a domain entity or an EF Core
  entity across the boundary: the first caller that holds another module's entity has coupled itself
  to that module's table.
- Internal types **SHOULD** be `internal` where the project structure allows it, so the compiler
  holds part of the rule.

*Enforce with:* an architecture test, or a script over `using` directives, that fails on a forbidden
namespace reference. Run it as a landing gate (`scripts/landing/gates.conf`). A boundary script that
passes when run by hand but runs in no gate protects nothing.

## 5. Layering inside a module

| Layer | May depend on | Holds |
|---|---|---|
| `Api` | `Application`, `Contracts` | Endpoints only |
| `Application` | `Domain`, `Contracts` | Use cases, orchestration, facades |
| `Infrastructure` | `Application`, `Domain`, `Contracts` | Persistence, external systems |
| `Domain` | nothing | Entities, value objects, rules |
| `Contracts` | nothing | Public DTOs and messages |

- `Domain` **MUST NOT** depend on any other layer, on EF Core, on ASP.NET Core, or on legacy
  folders. A domain rule is plain C# that a unit test can call with no host.
- `Contracts` **MUST NOT** depend on anything. A contract that references a domain type has made the
  domain public.
- **An endpoint parses, validates, authorizes, delegates and shapes the response. An endpoint with
  business logic in it is a defect.** A controller **MUST** call only its own module's `Application`
  layer.
- Lesson: one product's core calculation grew inside a controller until that controller was tens of
  thousands of lines. Nothing could call the calculation without an HTTP request, a background job
  had to imitate one, and each extraction step became a project of its own. Moving the first hundred
  lines out is cheap; moving the last forty thousand is not.
- When a module is moved out of legacy folders, check the direction that a boundary script usually
  forgets: a module file importing a legacy namespace. A `Domain/` folder that imports the old
  `Services` namespace is not pure, whatever the folder is called.

*Enforce with:* an architecture test per layer rule (for example with NetArchTest or a reflection
walk), and a count of lines per controller class that may only fall.

## 6. The shared kernel

`Shared/` holds code every module may use.

- **Allowed:** generic utilities, base abstractions, logging, tracing and telemetry helpers, common
  exception types, the result and error primitives.
- **Forbidden:** business logic, domain rules, module DTOs, repositories, or anything that makes two
  modules depend on each other through it.
- A type **MUST NOT** move to `Shared/` because two modules both want it. Two modules wanting the
  same business type means one of them owns it and the other calls a facade. The kernel is the place
  where a monolith's boundaries quietly dissolve.

## 7. Persistence and data ownership

One physical Postgres database, with an **owner-writes** model.

- Every table **MUST** have exactly one owning module, recorded in the module catalogue or beside
  the mapping. For example: Identity owns `users`, `roles`, `sessions`; Orders owns `orders`,
  `order_lines`; Billing owns `invoices`, `payments`.
- **Only the owning module writes its tables.** Another module **MUST NOT** insert, update or delete
  rows in a table it does not own, by EF Core or by raw SQL.
- Another module reads through the owner's facade, through a read model the owner maintains, or by
  reacting to the owner's integration events. It **MUST NOT** join to the owner's tables in its own
  queries. Where a measured hot read needs a cross-module join, the owner exposes it as a query on
  its facade, so the SQL lives with the tables it reads.
- Only a module's `Infrastructure` layer **MUST** reference the data-access namespace (the
  `DbContext`, connection factories, raw SQL). `Api`, `Application` and `Domain` do not.
- A schema per module is **recommended**: `orders.order_lines`, `billing.invoices`. It makes
  ownership visible in every query and lets a database role enforce it.
- A single shared `DbContext` is acceptable; a `DbContext` per module is not required. But treat the
  shared context as a knot to keep loose: the test database, the migration path and the startup
  code will all come to assume there is one. Each module **SHOULD** contribute its mappings from its
  own `Infrastructure` (an `IEntityTypeConfiguration<T>` the context discovers), so the context does
  not import module internals by name. While the shared context names a module's internals, that
  module cannot be extracted.
- Table names in architecture documents **MUST** be the real names. A document that lists `Orders`
  where the table is `sales_orders` costs every reader a search and teaches them not to trust the
  rest.

Migrations are Contract 07's. Scoping rows to a tenant is Contract 12's.

## 8. Events between modules

| | Domain event | Integration event |
|---|---|---|
| Scope | Inside one module | Between modules |
| Delivery | Synchronous, in process | Asynchronous, through an outbox |
| Shape | Free to change with the module | Versioned (`OrderPlacedV1`) and immutable |

- A domain event **MUST NOT** be visible outside its module.
- An integration event **MUST** be written to an outbox table in the same transaction as the state
  change it reports, and dispatched from there. Publishing after the commit loses the event when the
  process dies between the two; publishing before it announces a change that may roll back.
- A handler **MUST** be idempotent. An outbox delivers at least once.
- A published event is never edited. A change of shape is a new version (`OrderPlacedV2`), with the
  old one published until its last consumer has gone.
- A synchronous need ("is this customer allowed to order?") is a facade call. An asynchronous
  consequence ("an order was placed, raise an invoice") is an integration event. Prefer the event
  when the caller does not need the answer to continue.

## 9. Background jobs

A module may own hosted services, schedulers and job handlers, in its `BackgroundJobs/` folder.

- A background job **MUST** call only its own module's `Application` layer. Work for another module
  is requested by an integration event or through that module's facade.
- A background job **MUST** be idempotent and safe to retry, and **MUST** record its start, its
  finish and its outcome (status, attempts, last error) in the database.
- A background job **MUST** read current state from the database, never from a cache. Its output is
  acted on, so a stale cached input is a silent wrong answer (Contract 05). The signature of this
  defect is a change that appears to have no effect.
- New queued work **SHOULD** be a job type on the one durable queue the application already has, not
  a new hand-written polling loop. Each hand-rolled loop re-solves leasing, retry and shutdown, and
  solves them slightly differently.
- A timer-driven worker that writes database-wide shared state **MUST** elect one owner across every
  process and every deployment that shares the database. Running two instances does not isolate the
  tables they both write.
- A short lock covering one execution is not enough when independent timers run offset from each
  other. Ownership **MUST** cover the scheduling decision, so a second process does not run the same
  maintenance immediately after the first releases its lock.
- Some hosted services are not jobs and stay hosted services: startup provisioning that must finish
  before the process serves (schema checks, seed data), and per-process services that serve the
  process they run in (a heartbeat, a cache refresh, a metrics sampler). Running one of those "once,
  on whichever process leased it" would be wrong.

*Enforce with:* an architecture test that fails when a job class reads through a cache without a
bypass, and an integration test that runs each job handler twice and compares the result.

## 10. Decision records

- A decision that constrains future work (the auth model, a module split, a third-party platform, a
  job framework) **MUST** be recorded as an architecture decision record in `docs/adr/`. A contract
  states the *what* and cites the record for the *why*.
- A second database engine, cache layer, message broker or runtime **SHOULD NOT** be added without
  such a record, stating the measured need it serves and the operational cost it accepts.
- A reversed decision gets a new record that supersedes the old one. Lesson: a job framework was
  adopted by decision record, never ran a job, and was removed a month later. The record of the
  removal is what stops the next person proposing it again without the facts.

## 11. Workflow and Definition of Done

For a backend change that is not trivial:

1. Name the owning module. Identify every other module the change touches.
2. Change `Contracts`, facades and integration events first; they are the agreement between modules.
3. Implement the smallest safe change, with tests for the happy path, a failure path and an edge
   case (Contract 04).
4. Run the boundary check and `dotnet build`, then the landing gates (`bash scripts/landing/gates.sh
   --quick`; Contract 03).

A change is done only when, in addition to Contract 04:

- module boundaries are respected, and no boundary check was edited or bypassed to make it pass;
- every cross-module call goes through `Contracts`, a facade or an integration event;
- every new table has an owner, and no module writes a table it does not own;
- a change to auth, a public DTO, persistence or a cross-module event carries a risk note and a
  rollback plan in its commit message.

## How to adopt this contract

- Write your module catalogue: modules, owners, responsibilities, and which are built today. Record
  each table's owner.
- Decide and record (as decision records) whether you use a schema per module, one `DbContext` or
  several, and which durable job queue background work runs on.
- Name your legacy folders and state that they are closed to new work.
- Turn these into checks first: the cross-module reference rule (§4), `Domain` depends on nothing
  (§5), and only `Infrastructure` references data access (§7). Add them to
  `scripts/landing/gates.conf` so they run on every landing.
- If the codebase already breaks a rule, count the violations and let the count only fall, instead
  of weakening the rule to match the code.
