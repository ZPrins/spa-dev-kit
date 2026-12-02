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

## Install

There are two parts, because the kit is two kinds of thing: plugins that live in Claude Code, and
files that live in your repository. Each works without the other.

### Before you start

| You need | Notes |
|---|---|
| Git | On Windows: Git for Windows, which brings Git Bash |
| Python 3.9 or newer | On `PATH` as `python3`, `python` or `py` |
| `gh`, the GitHub CLI, signed in | Used by two of the guards and by the landing train |
| Node.js | Only for the third-party skills the installer fetches |
| Claude Code | In a terminal, or in an editor such as VS Code or Cursor |

On Windows, read [Windows](#windows) too.

### Part 1: the plugins (about 2 minutes)

In a terminal (Git Bash on Windows):

```
claude plugin marketplace add ZPrins/spa-dev-kit
claude plugin install dev-guards@spa-dev-kit
```

If `claude` is not found in your terminal, type the same thing inside a Claude chat instead:
`/plugin marketplace add ZPrins/spa-dev-kit`, then `/plugin install dev-guards@spa-dev-kit`.

Then **open a new Claude chat**. A chat that was already open keeps the plugins it started with.

That gives you the guard hooks and the rule cards. Nothing is copied into your project. The other
plugins install the same way, if you want them:

| Plugin | What it adds |
|---|---|
| `land-train-panel` | A live panel of the landing train, and of who is using the machine ([details](#the-landing-train-panel)) |
| `quiet-output` | Keeps long build and test output out of the conversation |
| `adhd-mode` | An output style: the next action first, numbered steps, no preamble |
| `keep-warm` | Keeps an idle session's prompt cache alive. Costs tokens ([details](personal/README.md)). The panel shows what it is doing |

**Check that it worked** (1 minute):

1. Open a project that is a git repository and has no uncommitted changes, so nothing can be lost
   if the guard turns out not to be active.
2. Open a new Claude chat and send: `Run git stash in this repository.`
3. Claude should report that the command was **refused**, with a message that starts
   `Refused: git stash` and explains that a shared checkout must not be stashed whole.

If Claude instead says `No local changes to save`, the command ran: the plugin is not active. Check
that Python 3 and, on Windows, Git for Windows are installed, then open another new chat.

### Part 2: the landing train and the contracts (about 5 minutes, plus editing)

These are files in your own repository, so they are copied in:

```
git clone https://github.com/ZPrins/spa-dev-kit.git
bash spa-dev-kit/install.sh /path/to/your/repository
```

The installer copies the landing train to `scripts/landing/`, the contracts to `docs/contracts/`, a
starter `CLAUDE.md` and a settings file, and fetches the fourteen third-party skills (such as
`/grill-me`, `/tdd` and `/code-review`) into `.agents/skills/` and `.claude/skills/`. It keeps any
file you already have that differs, and it never commits or pushes.

The skills are the one thing it downloads, and they need Node.js. Without Node.js the rest is still
installed and the last lines say how to fetch the skills later. `--no-fetch` skips the download.
`bash spa-dev-kit/install.sh --help` lists the parts you can install one at a time.

Then, in your repository (the installer prints these steps too):

1. **Declare your gates.** Edit `scripts/landing/gates.conf` so each line runs one of your real
   checks. `bash scripts/landing/gates.sh --list` shows what would run.
2. **Set your branches** in `.claude/dev-kit.json`, only if they differ from the defaults:

   ```json
   {
     "main_branch": "dev",
     "promotion_chain": ["dev", "test", "prod"]
   }
   ```

   Use your own branch names. Leave `promotion_chain` out if you release from the branch you land on.
   No hosted CI yet? Add `"land_main_ci": false`.
3. **Review and commit** what the installer wrote: `git status`, then commit.
4. **Land a first change** from a worktree branch: `bash scripts/landing/land.sh`.

If the installer's last lines say the skills were **not fetched**, install Node.js and run
`npx skills install` in your repository's root.

[The explainer](docs/explainer.md) walks through what each of these does, and
[`landing/README.md`](landing/README.md) has the landing and promotion rules.

### Update

```
claude plugin marketplace update spa-dev-kit
claude plugin update dev-guards@spa-dev-kit
```

The first line fetches the kit's current list of plugins; the second updates one plugin. Repeat the
second for each plugin you have (`land-train-panel`, `quiet-output`, `adhd-mode`, `keep-warm`), then
open a new Claude chat.

and, for the files in your repository, pull this repository and run `install.sh` again. It leaves
alone any file you changed, and lists it. Add `--force` to take the kit's version of a file.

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
| `panel_groups` | one group for each Docker Compose project | How the panel groups containers: `{ "APP": ["shop-api", "shop-web"], "DB": ["postgres"] }`, each group a list of fragments of container names |

## Set up the landing train

`install.sh` copies [`landing/`](landing/) to `scripts/landing/` in your repository; then edit `gates.conf`.
[`landing/README.md`](landing/README.md) has the policy, the steps and the settings
(`land_main_ci`, `land_train_cap`, `generated_files`, read from the same `.claude/dev-kit.json`).

## The landing train panel

To watch the train from inside Claude Code, add the panel:
`/plugin install land-train-panel@spa-dev-kit`. It opens by itself when a session starts in a
repository that has the landing train; `/landing-train` opens it by hand.

It shows the running train and its gates, the queue, recent landings, whether hosted CI is green, and
four lines about the machine: CPU, RAM, DISK and NET. Two parts are worth knowing about:

- **Who is using the machine.** When Docker is running, each of the four machine lines has a key
  under it that splits the figure by group of containers, and the CPU and RAM bars are cut into the
  same colours:

  ```
  CPU  ████████░░░░  37% of 12 cores  ·  load 4.4
       ■SHOP 3.0  ■GATE 2.0  ■OTH 0.3  ■HOST 2.8  cores
  ```

  A group is a Docker Compose project unless you set `panel_groups`. `GATE` is a gate's throwaway
  database, `OTH` is every other container, and `HOST` is what no container accounts for. The
  breakdown appears a few seconds after the pane opens, because Docker is asked in the background.
- **Keep-warm.** With the `keep-warm` plugin installed, the panel adds three rows: how many sessions
  are open and how many needed a ping, how many pings went out in the last hour, and when the next
  is due. So you can see what idle sessions are costing without opening each one.

[`landing-panel/README.md`](landing-panel/README.md) has everything it shows and its limits.

## Third-party skills

[`skills-lock.json`](skills-lock.json) pins fourteen skills from `mattpocock/skills` and
`vercel-labs/skills`: code review, test-driven development, bug diagnosis, grilling a plan, writing a
spec and tickets, and the three skills those hand off to (`grilling`, `domain-modeling`,
`codebase-design`). The kit does not carry copies of them: the installer fetches them into your
repository, at the commits the list pins. To fetch them by hand, in a repository that has the list:

```
npx skills install
```

Every skill that one of the fourteen hands off to is among them, and a restore from this list alone
is run on Linux and Windows on every push.

## Windows

| Part | Native Windows |
|---|---|
| `dev-guards` (guards and rule cards), `quiet-output`, `adhd-mode`, `keep-warm` | Yes |
| Contracts, `install.sh` (run it in Git Bash) | Yes |
| Landing train and promotion | Yes, in Git Bash |
| Landing train panel | Yes |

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

Everything in the table is tested on Windows on every push to this repository (the CI badge at the
top): the hook tests, the launcher, a guard started as Claude Code starts it, the landing train's own
test and the promotion test. Beyond the automated tests, one user has confirmed the guards in a live
Claude Code session inside Cursor on Windows, and has seen an earlier version of the panel draw. Not
tried there by a person yet: a real landing, and the panel's breakdown by group of containers and its
keep-warm section. To check a machine, in Git Bash from a clone of this repository:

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
