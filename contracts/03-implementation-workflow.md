# Contract 03 — Implementation Workflow and Quality Gates

This contract governs how a change is made, what is verified before it is called complete, how it
reaches `main`, and what happens after it does: what "green" means, who a `gh` write is from, how a
deploy is attributed and rolled back. Read it before any non-trivial change. The canonical
Definition of Done is in Contract 04.

## 1. The implementation workflow

Follow these steps in order for every non-trivial change.

### 1.1 Understand before editing

- You **MUST** read the files you are about to modify and understand the current behaviour.
- You **MUST** check how the code under change is used: callers, dependents, imports.
- If the change touches a shared contract (an API, a DTO, a React context), you **MUST** trace both
  sides, backend and frontend.

### 1.2 Implement the smallest safe change

- Change only what is necessary to fulfil the request.
- You **MUST NOT** refactor surrounding code, add features or "improve" things beyond the scope.
- You **MUST NOT** add comments, docstrings or type annotations to code you did not change.

The one allowance is §9: a defect of a few lines in the area you are already changing.

### 1.3 Run the quality gates

- Run the gates in §2 that match the layers you touched.
- Fix every failure before going on. You **MUST NOT** skip a failure.

### 1.4 Summarise the change

- State what changed, why, and how it was verified.
- Include the exact commands you ran and their outcomes.
- Flag risks, follow-up work and known limitations, including what you did **not** verify.

## 2. Quality gate commands

The commands below are the generic shape for this stack. A project's real commands, with its paths
and filters, live in `scripts/landing/gates.conf`, one line per gate; that file is the single source
and this section **MUST NOT** drift into a second copy of it. Run them all with:

```bash
bash scripts/landing/gates.sh            # every gate
bash scripts/landing/gates.sh --quick    # the fast ones, before you try to land
bash scripts/landing/gates.sh --list     # what the gates are
```

### 2.1 Backend changes

```bash
dotnet build
dotnet test --filter "Category!=Database"
```

**Build before you test, and read `Build succeeded` before believing a result.**
`dotnet test --no-build` after a failed build tests the previous binary without saying so. One
suite reported several thousand tests passed while the test project did not compile; the reverse
also happens, where a fix looks ineffective because the old binary ran. Treat any result from a run
whose build failed as void.

The fast run excludes the database tests, so a bare green `dotnet test` says nothing about them. For
any change to a read path, a write path, a query or a migration you **MUST** also run the database
tests:

```bash
bash scripts/landing/with-postgres.sh dotnet test --filter "Category=Database"
```

**A filter that matches nothing exits 0.** If the project keeps a default filter in a
`.runsettings` file, a command-line `--filter` is **ANDed** with it and does not replace it, so
`--filter "Category=Database"` against a runsettings that excludes that category matches zero tests
and reports success. Pass the settings file that admits the category, and read the executed count
(Contract 04 §6 and §7).

#### What the database tests run against

**Not the database a developer's connection string names.** Database tests run against a throwaway
database built from a known baseline:

1. **The baseline is what a real installation has.** Build it by the application's own first-boot
   path: every migration, then whatever schema completion and default data the application applies
   at startup. Running the migrations alone can build a schema that no installation has; in one
   product that difference was a missing column, two missing tables and the shipped default rows,
   and it accounted for a dozen failing tests.
2. **The baseline is proved before anything uses it:** no pending migrations, no tenant-owned rows,
   a plausible table count. A failed proof **MUST** fail every dependent test with the reason. It
   **MUST NOT** degrade to a skip.
3. **Tests do not share state.** Either each test class gets its own copy
   (`CREATE DATABASE … TEMPLATE` takes tens of milliseconds, against seconds to migrate from
   scratch), or each run gets its own server. The template itself is never the database under test:
   one open session on it makes it uncloneable.
4. **A shared connection string, where one exists, is an administrative endpoint only.** A test
   reads it, repoints it at a database of its own, and works there. A test that connects to the
   database the string already names is testing against whatever a developer happened to leave in
   it.
5. **Extra state is added per test class**, by a named builder that writes only that class's
   database. It is not a second shared, pre-populated database.

`scripts/landing/with-postgres.sh` is the kit's simple version: it starts a Postgres container that
exists only for one command, on a free port, hands the command `TEST_POSTGRES_CONNECTION`, and
removes the container afterwards. A team that outgrows one database per run moves to a clone per
test class under the same five rules.

*Enforce with:* an architecture test that lists every database test class and fails for one that
opens the shared connection string as it stands.

#### When the API surface changed

If a controller, a DTO or a declared response type changed, the project's committed OpenAPI document
(Contract 10) is stale and **MUST** be regenerated and committed with the change. Its diff is the
review of the API change. A regeneration switch **MUST NOT** let a test pass by writing the file:
the test that compares the document still fails on the run that rewrites it, so a green run always
means "already up to date". A **breaking** change (a removed path, status, media type or response
property, or a changed response type) **SHOULD** be refused unless a commit message says it is
deliberate, for example with an `API-Breaking: <reason>` line.

*Enforce with:* a test in the fast suite that fails on a stale document; a CI step that diffs the
document against the merge-base with `main`.

If business logic or API behaviour changed, describe what manual or automated validation confirms
it is correct.

### 2.2 Frontend changes

Run from `frontend/`:

```bash
# Always, for any frontend change:
npm run lint
npm run typecheck    # tsc --noEmit over the source and the tests
npm test
npm run build
```

`npm run typecheck` reports on TypeScript files only. In a codebase that still has `.js` / `.jsx`
files, a clean type check says nothing about them.

For a high-risk UI change (routing, sign-in, permission-gated features), also run the end-to-end
smoke tests (Playwright). For a broad change, run the full end-to-end suite.

### 2.3 Cross-layer changes

Run **both** the backend and the frontend gates, and verify that the API contract is the same on
both sides.

### 2.4 Changes to the contracts themselves

A contract that names a path, a command or a type that no longer exists teaches a wrong fact with
authority. When you edit a contract, check that everything it names still exists. A contract that
describes a subsystem nobody built **SHOULD** be moved out of the contract set into a roadmap
document.

*Enforce with:* a script that extracts every path a contract names and fails on one that is missing.

## 3. Quality gate rules

- You **MUST NOT** declare a change complete while any required gate is failing.
- If a failure appears unrelated to your change, document the evidence and explain why it is
  unrelated.
- If a gate is skipped on purpose, state the reason and what limits the risk.
- You **MUST NOT** suppress, ignore or work around a flaky test. Fix it, or document the flakiness
  with a follow-up plan.
- A flaky test you cannot fix at once **MUST** be quarantined within one working day, with a tracked
  issue, a named owner and an expiry. Quarantine is not suppression: the test still executes and
  still reports, and the entry is deleted when it expires. A list meant for tests that fail on
  every run is the wrong home for an intermittent one, because such a list goes red when an entry
  passes.
- A branch **SHOULD** be short-lived and its change small: aim under about 400 changed lines, and
  split larger work.

## 4. What "green on `main`" means

**Green means the conclusion of the hosted CI workflow run is `success`.** It never means a per-job
view that looks mostly green. One `main` branch went 37 runs without a single success while the
per-job views and the comments on pull requests read as green: a red early step had skipped the
work behind it, and skipped jobs do not look red.

- The run that counts is a **push** run on `main`. A run started by hand skips the checks only a
  push can make, so it neither clears nor raises a red `main`.
- A red `main` **MUST** be reported where the team will see it without looking: for example, one
  rolling issue that a workflow opens on a red conclusion and closes on the next green one.
- Nothing lands on a red `main` except its repair (§8). The `ci-green-guard` hook refuses an agent's
  merge or push onto a red `main`, and asks before any push to `main` typed by hand. Its
  `KIT_CI_RED_APPROVED=1` prefix is the user's to authorise, never the agent's to add.

Suite-level false greens (a run that executed nothing) are in Contract 04 §6.

## 5. Who a `gh` write is from

When `gh` on a shared machine is authenticated as the repository owner, every issue comment, pull
request body, review and label an agent writes comes back as the owner's. A control built on "the
owner decided" cannot tell the two apart, and it fails silently, because neither a human sign-off
nor an agent's carries any mark.

- Every body written through `gh` **MUST** end with a **provenance line** naming who typed it:
  `Written by Claude Code session <name>.`, or `Typed by the owner.` for the owner's own. The
  `gh-provenance-guard` hook refuses the write otherwise.
- A body that records a decision **MUST** also say whose decision it is: *the decision is the
  owner's; the transcription is mine.* A sign-off for a `VISIBLE` change (§7) carries that
  statement.
- The owner's own writes are **not** exempt. The rule works only if absence can fail; an exemption
  makes a bare sign-off ambiguous again, which is the defect.
- An agent **MUST NOT** apply the label that means "the owner says this work may start" (the
  hook's `gated_label`, by default `ready-for-agent`). A label has nowhere to carry a provenance
  line, so the hook refuses it. Removing the label is allowed: withdrawing a go-ahead authorises
  nothing.
- The `KIT_PROVENANCE_APPROVED=1` prefix is the user's to authorise.

This does not prove that a human dictated anything; a provenance line can be false. It makes silence
impossible, so a false line is a lie on the record, not an ambiguity nobody can name.

The same limit applies to any marker a writer can issue to themselves. If a pull request says "do
not merge until …" and a check later accepts a line such as `Merge-blocker resolved: <link>`, that
line is an **audit trail**: it makes merging past a stated blocker deliberate and recorded. It is
not an authorisation control unless the check also verifies who wrote the linked comment. One pull
request was merged against its own stated blocker before such a check existed.

## 6. Incident-aware rule

When a defect escapes to production and these contracts did not prevent it:

1. Add or tighten the contract clause that would have caught it.
2. Add the test or gate that would catch it next time, **in the same changeset as the fix**.
3. Link the change to the incident.

## 7. Change classes

Every commit **MUST** declare exactly one change class in its message:
`Change-Class: TEXT|GATE|BUILD|REFACTOR|VISIBLE`. The class decides what is captured **before the
first edit** and what the commit message must prove. The table of classes, with the capture and the
proof for each, is in [`../landing/README.md`](../landing/README.md#change-classes); `land.sh`
refuses a commit without the line.

The classes serve the rule that outranks every other in this contract:

> **The implementation may change; existing observable behaviour may not, unless the owner
> explicitly approved it.**

- **"Tests are green" is not the proof.** Suites have been green over wrong output (Contract 04
  §6). The proof is a before-and-after comparison of the behaviour itself: the same measurement, run
  on the unchanged code and on the changed code.
- **Run the comparison twice on the unchanged code first.** If two runs of the same build differ,
  the measurement is not stable enough to prove anything, and that is found before the change, not
  argued about after it.
- **If the baseline cannot be measured, the change does not start.** Say so and stop. Building the
  measurement is its own change.
- **A `GATE` change shows its new check red once**, on a planted fault, then green. A check that has
  never failed has not been shown to work.
- **A `REFACTOR` carries no behaviour change.** A fix found on the way is a separate commit with
  its own class.
- **A `VISIBLE` change MUST carry the owner's sign-off, given before it lands:**
  `Owner-Sign-Off: <what was approved, where, when>`. It also states the old and the new behaviour,
  every consumer of the behaviour, negative-path tests, and how it is rolled back, including what
  the rollback does **not** undo (§10).
- **An agent MUST NOT write its own `Owner-Sign-Off:` line,** and **MUST NOT** write a placeholder
  one to get past the check. The owner gives the sign-off in the session, and the line records what
  they said.

## 8. Landing a change

A change reaches `main` from a branch in its own worktree through **`bash scripts/landing/land.sh`**,
not through a hand-typed push. Every gate runs on the development host before the push; hosted CI
runs after it, as detection. The mechanics (the queue, the train, what a red train does, the
settings) are in [`../landing/README.md`](../landing/README.md). The binding rules:

1. **Gates before `main`, always.** A push to `main` typed by hand skips them; the `ci-green-guard`
   hook asks before one.
2. **Never onto a red `main`. Revert first, fix after.** While the latest completed push run on
   `main` is red, only a `git revert` lands. The fix follows as an ordinary change on a green
   `main`.
3. **What lands is what was checked.** A branch amended while it waited or while the gates ran is
   refused, because that is not the commit that was checked.
4. **A landing that undoes a commit already on `main` MUST name it:** `Reverts: <sha>` on its own
   line, one per commit, or `git revert`. The usual cause of an unnamed one is not intent. A branch
   squashed with `git reset --soft origin/main` takes the new `main` as its parent and keeps its
   old files, so a rebase sees nothing to do and the gates see code that was green; six files of
   another change were once reverted that way. Squash against `git merge-base origin/main HEAD`,
   then rebase.
5. **Whoever landed last reverts first** when hosted CI goes red after a push. A red run on a
   train's push names the whole push, so read which commit caused it before reverting.
6. **The commit message is the record** a pull request description used to be: the change class,
   what was measured before and after, what was not verified, and `Closes #N`. A branch may carry
   several commits; each keeps its own class and proof, so one change can be reverted alone.

A pull request remains available when a change should be reviewed on GitHub before it lands. Then
the change class and the sign-off go in its description, and the merge waits for a green run (§4).

## 9. Fix small things where you find them

A defect of a few lines in the area you are already changing is fixed in the same change, and the
commit message says so. File an issue only for work that is out of scope **and** would be started
soon (for example, within two weeks). Everything else goes on one line in a parking-lot document,
not in the tracker.

## 10. Deployment and rollback

How a project deploys is its own; these rules hold for any mechanism.

- **Every deploy MUST be attributable to one commit.** Tag each image with the commit sha, have the
  running backend report the sha it was built from, and bake the same sha into the frontend
  bundle. The deploy **SHOULD** refuse to report success unless every part agrees.
- **A deploy MUST descend from what is live.** Immediately before deploying a ref, read the live
  sha and require `git merge-base --is-ancestor <live sha> <ref>`. When several people deploy one
  environment, the live sha moves while you work: a session once deployed the exact commit it had
  tested, minutes after another session had deployed a newer one, and silently rolled that work
  back for half an hour. If the check fails, deploy the tip of `main` or ask the owner. A deliberate
  rollback is the one exception, and it is announced as one.
- **Rollback is a deploy of the previous sha, and its limits MUST be written down.** Typical
  limits: configuration that comes from the operator's checkout and not from the sha (a compose
  file, a gateway config) is not rolled back; applied migrations are not rolled back.
- **A migration MUST stay backward compatible with the release before it** (Contract 07), because
  rollback puts the older build in front of the newer schema. *Enforce with:* a CI step that boots
  the previous build against a database migrated by the new one, on every change that touches a
  migration.
- **Deploying a change to a database container's definition restarts the database** without ever
  naming it. Land such a change in its own window and say so before the deploy runs. The
  `store-container-guard` hook asks before a deploy and refuses the commands that destroy a data
  volume; `KIT_STORE_OPS_APPROVED=1` is the user's to authorise.
- **Incomplete work SHOULD NOT merge behind a product feature flag** unless the project has decided
  to run flags and owns their removal.
- The rollback procedure **SHOULD** live in a runbook that is tested by using it.

## How to adopt this contract

- Fill in `scripts/landing/gates.conf` with the project's real build, test, lint and type-check
  commands, and keep §2 pointing at it. Decide the category name that marks a database test.
- Decide who "the owner" is (the person whose sign-off a `VISIBLE` change needs), set `owner_login`
  and `gated_label` in `.claude/dev-kit.json`, and install the `dev-guards` hooks.
- Decide how a red `main` is announced (a rolling issue is enough) and set `ci_workflow` to the
  workflow whose conclusion counts.
- Write down the deploy mechanism in a runbook: how a deploy is attributed, how the live sha is
  read, what a rollback does not undo, and whether the project uses feature flags.
- Turn these into checks first: the stale-OpenAPI test (§2.1), the previous-build-on-new-schema
  boot (§10), and the database-test routing test (§2.1).
- Choose the thresholds marked "for example" (the 400-line change, the two-week issue horizon) for
  the team's own pace.
