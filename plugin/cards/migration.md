---
name: migration
paths: /Migrations/\d{14}_[A-Za-z0-9_]+(\.Designer)?\.cs$|ModelSnapshot\.cs$
---
Contract 07 — Data and migrations (this file is a Postgres migration):
- One timestamp per migration (M8). The landing train refuses a branch whose migration shares a
  14-digit timestamp with one on main or on a queued branch: give yours its own slot.
- A migration is idempotent (M3): `IF NOT EXISTS` / `IF EXISTS`, `CREATE OR REPLACE`, so a re-run
  is inert.
- Expand, migrate, contract (M5): every migration is backward compatible with the build that is
  already running. The new code must work before the old column goes.
- A destructive migration (a drop, a rename, a narrowing type change) lands only after the code
  stopped using what it removes (M6), names its restore point in the commit message, and is a
  VISIBLE change.
- A large backfill runs batched and resumable, never in one transaction (M7).
- Do not mix hand-written and generated migrations in one project (M2).
- Moving data between tables: compare VALUES, not row counts. Fidelity is lost quietly.
- Before dropping a table or column, grep for its NAME, not for the entity type.
Full contract: docs/contracts/07-data-and-migrations.md
