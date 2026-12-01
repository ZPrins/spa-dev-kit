# Contract 07 — Data and Migrations

This contract governs how the Postgres schema changes, what a new table must carry, how a dataset
is moved from one table to another without losing fidelity, and what backup and restore must
prove. Read it before writing a migration, adding a table, dropping or renaming anything, or moving
data. What a query may cost is Contract 05; tenant scope is Contract 12.

Every **MUST** is mandatory. Every **SHOULD** is the default unless the change says why not.

---

## 1. What the database owns

Postgres is the system of record: it holds everything a user typed or imported, and it is the only
copy.

1. **Anything derived MUST be rebuildable** from the source rows plus a re-run of the job that
   produced it. A read model, a rollup or a denormalised copy is never the only copy of anything a
   user entered.
2. **Derived data MUST NOT be kept in two places.** It is written once, to one home. A copy of
   source data kept for a different read shape is allowed when it is named as a copy and something
   rebuilds it.
3. Prefer moving a dataset outright over keeping two copies. **Two copies need a reconciler; one
   copy does not**, and a reconciler's cost is permanent.
4. Partitioning, and any Postgres extension feature that changes how a table is stored (compression,
   retention policies, continuous aggregates), **SHOULD** be adopted per table on a measured need
   stated in the change, not applied by default. The clearest measured need: a table whose rows are
   written once by a job and removed a whole job at a time, where cleanup is a mass `DELETE` plus
   vacuum. Partitioned by that key, the cleanup is a partition drop.

*Enforce with:* an architecture test that lists every table the EF model maps and fails on a table
that appears in two places without a named reason.

---

## 2. Moving a dataset between tables

This applies when a dataset changes its home: a table is split, merged, re-keyed, or replaced by a
differently shaped one.

1. **A move MUST use dual-read verification**: write both, read both, compare the results, serve
   the old one until divergence is zero, then switch. The switch is a deploy-scoped configuration
   value that selects the table for that one dataset, and the move's contract step (M5) deletes it
   together with the old path. It is not a product feature flag and does not outlive the move.
   Contract 04 sets the evidence standard; the evidence goes in the commit message or a file it
   names.
2. **Compare values, not counts.** The comparison stage is not a formality. In one move it caught a
   numeric column silently truncated from 28 digits to 19, and a text decode that returned `O\'Neil`
   for `O'Neil`. The row counts matched in both cases, and neither would have failed a build, a test
   or a review. Compare API responses byte for byte, per tenant, at every step.
3. **Tenant scope MUST be preserved across a move.** Scope is fail-closed (Contract 12); a new query
   path that forgets it admits nothing, which is visible, or everything, which is a leak. Verify per
   tenant, not once.
4. **Grep for the table name, not the entity type**, before dropping the old table. Removing every
   EF reference once compiled and kept the whole suite green while raw SQL still read the table; the
   first request after the drop was a 500.

---

## 3. Migrations

How the schema changes. Rules are labelled **M1–M8** so they can be cited.

**M1. One discoverable migration per file.** Schema changes are migration classes in one folder
(for example `backend/Migrations/`), named `<14-digit timestamp>_<Name>.cs`. The team chooses once
whether migrations are hand-written or generated, and records the choice here. A hand-written EF
Core migration **MUST** carry both `[DbContext(typeof(AppDbContext))]` and
`[Migration("<timestamp>_<Name>")]`, with the id matching the file name. **Without both attributes
EF never discovers the class and it silently never runs.** Three such files once sat in a
repository for months, reviewed and merged, having changed nothing.
*Enforce with:* an architecture test that reflects over every `Migration` subclass, scans the
folder, and fails when the two lists differ.

**M2. Do not mix the two styles.** Where migrations are hand-written, the model snapshot is a
deliberate stub, and `dotnet ef migrations add` **MUST NOT** be run: scaffolding against a stub
snapshot emits the whole schema as one new migration. No new `.Designer.cs` appears. Where
migrations are generated, the snapshot is real and every migration is scaffolded; a hand-edited
one says so in a comment.

**M3. A migration MUST be idempotent**: `IF NOT EXISTS` / `IF EXISTS`, `CREATE OR REPLACE`, or a
conditional `DO` block, so a re-run is inert. A restored archive or a realigned migration history
can replay one, and a crash on replay is a defect, not behaviour to preserve.

- Judge it **statement by statement**. A file that carries one guard somewhere is not idempotent;
  a file-level grep for `IF NOT EXISTS` overcounts.
- The EF migration-builder API (`migrationBuilder.AddColumn`, `CreateIndex`, …) offers no
  "if exists" option, so the statement it generates is bare. Use `migrationBuilder.Sql` with guarded
  DDL where replay matters.
- DML is the part no simple check catches: an `INSERT` without `ON CONFLICT`, an `UPDATE` that is
  not a fixpoint, a backfill that doubles its own output.

*Enforce with:* an architecture test that reads each `Up` statement by statement, with a named,
shrinking list for existing migrations that fail it. The rule binds new migrations.

**M4. Migrations apply automatically, from one place.** They run at startup on one designated
instance (or as one deploy step), never by hand against a shared database. Every other instance
waits for pending migrations for a bounded time (for example 10 minutes) and then refuses to
start; it does not run them itself and does not serve against a schema it does not expect. A test
that builds a fresh database from zero proves every migration applies cleanly and none is pending
(`scripts/landing/with-postgres.sh` provides the throwaway Postgres).

**M5. Expand → migrate → contract.** **Every migration MUST be backward compatible with the build
before it**: add first, backfill, switch the code, drop in a later release. Three reasons this is
not optional:

- More than one build can run on one database: an API and a worker restarted minutes apart, a
  developer's backend pointed at a shared database, a deploy halfway through. A migration either
  of them applies is live under the other.
- A process that starts second waits for the first one's migration (M4), so the old code keeps
  running against the new schema in the meantime.
- **Rollback is a deploy of the previous build against the already-migrated schema.** Startup
  migration never runs a `Down`. If the previous build cannot boot on the new schema, there is no
  rollback.

The commit message of a change that touches a migration states which step it is (expand, migrate
or contract). A deliberate exception, such as shipping a drop in the same release as the code
removal, is the product owner's recorded decision, and it names the extra rollback step: run the
migration's `Down` to recreate the object, then deploy the older build.

*Enforce with:* a commit-message check for the stated step; and a CI job that, in throwaway
containers, boots the previous image on the migrated schema and then the new image again, failing
on a boot failure, a route that newly answers 5xx, or a new schema error in the log. Know what
such a job does not prove: its database is empty, work on a long timer never runs, and it never
executes a `Down`.

**M6. A destructive migration lands only after the code stopped using it.** Destructive means a
drop or rename of a column or table, a narrowing type change, a truncate, or a delete of rows.
Indexes, constraints, views and triggers are not destructive in this sense.

- Grep the **table name**, not the entity type (§2, item 4).
- The commit message **MUST** name the restore point: the backup archive the owner has confirmed
  exists before the deploy.
- Taking or restoring an archive on production is the owner's action, never an agent's. The kit's
  `store-container-guard` hook refuses an agent that tries to destroy or restart the database
  container.

*Enforce with:* a check that fails a change whose `Up` contains a destructive statement until its
message names a restore point. It can check that the point is stated, not that the archive exists.

**M7. A large backfill MUST run batched and resumable, never in one transaction.** It commits in
batches and can pick up after an interruption. A migration that holds startup past the wait limit
of M4 makes every other instance refuse to start, so a backfill of any size belongs in a background
job or a batched script, not in `Up`.

**M8. No two migrations share a 14-digit timestamp.** Take a slot no other branch holds. When two
collide, rename the one that has **not** been applied anywhere. **Never rename an applied
migration**: `__EFMigrationsHistory` records the full id, so a renamed one reads as unapplied and
runs again. Two migrations once shipped in one deploy on the same timestamp, and a check written
afterwards found eleven older pairs; all were applied, so none could be renamed.
The kit's landing train refuses a branch that would put two migrations on one timestamp
(`land-checks.py migrations`).

---

## 4. Schema conventions for new tables

- A table **MUST** declare its foreign keys and constraints. Dropping one for performance needs a
  recorded decision (an architecture decision record, not a comment on the migration). Tables that
  are schemaless by design, such as staging tables for an upload, are outside this rule; say which
  those are.
- A new table **SHOULD** carry a UTC creation timestamp in the table's own casing style
  (`created_at_utc` for snake_case tables, `"CreatedAtUtc"` for EF-mapped PascalCase tables), and
  an update timestamp when its rows change. A child row that is cascaded with its parent may rely
  on the parent's. Existing tables are not retrofitted.
- Timestamps are stored in UTC (`timestamptz`) and named so (`…_utc`). Conversion to a user's or a
  business's time zone happens at the edge, once.
- Soft delete **SHOULD** be used only where undelete or audit needs it. A new soft-delete column
  names that need in the change that adds it.
- Per-table storage settings a large table needs, such as autovacuum thresholds, are set in a
  migration (Contract 05 §9.4).

---

## 5. Backup, restore and retention

- Backups **MUST** run on a schedule with a stated retention (for example 30 days, configurable
  within 1 to 365).
- Restore **MUST** be exercised, not assumed: a test restores a synthetic archive on every CI run.
- A real archive **SHOULD** be restored into a throwaway environment, never into production, on a
  fixed cadence (for example every quarter), and each drill is recorded in a runbook with how long
  it took. The drill is the owner's action.
- The product **SHOULD** state its recovery targets as numbers (for example RPO 24 hours, RTO 4
  hours) and check each drill against them.
- A rollback runbook and a restore runbook exist before the first destructive migration lands
  (M5, M6).

---

## 6. Definition of Done

Satisfy Contract 04, plus:

1. A migration is idempotent, discoverable, on a timestamp of its own, and backward compatible with
   the previous build; its commit message states the expand / migrate / contract step.
2. A destructive migration names its restore point, and the table name was grepped.
3. A backfill is batched and resumable.
4. A move between tables carries dual-read evidence comparing values, verified per tenant, and its
   switch is deleted in the contract step.
5. A new table declares its constraints and UTC timestamps.

---

## How to adopt this contract

- Decide and record in M1/M2: hand-written or generated migrations, the migrations folder, and the
  `DbContext` name. If hand-written, stub the snapshot from the first day.
- Decide which instance applies migrations at startup and how long the others wait (M4).
- Set your backup retention, recovery targets and drill cadence (§5), and write the rollback and
  restore runbooks.
- Decide retention per data class (audit events, telemetry, soft-deleted rows, uploaded files) and
  keep an inventory of which tables and columns hold personal data. This contract does not set
  either.
- First checks worth writing: the migration-convention architecture test (M1 discovery, M3
  statement-level idempotence); the fresh-database test (M4); the restore-point message check
  (M6). The timestamp rule (M8) is already covered by the landing train.
