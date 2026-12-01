# Engineering contracts

Thirteen binding contracts for a single-page app built on React (TypeScript), ASP.NET Core and
Postgres, written for the people and the coding agents who change it. Each one states rules as
**MUST**, **MUST NOT** or **SHOULD**, gives the reason, and says how a team could check it. Every
MUST is mandatory. Every SHOULD is the default unless you write down why not.

They were distilled from the contracts of one production application. The incidents quoted as
"Lesson:" are real; the product, its customers and its code have been removed.

## Index

| # | Contract | Read when |
|---|---|---|
| 01 | [Engineering charter](01-engineering-charter.md) | Any change: principles, risk levels, mandatory rules |
| 02 | [Codebase conventions](02-codebase-conventions.md) | Naming, folder layout, configuration, TypeScript policy |
| 03 | [Implementation workflow](03-implementation-workflow.md) | How to make a change, which gates to run, how it lands |
| 04 | [Testing strategy](04-testing-strategy.md) | Writing a test, trusting a green result; the Definition of Done |
| 05 | [Performance and scalability](05-performance-and-scalability.md) | A query, an index, a cache, a list read, a background job, a benchmark |
| 06 | [Modular monolith architecture](06-modular-monolith-architecture.md) | Adding files, crossing a module boundary, touching persistence |
| 07 | [Data and migrations](07-data-and-migrations.md) | A schema change, a migration, moving data, backups |
| 08 | [UI page design](08-ui-page-design.md) | Adding, restyling or reviewing a page or a dialog |
| 09 | [Observability](09-observability.md) | Logging, metrics, a health endpoint, an alert |
| 10 | [API design](10-api-design.md) | An HTTP endpoint, a DTO, an error body, the frontend API client |
| 11 | [Security](11-security.md) | Authentication, sessions, authorization, secrets, CORS, headers, uploads, dependencies |
| 12 | [Tenancy and data scope](12-tenancy-and-data-scope.md) | Anything that reads or writes one tenant's data (skip if single-tenant) |
| 13 | [Edge and gateway](13-edge-and-gateway.md) | A gateway config, a deploy file, anything in front of the API |

For any change that is not trivial, read **01**, **03** and **04** first.

## Which contract wins

1. A higher number does not override a lower one unless a rule below says so.
2. **A conflict between two contracts is a defect.** Fix one of them in the same change. Do not pick
   a winner, and do not write a precedence rule to cover it.
3. Production safety and tenant-scope correctness (**12**) win over every other contract.
4. **04** is the one Definition of Done. Extra criteria in another contract add to it and never
   replace it.
5. **06** overrides **02**'s backend folder layout for new code.
6. **08** overrides **02**'s styling guidance for the shape of a page; **02**'s file layout still stands.
7. **10** governs the shape of the HTTP boundary. It defers to **05** for caps and page cost, to
   **08** for the page tables a list feeds, and to **11** for that boundary's security.
8. **11** governs security. It defers to **10** for boundary shape, to **12** for who may see which
   rows, and to **13** for where a header is set. **13** says where an edge header is set; **11**
   says what it must say.
9. **09** owns the logging rules; other contracts cite them.

## Adopting them in a repository

1. Copy this folder to `docs/contracts/` (the kit's rule cards point there).
2. Work through the *How to adopt this contract* section at the end of each file: name your
   reference page, your tenant key, your timeouts, your folder names.
3. **Mark what your code does not meet yet.** For each MUST your codebase breaks today, write
   "Known gap:" and the plan beside it, and never widen the gap. A MUST nobody can satisfy teaches
   people and agents that MUSTs are decorative.
4. Delete what does not apply (contract **12** for a single-tenant product) instead of leaving a
   rule nobody follows.
5. Turn rules into checks, starting with the ones each contract's adoption section names. A rule
   that only exists as prose is read by about one session in ten; see
   [the kit's README](../README.md) for the rule cards that carry the short version to an agent at
   the moment it edits the matching file.

A contract describes code that exists. If a rule cannot be complied with, that is a defect in the
contract: fix the contract.
