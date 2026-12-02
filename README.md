# spa-dev-kit

[![CI](https://github.com/ZPrins/spa-dev-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/ZPrins/spa-dev-kit/actions/workflows/ci.yml)

Working practices for teams building single-page apps on React, ASP.NET Core and Postgres with
Claude Code: guard hooks, a landing train, and engineering contracts.

New here? Read **[the explainer](docs/explainer.md)**: what the kit does, how a landing works, how CI
fits in, and what to set up.

| Part | Folder | Status |
|---|---|---|
| Guard hooks and rule cards (Claude Code plugin) | [`plugin/`](plugin/) | ready |
| Landing train | [`landing/`](landing/README.md) | ready |
| Landing train panel (a plugin) | [`landing-panel/`](landing-panel/README.md) | ready |
| Engineering contracts | [`contracts/`](contracts/README.md) | ready |
| Optional add-ons (three plugins) | [`personal/`](personal/README.md) | ready |
| Third-party skills | [`skills-lock.json`](skills-lock.json) | ready |

## Quick start

```
git clone https://github.com/ZPrins/spa-dev-kit.git
bash spa-dev-kit/install.sh /path/to/your/repository
```

That copies the landing train to `scripts/landing/`, the contracts to `docs/contracts/`, a starter
`CLAUDE.md`, the list of third-party skills and a settings file into your repository, skips any file
you already have that differs, and prints the remaining steps. It does not commit or push, and it
does not install the plugins: those are added from inside Claude Code, below.
`bash spa-dev-kit/install.sh --help` lists the parts you can install one at a time.

## Install the guard hooks

Requires Python 3.9+ and, for two of the guards, the `gh` CLI. Linux, macOS and Windows; on Windows
see [Windows](#windows) first.

1. In Claude Code, add this repository as a plugin marketplace (you need read access to it):
   `/plugin marketplace add ZPrins/spa-dev-kit`
2. Install the plugin: `/plugin install dev-guards@spa-dev-kit`
3. Optional: copy [`plugin/dev-kit.example.json`](plugin/dev-kit.example.json) to
   `.claude/dev-kit.json` in your project and change only what differs. Every key has a default.

## What each guard does

| Guard | Stops | Asks first |
|---|---|---|
| `git-shared-checkout-guard` | Whole-tree `git stash`, `checkout .`, `reset --hard`, `clean`, `add -A` in a checkout several sessions share | |
| `store-container-guard` | `compose down -v`, `docker rm` of a database container, `volume rm`/`prune` over its data | `compose down`, `--force-recreate`, stopping a database, a deploy or restore script |
| `ci-green-guard` | A PR merge whose CI run is not green; a push to the main branch while its CI is red; a push typed by hand to a later branch of the promotion chain | Any push to the main branch typed by hand; any promotion |
| `gh-provenance-guard` | A `gh` comment, issue, PR or review whose body does not say who wrote it; an agent applying the go-ahead label | |

A refusal names the reason and what to do instead. Each guard has a one-shot override prefix
(`KIT_STORE_OPS_APPROVED=1`, `KIT_CI_RED_APPROVED=1`, `KIT_PROVENANCE_APPROVED=1`) that only the
user may authorise, in their own message. The header of each file in
[`plugin/hooks/`](plugin/hooks/) explains why the guard exists and what it deliberately does not cover.

## Rule cards

A rule in a document is read by about one agent session in ten. A rule card is a short version of a
contract that the plugin hands to the agent at the moment it edits a matching file or runs a
matching command, once per session.

| Card | Fires on | Contract |
|---|---|---|
| `ui-page` | A page under `pages/` | 08 |
| `api-endpoint` | A controller, endpoint, DTO or the frontend API client | 10 |
| `migration` | A migration file | 07 |
| `database-query` | A repository, query, read model or `.sql` file | 05 |
| `writing-tests` | A test file | 04 |
| `verification` | `dotnet test`, `vitest`, `playwright test`, `npm test`, `gates.sh` | 04 |
| `security` | Authentication, session, token, upload code; `Program.cs`; `appsettings*.json` | 11 |
| `tenancy-scope` | Tenant, company, organisation or workspace code | 12 |
| `background-work` | A job, worker or hosted service | 05, 06 |
| `gateway` | An nginx config, a compose file, a Dockerfile | 13 |
| `observability` | Metrics, telemetry, health and logging code | 09 |
| `landing` | `land.sh`, `git commit`, `git push`, `gh pr merge` | 03 |

The cards point at `docs/contracts/`, so copy [`contracts/`](contracts/) there. To change a card for
your project, put a file with the same `name` in `.claude/rule-cards/`; an empty body switches the
card off, and a new name adds a card. `python3 plugin/hooks/rule-cards.py --list` shows what is in
force. The header of [`plugin/hooks/rule-cards.py`](plugin/hooks/rule-cards.py) has the format.

## Engineering contracts

Thirteen contracts for a React + ASP.NET Core + Postgres single-page app, numbered 01 to 13:
charter, conventions, workflow, testing, performance, architecture, data and migrations, UI page
design, observability, API design, security, tenancy, edge and gateway.
[`contracts/README.md`](contracts/README.md) has the index, which contract wins, and how to adopt them.

## Settings

`.claude/dev-kit.json` at the root of your project. All keys are optional.

| Key | Default | Meaning |
|---|---|---|
| `main_branch` | `main` | The branch changes land on, which the guards protect. `dev` for a team that lands on `dev` |
| `repo` | from `git remote` | `owner/name` on GitHub |
| `ci_workflow` | `.github/workflows/ci.yml` | The workflow whose conclusion counts as CI |
| `pr_body_workflow` | none | A second workflow that must be green before a PR merge |
| `promotion_chain` | none | The branches a change is promoted through, in order, under your own names: `["dev", "test", "prod"]`. See [promoting](landing/README.md#promoting-from-the-landing-branch-to-the-branches-you-release-from) |
| `promotion_gates` | `ci`, then `sign-off` | The condition for moving each later branch of the chain |
| `land_command` | `bash scripts/landing/land.sh` | What an agent is told to use instead of a hand-typed push |
| `store_services` | common database names | Name fragments that mark a container or volume as a data store |
| `deploy_scripts`, `restore_scripts` | `deploy.sh`, `restore.sh` | Scripts that restart the running stack |
| `owner_login` | none | GitHub login that counts as "the owner" in a provenance line |
| `gated_label` | `ready-for-agent` | A label only the owner may apply; empty gates none |

## Set up the landing train

`install.sh` copies [`landing/`](landing/) to `scripts/landing/` in your repository; then edit `gates.conf`.
[`landing/README.md`](landing/README.md) has the policy, the steps and the settings
(`land_main_ci`, `land_train_cap`, `generated_files`, read from the same `.claude/dev-kit.json`).

To watch the train from inside Claude Code, add the panel:
`/plugin install land-train-panel@spa-dev-kit` ([what it shows](landing-panel/README.md)).

## Third-party skills

[`skills-lock.json`](skills-lock.json) pins eleven skills from `mattpocock/skills` and
`vercel-labs/skills` (code review, test-driven development, bug diagnosis, grilling a plan, writing a
spec and tickets). The kit does not copy them; restore them into a repository that has the lock file
with `npx skills install`.

## Windows

| Part | Native Windows |
|---|---|
| `dev-guards` (guards and rule cards), `quiet-output`, `adhd-mode`, `keep-warm` | Yes |
| Contracts, `install.sh` (run it in Git Bash) | Yes |
| Landing train | Being brought up. Its lock and helpers pass on Windows; the full train test does not yet (see the CI badge above) |
| Landing train panel | No. It reads Linux's `/proc` |

Windows needs two things on the machine where Claude Code runs:

1. **Git for Windows.** Claude Code runs hooks in Git Bash, and the plugins start through it.
2. **Python 3.9 or newer on `PATH`**, under any of the names `python3`, `python` or `py`.

What the plugins do differently there:

- The guards also read commands the agent runs through the `PowerShell` tool, not only `Bash`. They
  read the plain forms (`git stash`, `docker compose down -v`, `git push origin main`, `gh pr merge`).
  PowerShell's own ways to run a command (`Invoke-Expression`, `Start-Process`, a script block) are
  not read.
- If no Python can be found, the four guards **block the command and say why** instead of going
  quiet. The rule cards and the add-ons stay out of the way.
- Rule cards match Windows paths (`C:\repo\src\pages\Orders.tsx`) as they match Linux ones.

The Windows behaviour was built from Claude Code's documentation and tested on Linux with the Windows
conditions simulated (no `python3`, a `python3` that only prints "Python was not found", PowerShell
payloads, backslash paths). It has not yet been run on a Windows machine. To check one, in Git Bash
from a clone of this repository:

```
python -m unittest discover -s plugin/hooks/tests
bash plugin/hooks/run-python.sh open plugin/hooks/rule-cards.py --list
```

The first should end in `OK`; the second should list 12 cards.

## Run the tests

```
python3 -m unittest discover -s plugin/hooks/tests
for f in ci-green-guard gh-provenance-guard provenance shell_parse; do python3 plugin/hooks/$f.py --selftest | tail -1; done
bash landing/check-land-train.sh
bash landing/check-promote.sh
for f in land-checks land-record land-summary check-landing-reverts; do python3 landing/$f.py --selftest | tail -1; done
python3 landing-panel/bin/test_snapshot.py
claude plugin test ./landing-panel
```

## Licence

MIT; see [`LICENSE`](LICENSE). The `i-have-adhd` skill in [`personal/adhd-mode/`](personal/adhd-mode/)
is by Ayoub Ghriss and carries its own MIT licence.
