---
name: tenancy-scope
paths: (Tenant|Tenancy|Company|Organi[sz]ation|Workspace)[A-Za-z]*\.cs$
---
Contract 12 — Tenancy and data scope (this file is part of how tenant scope is carried):
- Scope is FAIL-CLOSED: omitting it admits nothing. So an empty screen reads as missing data, and
  any probe, test or benchmark that names no tenant measures nothing.
- The tenant is resolved once at the request boundary and carried. Never re-derive it from client
  input deeper in the code, and check the principal may act for the tenant it names.
- A background job has no HTTP request: it carries its scope explicitly, or it is a named
  cross-tenant elevation.
- Every cache key and every query key includes the tenant.
- A write whose request names no tenant is refused before it runs. Unscoped writes are the
  dangerous case.
- A cross-tenant read is an explicit, named exception with a written reason, never a default.
- A test proves a second tenant's rows are invisible, on an installation that has two.
Full contract: docs/contracts/12-tenancy-and-data-scope.md
