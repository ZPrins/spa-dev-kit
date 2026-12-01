---
name: writing-tests
paths: Tests?\.cs$|\.(test|spec)\.[cm]?[jt]sx?$
---
Contract 04 — Testing (this file is a test):
- A test must be able to fail. Prove it once: break the code (or revert your fix), watch it go red,
  restore. Copy the file aside to do that; never use a whole-tree git command in a shared checkout.
- A test that cannot run MUST fail, not pass. No "skip when there is no database" and no early
  return when the data is missing: that is a silent green.
- Database tests run against a throwaway database built from a known baseline, never the one a
  developer's connection string names (`scripts/landing/with-postgres.sh`). No in-memory provider
  standing in for Postgres.
- Never assert on a value the test itself set the system up to echo back, and never mock the unit
  under test. Cover the happy path, a failure path and the key edge cases.
- Tests of tenant-scoped code prove a second tenant's rows are invisible (Contract 12).
- "Shipped, tests green" does not mean the feature ever handled real data: cover the real entry
  path, not only synthetic inputs to an inner function.
Full contract: docs/contracts/04-testing-strategy.md
