# CLAUDE.md — entry point for Claude Code sessions

This repository is governed by **binding engineering contracts** in
[`docs/contracts/`](docs/contracts/). They apply to any agent or person working here, including you.

**Read [`docs/contracts/README.md`](docs/contracts/README.md) first.** It is the index and says
which contract wins when two disagree.

<!-- Replace this comment with two or three sentences about the product: what it is, who uses it,
     and the one thing a newcomer most often gets wrong about it. -->

## Never replace the database container without asking

The database container on this host holds data that cannot be recreated. Do not recreate, `down`,
prune or re-provision it, and never run `docker compose down -v` or `docker volume rm` over its
volume, without the user's explicit, in-the-moment approval for that specific action. An earlier
approval does not carry to the next one.

This includes the indirect route: a deploy recreates a database whose **service definition**
changed, so editing its stanza in a compose file and then deploying restarts it without ever naming
it. Land such a change in its own window, and say so before you run the deploy.

The `store-container-guard` hook enforces this: it asks before the restartable operations and
refuses the destructive ones. A refusal is not a puzzle to route around. The
`KIT_STORE_OPS_APPROVED=1` prefix exists only for the user to authorise in their own message.

## Read before you touch anything

| Situation | Read |
|---|---|
| Any change that is not trivial | **01** charter, **03** workflow, **04** testing (the Definition of Done) |
| Adding files, crossing a module boundary, touching persistence | **06** modular monolith |
| A schema change or a migration | **07** data and migrations |
| A query, an index, a cache, a list read, a benchmark | **05** performance |
| Adding or restyling a page or a dialog | **08** UI page design |
| An HTTP endpoint, a DTO, an error body, the frontend API client | **10** API design |
| Authentication, sessions, authorization, secrets, CORS, uploads, dependencies | **11** security |
| Anything that reads or writes one tenant's data | **12** tenancy and data scope |
| Logging, metrics, a health endpoint, an alert | **09** observability |
| A gateway config, a compose file, anything in front of the API | **13** edge and gateway |

Every **MUST** is mandatory. Every **SHOULD** is the default unless you write down why not.

## How the rules reach you

Rules land when they arrive without being chosen. Three tiers; only the first costs context in
every session, so keep this file short.

| Tier | Mechanism |
|---|---|
| Always | this file |
| On the matching edit or command | a **rule card** from the `dev-guards` plugin, once per session; project cards live in `.claude/rule-cards/` |
| Never needs reading | **checks**: the gates in `scripts/landing/gates.conf`, and whatever architecture tests and lint rules the project has |

Four hooks **act** instead of informing: `git-shared-checkout-guard` refuses whole-tree destructive
git when several sessions share a checkout, `store-container-guard` gates every docker operation
that can restart or destroy the database, `ci-green-guard` refuses a merge or a push onto a red
`main`, and `gh-provenance-guard` refuses a `gh` write whose body does not say who wrote it. Each
override prefix (`KIT_…_APPROVED=1`) is the user's to authorise, never yours.

**Prefer a check to prose.** When you add a rule, decide its tier before you write it down.

## How a change lands

`bash scripts/landing/land.sh` from a worktree branch. It runs every gate on this host, once for
every branch waiting, and fast-forwards `main`. Every commit carries `Change-Class: <class>`; a
`VISIBLE` one also carries `Owner-Sign-Off:`, which the owner gives in the session and you never
write yourself. The commit message holds the proof and what was not verified.
[`scripts/landing/README.md`](scripts/landing/README.md) has the rest.

Everything you write through `gh` appears as the account `gh` is signed in as. Close each body with
one line saying who wrote it: `Written by Claude Code session <name>.`

## Facts that have misled sessions here

<!-- Keep an index of the traps specific to this product: one line each, with where the detail is.
     Add a line when the same mistake has cost real time twice. Two that apply to any product: -->

**"Shipped, tests green" does not mean the feature has ever handled real data.** Before trusting a
feature's status, check the row count of the table it writes and whether any test covers the real
entry path.

**A small benchmark cannot rank two designs whose costs scale differently.** A benchmark on a subset
answers "how long", not "which design".
