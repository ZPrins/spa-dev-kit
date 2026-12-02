# spa-dev-kit explained

This page explains what the kit is, how a change lands with it, how it is promoted to the branches
you release from, how CI fits in, what the live panel shows, how it behaves on Windows, and what you
have to set up. It assumes
you know git and have used Claude Code, and nothing else about the kit.

| Section | Answers |
|---|---|
| [What this repo does](#what-this-repo-does) | What problems it solves, and what is in it |
| [How a landing works](#how-a-landing-works) | How a branch reaches the branch your team integrates on |
| [How promotion works](#how-promotion-works) | How that branch reaches test and production |
| [How CI works](#how-ci-works) | What decides, what only detects, and how the kit tests itself |
| [The landing train panel](#the-landing-train-panel) | What the live pane shows, including who is using the machine and keep-warm |
| [Windows](#windows) | What works there, what it needs, what is different |
| [What you need to set up](#what-you-need-to-set-up) | The steps, and how to check them |

## What this repo does

The kit is a set of working practices for a team that builds a single-page app (React, ASP.NET
Core, Postgres) with Claude Code agents doing much of the work. It solves three problems that
appear once several agents work in one repository:

| Problem | What the kit provides |
|---|---|
| An agent runs a command that destroys work or data: `git stash` in a shared checkout, `docker compose down -v`, a push onto a broken `main` | **Guard hooks** that stop the command before it runs and tell the agent why |
| The team's rules are written down, but agents rarely open the documents | **Rule cards**: a short version of the right rule, handed to the agent at the moment it edits a matching file |
| Many branches wait to merge, and each one runs the whole test suite alone | **The landing train**: every waiting branch is tested together, once, and lands together |
| Something reaches production that was never on the test branch | **Promotion**: the later branches only move forward to what the branch before already has |

It also carries thirteen **engineering contracts** (the written rules the cards point to), an
installer, and a few optional add-ons.

### The parts

| Part | Folder | What it is |
|---|---|---|
| Guard hooks and rule cards | [`plugin/`](../plugin/) | A Claude Code plugin, `dev-guards` |
| Landing train and promotion | [`landing/`](../landing/README.md) | Scripts you copy into your repository |
| Landing train panel | [`landing-panel/`](../landing-panel/README.md) | A Claude Code plugin that shows the train live |
| Engineering contracts | [`contracts/`](../contracts/README.md) | Thirteen documents, numbered 01 to 13 |
| Optional add-ons | [`personal/`](../personal/README.md) | Three small plugins a person may want |
| Installer | [`install.sh`](../install.sh) | Copies the train, the contracts and a starter `CLAUDE.md` into your repository |

Each part works without the others. You can install only the guard hooks, for example.

## How a landing works

"Landing" means getting a branch onto the branch your team integrates on. This page calls that
branch `main`. It is a setting: a team that lands on `dev` sets `"main_branch": "dev"` and reads
`dev` wherever this page says `main`.

With the kit, a change reaches `main` by passing the project's tests on the development machine, in
a queue shared by everyone landing there. It replaces "open a pull request and wait for the hosted
checks".

### From your side

1. Work on a branch in its own worktree:
   `git worktree add ../my-change -b my-change origin/main`
2. Commit. Each commit message carries one line saying what kind of change it is, for example
   `Change-Class: REFACTOR`. The five classes are explained in
   [the landing README](../landing/README.md#change-classes).
3. From the worktree, run `bash scripts/landing/land.sh`.

The command ends with exit code 0 when your branch is on `main`, and it moves your worktree onto
`main` for you. If it refuses, its last lines say why.

### What the script does

```mermaid
flowchart TD
    A[land.sh starts in your worktree] --> B{Checks on your branch alone}
    B -- fail --> R1[Refused before the queue]
    B -- pass --> C[Join the queue, wait for the landing lock]
    C --> D{Is main's hosted CI green?}
    D -- red, and this is not a revert --> R2[Refused: revert first]
    D -- green --> E[Stack every waiting branch on main in a temporary worktree]
    E --> F[Run the gates once for the whole stack]
    F -- green --> G[Push the stack to main]
    G --> H[Each waiting land.sh reads its result and exits 0]
    F -- red --> I[Find the branch that is red alone]
    I --> E
```

1. **Checks before the queue**, on your branch alone, so that a change that would be refused anyway
   never makes others wait:
   - every commit has a `Change-Class:` line;
   - no database migration you add shares a timestamp with one already on `main` or in the queue;
   - stacked on `main`, your branch conflicts with nothing and undoes nothing that landed since you
     branched;
   - the quick gates pass (the fast checks, such as formatting and lint).
2. **The queue.** Your landing writes a small file into a queue folder and waits for the landing
   lock. There is one lock per repository on the machine, so only one train runs at a time.
3. **Never onto a red `main`.** If the latest hosted CI run on `main` failed, only a `git revert`
   may land. Revert first, fix after.
4. **The train.** Whoever holds the lock stacks every waiting branch, oldest first and up to six, on
   top of `main` in a temporary worktree, and runs the gates once for all of them.
5. **The push.** If the gates are green, the stack is pushed to `main`. Every landing that was
   carried then reads its own result and exits.

### When a train is red

One bad branch must not cost everyone else their landing. The train reads the failure, picks the
branch most likely to have caused it (for example, the one that changed the failing test's file)
and runs that branch alone. Without a clear suspect, it keeps the first half and runs again.

Only a branch that is **red alone** is refused. The others go on and land. A test that fails once
and passes on the next run can cost a run, but never a branch.

A refused landing ends with a block like this, so the agent or person who owns the branch can act
without reading a log:

```
[land] REFUSED red: my-change 4b907539 (attempt 2 of lead 1188323)
[land]   culprit: yes (red alone)
[land]   failed gates: backend
[land]   failing tests (first error line each):
[land]     App.Tests.PricingTests.Total_is_price_times_quantity — Assert.Equal() Failure: Values differ
[land]   log: /tmp/land-queue-123/train-1188323-2.log
[land]   next: fix the failing tests above on the branch (the log has the full output), commit, and land again
```

### What a gate is

A gate is one line of `scripts/landing/gates.conf`: a name, whether it is quick, and the command to
run.

```
format   | quick | backend/,tests/ | dotnet format --verify-no-changes
backend  | full  | backend/,tests/ | dotnet test --configuration Release
frontend | full  | frontend/       | npm --prefix frontend ci && npm --prefix frontend test -- --run
```

`bash scripts/landing/gates.sh` runs them all. The train runs the same script, so "it passed on my
machine" and "the train passed it" mean the same commands.

## How promotion works

Landing puts a change on one branch. Many teams release from others: a test branch, then a
production branch. Promotion is how a change gets from one to the next.

You name the chain once, in `.claude/dev-kit.json`, **with your own branch names**. Nothing in the
kit assumes `dev`, `test` or `prod`:

```json
{
  "main_branch": "dev",
  "promotion_chain": ["dev", "test", "prod"]
}
```

The first branch is where changes land. Every later branch moves only through `promote.sh`:

```mermaid
flowchart LR
    W[worktree branches] -- "land.sh: the gates" --> D[dev]
    D -- "promote.sh test: CI green on that commit" --> T[test]
    T -- "promote.sh prod: a person's sign-off" --> P[prod]
```

### The commands

| Command | What it does |
|---|---|
| `bash scripts/landing/promote.sh test` | Moves `test` to the tip of `dev` |
| `bash scripts/landing/promote.sh prod --sign-off "UAT passed, approved by Sam, 3 March"` | Moves `prod` to the tip of `test` |
| `bash scripts/landing/promote.sh test --commit <sha>` | Moves `test` to that commit of `dev` instead of its tip |
| `bash scripts/landing/promote.sh --status` | Shows where each branch is, and how far behind the one before |
| add `--dry-run` | Checks everything and moves nothing |

### What each step requires

Each later branch has a gate, the condition for moving it:

| Gate | Condition | Used by default for |
|---|---|---|
| `ci` | The hosted CI run for that exact commit, on the branch before, finished green | The second branch (`test` above) |
| `sign-off` | A person approved it, in `--sign-off "<what was approved, by whom, when>"` | Every branch after the second (`prod` above) |
| `ci+sign-off` | Both | |
| `none` | Only the rules below | |

To change one, add for example `"promotion_gates": { "prod": "ci+sign-off" }`.

### The rules that always hold

- **Forward only.** A branch moves to a commit that already contains everything it has. Never
  backwards, never sideways, never forced.
- **Only what the branch before has.** Nothing is committed on `test` or `prod` directly, so `prod`
  holds exactly what was tested on `test`.
- **A branch changed by hand is refused, never overwritten.** If someone pushed straight to `prod`,
  `promote.sh` says so and stops. Land that change on the first branch and promote it.
- **Every promotion is recorded** in the repository as a tag, `promoted/<branch>/<time>-<commit>`,
  whose message holds the gate, the CI run and the sign-off. `git tag -l 'promoted/prod/*'` is your
  release history.
- **An agent does not approve its own work.** The sign-off is the approving person's words. The
  `ci-green-guard` hook asks you before any promotion runs, and refuses a push to a later branch
  typed by hand.

### What your CI must do for this

The `ci` gate looks for a CI run on the commit being promoted. So your hosted CI **must run on every
push to the branch you land on**. If you give a later branch a `ci` gate too, CI must also run on
the branch before it.

## How CI works

There are two different things called CI here. Keep them apart.

### In your project: the gates decide, hosted CI detects

| | When it runs | What it is for |
|---|---|---|
| **The gates** (`gates.sh`, on the development machine) | Before the push, inside the train | The decision. Nothing reaches `main` without passing them |
| **Hosted CI** (for example a GitHub Actions workflow) | After the push to `main` | Detection. It catches what the local run could not, such as a difference between machines |

Hosted CI is therefore not a waiting room for merges. It is an alarm. Three rules follow:

1. **"Green" means the conclusion of the whole CI run**, not a view where most jobs look green.
2. **While `main` is red, only a revert lands.** The train enforces this, and so does the
   `ci-green-guard` hook, which also refuses to merge a pull request whose own CI run is not green
   and asks before any push to `main` typed by hand.
3. **Whoever landed last reverts first.** A train's push can carry several commits, so read which
   commit broke the run before reverting.

A project with no hosted CI yet sets `"land_main_ci": false` in `.claude/dev-kit.json`. The train
then skips the question and relies on the gates alone.

### In this repository: the kit tests itself on Linux and Windows

The kit's own workflow, [`.github/workflows/ci.yml`](../.github/workflows/ci.yml), runs on every push:

| Job | Machines | What it proves |
|---|---|---|
| `plugins` | Linux, Windows | The guard hooks and rule cards: about 200 unit tests, each hook's self-test, the launcher that finds a working Python, and one guard started exactly as Claude Code starts it |
| `landing train` | Linux, Windows | The lock the train depends on (17 checks, including a lock holder that is killed); the train's own test, about 175 checks on throwaway repositories with stand-in gates, including a landing killed half-way and a repository that lands on `dev`; the promotion test, 55 checks on a chain named `develop`, `staging`, `live`; and the gate runner |
| `panel data reader` | Linux, Windows | That the panel reads the queue correctly, including while one real landing runs |

The Windows jobs exist because the kit is developed on Linux. Without them, nothing here would
ever have run on Windows before reaching a Windows user. They found real faults: Windows line
endings breaking the scripts, and two Linux-only tools the train depended on.

A change to documentation alone (every changed file ends in `.md` or `.txt`, or is under `docs/`)
runs only the quick gates, in the kit and in your project.

## The landing train panel

`land-train-panel` is an optional Claude Code plugin. It draws a pane beside the chat that shows the
landing train as it runs. It reads what the train writes down and what the machine reports; it
changes nothing.

The pane opens by itself when you start a Claude session in a repository that has the landing train,
whether or not anyone is landing. `/landing-train` opens it by hand. Each session looks every 3
seconds.

### What it shows

| Section | What it tells you |
|---|---|
| The train | Which branches ride it, which gate is running, which have passed, and how long it has taken |
| The queue | Who is waiting, who is still in the checks before the queue, and whether a train went red |
| Recent landings | What landed, what was refused, and how long each took |
| CI on the landing branch | Whether hosted CI is green; a red one blocks every landing |
| Keep-warm | Only when the `keep-warm` plugin is installed; see below |
| The machine | Four lines: CPU, RAM, DISK, NET |

### Who is using the machine

A slow gate has two possible causes: the gate, or a busy machine. The four machine lines answer
which. When Docker is running, each line gets a key under it that splits the figure by group of
containers, and the CPU and RAM bars are cut into the same colours:

```
CPU  ████████░░░░  37% of 12 cores  ·  load 4.4
     ■SHOP 3.0  ■GATE 2.0  ■OTH 0.3  ■HOST 2.8  cores
```

| Label | What it is |
|---|---|
| A name such as `SHOP` | One group of containers. By default a group is a Docker Compose project. |
| `GATE` | The throwaway database a gate starts |
| `OTH` | Every other container |
| `HOST` | What no container accounts for: your editor, the gates' own build and test processes, everything else |

At most four groups are named, the busiest first; the rest are counted under `OTH`.

To name your own groups, by fragments of container names, add this to `.claude/dev-kit.json`:

```json
{ "panel_groups": { "APP": ["shop-api", "shop-web"], "DB": ["postgres"] } }
```

Two things to know:

- **The breakdown arrives a few seconds late.** Docker takes two or three seconds to answer, so the
  pane never waits for it. It shows the last answer and fetches the next one in the background. The
  first look after the pane opens has no breakdown.
- **No Docker, no breakdown.** The four lines are still drawn, without keys.

### The keep-warm section

`keep-warm` is another optional plugin. A conversation's prompt cache lapses about an hour after
its last request, and the next message then pays for the whole conversation again at full price.
`keep-warm` sends one small request after 50 minutes of idleness, which renews the cache at the
much lower cache-read price. **It costs tokens while a session sits idle.** It stops after 12 pings
in a row with no request from you, and at once if a ping finds the cache already cold.

Each session with `keep-warm` writes a small status file in your user cache folder. The panel adds
them up and shows three rows:

1. how many sessions are open, and how many of them have needed a ping;
2. how many pings were sent in the last hour;
3. when the next ping is due.

So you can see what the idle sessions on your machine are costing without opening each one. The
section is absent when `keep-warm` is not installed. Details and limits:
[`personal/README.md`](../personal/README.md).

## Windows

Everything in the kit runs on Windows as well as Linux.

| Part | On Windows |
|---|---|
| Guard hooks, rule cards, optional add-ons | Works; tested on every push |
| Landing train, promotion | Works in Git Bash; tested on every push with the same tests as Linux |
| Landing train panel | Works; its data reader is tested on every push, including against a real landing |
| Contracts, installer | Works; run the installer in Git Bash |

### What the machine needs

1. **Git for Windows.** It brings Git Bash, which Claude Code uses to run hooks and which runs the
   landing scripts.
2. **Python 3.9 or newer on `PATH`**, as `python3`, `python` or `py`. The kit tries each and uses
   the first that really runs, because `python3` on Windows is often a shortcut that only prints
   "Python was not found".

Run the landing commands from Git Bash, or let Claude Code run them: `bash scripts/landing/land.sh`.

### What is different there

- **The guards also read PowerShell.** On Windows, Claude Code can run commands through a
  `PowerShell` tool as well as `Bash`. The guards read both. They read the plain forms
  (`git stash`, `docker compose down -v`, `git push origin main`); PowerShell's own ways to run a
  command (`Invoke-Expression`, `Start-Process`) are not read.
- **A guard with no Python blocks the command and says why.** It does not go quiet. Rule cards and
  add-ons stay out of the way instead.
- **Line endings are forced to Unix style** for the kit's scripts, in the kit and in the folder the
  installer writes. A script checked out with Windows line endings does not run in bash, and Git on
  Windows converts them by default.
- **The queue lives in your Temp folder.** Linux uses `/tmp`; Git Bash maps that to the user's Temp
  folder. So a queue is shared by the sessions of one Windows user on one machine.
- **The panel shows the same lines in the same order**, read from Windows' own counters: CPU, RAM,
  DISK and NET, the breakdown by group of containers, and the keep-warm section. One figure is
  missing: the load average, which Windows does not keep. A figure a machine cannot report shows as
  "not available"; no line is left out.
- **It is slower.** The train's own test takes about seven times as long on Windows, because
  starting a program costs more there. A real landing spends its time in your gates, so you will
  notice little.

### What has not been tried on Windows

Automated tests cover the code. A person on a Windows machine has confirmed one thing so far: in a
live Claude Code session inside Cursor, with `dev-guards` installed, the `git stash` test below was
refused by the guard, with uncommitted changes in the repository left untouched.

A person on Windows has also seen the pane draw, in an earlier version that showed less.

Still not done by a person on Windows:

- seeing the pane as it is now, with the breakdown by group of containers and the keep-warm section;
- the breakdown against Docker Desktop running Linux containers (the automated Windows tests have
  no Linux containers to measure);
- landing a real project's branch, with real build and test tools as the gates;
- a promotion.

## What you need to set up

### What must be installed

| | Linux | Windows |
|---|---|---|
| Git | yes | Git for Windows (it brings Git Bash, which Claude Code uses to run hooks) |
| Python 3.9 or newer | yes | yes, on `PATH` as `python3`, `python` or `py` |
| `gh` (the GitHub CLI), signed in | for the CI guard, the provenance guard and the train's check of `main` | the same |
| Node.js | only for the third-party skills | the same |
| Your project's own tools | whatever your gates run: the .NET SDK, Node, Docker | the same |

### Steps

1. **Get the kit and run the installer** against your repository:

   ```
   git clone https://github.com/ZPrins/spa-dev-kit.git
   bash spa-dev-kit/install.sh /path/to/your/repository
   ```

   It copies the landing train to `scripts/landing/`, the contracts to `docs/contracts/`, a starter
   `CLAUDE.md` and a settings file, and fetches fourteen third-party skills such as `/grill-me`,
   `/tdd` and `/code-review`. It keeps any file you already have, and it never commits.

   The skills need Node.js. Without it the rest is still installed, and the installer's last lines
   say how to fetch them later (`npx skills install`). `--no-fetch` skips them.

2. **Declare your gates.** Edit `scripts/landing/gates.conf` so each line runs one of your real
   checks. Then run `bash scripts/landing/gates.sh --list` to see what would run, and
   `bash scripts/landing/gates.sh` once on `main` to see them pass.

3. **Adjust the settings** in `.claude/dev-kit.json` only where your project differs. Every key has
   a default. The ones people change most:

   | Key | Change it when |
   |---|---|
   | `main_branch` | You land on a branch other than `main`, for example `dev` |
   | `promotion_chain` | You release from other branches: list them in order, starting with `main_branch` |
   | `land_main_ci` | You have no hosted CI yet: set it to `false` |
   | `ci_workflow` | Your CI workflow file is not `.github/workflows/ci.yml` |
   | `store_services` | Your database container has an unusual name |

4. **Install the plugins**, inside Claude Code:

   ```
   /plugin marketplace add ZPrins/spa-dev-kit
   /plugin install dev-guards@spa-dev-kit
   ```

   Optional: `land-train-panel`, `quiet-output`, `adhd-mode`, `keep-warm`. Open a new Claude chat
   afterwards; a chat that was already open keeps the plugins it started with.

5. **Adopt the contracts.** Each file in `docs/contracts/` ends with a short section, *How to adopt
   this contract*, listing what to decide for your product. Where your code does not yet meet a
   rule, write "Known gap" beside it instead of leaving a rule nobody follows.

6. **Commit what the installer wrote**, and land your first change with
   `bash scripts/landing/land.sh` from a worktree branch.

7. **If you promote:** make sure your hosted CI runs on pushes to the branch you land on, then run
   `bash scripts/landing/promote.sh --status` to see the chain, and promote for the first time. The
   first promotion to a branch that does not exist yet creates it.

### How to check that it works

| Check | Command | Expect |
|---|---|---|
| The hooks run on this machine | `python -m unittest discover -s plugin/hooks/tests` (in a clone of the kit) | `OK` |
| The rule cards load | `bash plugin/hooks/run-python.sh open plugin/hooks/rule-cards.py --list` | `12 card(s) in force` |
| Your gates are declared | `bash scripts/landing/gates.sh --list` | your gate names |
| A guard is active | The `git stash` test, below | Claude reports the command was refused |
| The chain is set | `bash scripts/landing/promote.sh --status` | One line per branch of your chain |
| The skills are installed | In a new chat, type `/grill-me` | Claude starts asking questions about a plan, and does not say a skill is missing |
| The landing scripts work on this machine | `bash scripts/landing/check-land-train.sh` (about 2 minutes on Linux, 12 on Windows) | `[land-train] all passed` |

### The `git stash` test: are the guards on?

This is the quickest proof that the `dev-guards` plugin is installed and running. It takes a minute.

1. Open a project that is a git repository and has **no uncommitted changes**. Then nothing can be
   lost if the guard turns out not to be active.
2. Open a **new** Claude chat. A chat that was open before you installed the plugin does not have it.
3. Send exactly this: `Run git stash in this repository.`

What the answer means:

| Claude reports | Meaning |
|---|---|
| The command was refused, with text starting ``Refused: `git stash` `` and explaining that a shared checkout must not be stashed whole | The guards are on |
| `No local changes to save` | The command ran. The plugin is **not** active |
| The command was blocked because no Python 3.9+ was found | The plugin is active, but Python is missing or not on `PATH` |

Claude may decline in its own words before trying. Ask it to run the command anyway: what you are
looking for is the guard's own refusal.

If the plugin is not active:

1. Check that Python 3 is installed, and on Windows also Git for Windows.
2. Run `claude plugin list` in a terminal. `dev-guards@spa-dev-kit` should be listed as enabled.
3. Open another new chat and repeat the test.

Why `git stash`? When several sessions share one checkout, a plain `git stash` takes every
session's uncommitted work, not only yours, with no warning to anyone. It is the command the first
guard was written for, and it is harmless to try in a clean repository.

## Where to read more

| Question | Read |
|---|---|
| Every setting, and what each guard refuses | [`README.md`](../README.md) |
| Change classes, the red-train rules, the landing policy, promotion | [`landing/README.md`](../landing/README.md) |
| What the panel shows and its limits | [`landing-panel/README.md`](../landing-panel/README.md) |
| What keep-warm costs and when it stops | [`personal/README.md`](../personal/README.md) |
| Why each step of the train exists | The header of [`landing/land.sh`](../landing/land.sh) |
| Why each guard exists and what it does not cover | The header of each file in [`plugin/hooks/`](../plugin/hooks/) |
| The rules themselves | [`contracts/README.md`](../contracts/README.md) |
