# The landing train

*This page says `main` for the branch changes land on. That branch is a setting (`main_branch`): a team
that lands on `dev` reads `dev` wherever this page says `main`.*

A change reaches `main` by passing the project's gates on the development host, in a queue shared by
everyone landing on that host. It replaces "open a pull request and wait for hosted checks" for a
team that is still building the product. Hosted CI still runs on every push, as detection.

Use it when several people or agent sessions land on the same repository from the same machine, and
the gates take long enough that landing one branch at a time makes everyone wait.

## Land a change

1. Work on a branch in its own worktree: `git worktree add ../my-change -b my-change origin/main`
2. Commit. Every commit message carries a change class (below): `Change-Class: REFACTOR`
3. From the worktree: `bash scripts/landing/land.sh`

`land.sh` exits 0 when your branch is on `main`, and moves your worktree onto it. If it refuses,
its last lines say why, which test failed, whether your branch is the cause, and what to do next.

| Command | Use it when |
|---|---|
| `bash scripts/landing/land.sh` | The normal case: ride the next train |
| `bash scripts/landing/land.sh --solo` | The change is too risky to share a gate run with others |
| `bash scripts/landing/land.sh --dry-run` | You want every check and gate, without the push |
| `bash scripts/landing/gates.sh --quick` | You want the fast gates only, before you try to land |

## What happens when you land

1. **Checks before the queue**, on your branch alone, so a change that would be refused anyway never
   makes others wait:
   - every commit has a `Change-Class:` line, and a `VISIBLE` commit has an `Owner-Sign-Off:` line;
   - no migration you add shares a timestamp with one on `main` or on a branch already queued;
   - stacked on `main`, your branch conflicts with nothing and undoes nothing already there;
   - the quick gates pass.
2. **The queue.** One landing lock per repository on the host.
3. **Never onto a red `main`.** While the latest hosted CI run on `main` is red, only a `git revert`
   lands: revert first, fix after. A run that is red only from a network failure is re-run once.
4. **The train.** Every branch waiting, oldest first, up to six, is stacked on `main` in a temporary
   worktree and gated once. If `main` moved while the gates ran, it stacks and runs again.
5. **The push**, fast-forward only. Each waiting `land.sh` then reads its own result.

### A red train

It does not refuse everyone. It reads the failure for the branch most likely to be the cause (the
one that touches the failing test's file, for example) and runs that branch alone first. Without a
clear suspect it keeps the first half and runs again. Only a branch that is **red alone** is refused,
so a flaky test can cost a run but never a branch.

A branch that conflicts with the others waits for a later train; it is refused only if it conflicts
with `main` itself. A branch amended while it waited is refused, because what was checked is no
longer what is there. A revert, `--solo` and `--dry-run` are never stacked with anything.

### A landing that undoes someone else's work

Refused, unless it says so. The usual cause is not intent: a branch squashed with
`git reset --soft origin/main` takes the new `main` as its parent and keeps its old files, so a
rebase sees nothing to do and the gates see code that was green. Squash against
`git merge-base origin/main HEAD` instead, then rebase.

When undoing a commit is the change, name it in a commit message: `Reverts: <sha>`, one line per
commit, or use `git revert`.

## Promoting: from the landing branch to the branches you release from

Some teams land on one branch and release from others: `dev`, then `test`, then `prod`, or whatever
they call them. `promote.sh` moves each later branch forward to a commit the branch before it already
has, and only when that step's condition is met. The later branches never get commits of their own,
so what reaches the last one is exactly what was tested on the ones before.

Set the chain once, with your own names, in `.claude/dev-kit.json`:

```json
{
  "main_branch": "dev",
  "promotion_chain": ["dev", "test", "prod"]
}
```

| Command | What it does |
|---|---|
| `bash scripts/landing/promote.sh test` | Moves `test` to the tip of `dev` |
| `bash scripts/landing/promote.sh prod --sign-off "UAT passed, approved by Sam, 3 March"` | Moves `prod` to the tip of `test` |
| `bash scripts/landing/promote.sh test --commit <sha>` | Moves `test` to that commit of `dev`, not its tip |
| `bash scripts/landing/promote.sh --status` | Shows where each branch is and how far behind |
| `... --dry-run` | Checks everything, moves nothing |

Each later branch has a gate:

| Gate | Condition | Default for |
|---|---|---|
| `ci` | The hosted CI run for that commit, on the branch before, concluded success | The second branch of the chain |
| `sign-off` | A person approved it, in `--sign-off "<what, by whom, when>"` | Every branch after the second |
| `ci+sign-off` | Both | |
| `none` | Only the rules below | |

Change one with `"promotion_gates": { "test": "ci", "prod": "ci+sign-off" }`.

Rules that hold whatever the gate:

- **Forward only.** A branch moves to a commit that already contains everything it has. Never back,
  never sideways, never forced.
- **Only what the branch before has.** A commit that is not on the earlier branch cannot be promoted.
- **A branch changed by hand is refused, never overwritten.** If someone pushed to `prod` directly,
  `promote.sh` says so and stops. Land that change on the landing branch and promote it.
- **Every promotion is recorded** as a tag, `promoted/<branch>/<time>-<sha>`, whose message holds the
  gate, the CI run and the sign-off. `git tag -l 'promoted/prod/*'` is the release history.

An agent does not write a sign-off of its own: the person who approved gives it. The `ci-green-guard`
hook asks the user before any promotion, and refuses a push to a later branch typed by hand.

## Change classes

Every commit declares exactly one. The class decides what you capture **before the first edit** and
what the commit message must prove. It serves one rule: the implementation may change; existing
observable behaviour may not, unless the owner approved it. "Tests are green" is not the proof; a
before-and-after comparison of the behaviour is.

| Class | What it is | Capture before the first edit | Prove in the commit message |
|---|---|---|---|
| `TEXT` | Documentation, comments, wording | Nothing | The diff touches no file that is built, shipped or run |
| `GATE` | A new check, test, lint rule or CI step | How many tests each suite runs; the result of every existing gate | No runtime file changed. The new gate was shown red once on a planted fault, then green |
| `BUILD` | Compiler, linter or tool settings, with no intended behaviour change | The build output and the test counts | Build output identical, or every difference explained |
| `REFACTOR` | Code moves, type conversions, extractions | The measurement that shows the behaviour, run on the unchanged code | The same result as the baseline. No behaviour change rides along |
| `VISIBLE` | Anything a user, client, script or operator could observe differently | As `REFACTOR`, plus a list of who consumes the behaviour | The owner's sign-off, given before it lands: `Owner-Sign-Off: <what was approved, where, when>` |

If the baseline cannot be measured, the change does not start. Building the measurement is its own change.

An agent does not write its own `Owner-Sign-Off:` line. The owner gives it in the session, and the
line records what they said.

## The commit message is the record

It holds what a pull-request description used to: the change class, what was measured before and
after, what was not verified, and `Closes #N` so the issue closes linked to the commit. A branch may
carry several commits, and each keeps its own class and proof, so one change can be reverted alone.

When hosted CI goes red after a train's push, read which commit caused it before reverting; whoever
landed last reverts first.

## Set it up in a repository

Requires bash 4.4+, git 2.31+, Python 3.9+, and the `gh` CLI unless hosted CI is turned off. It uses no
Linux-only tool: its locks are held by `land-lock.py`, which works the same on Linux and on Windows.
Linux and Windows (Git Bash) are both tested on every push. On Windows the train's own test takes about
seven times as long as on Linux, because starting a process costs more there; a real landing spends
its time in your gates, not in these scripts.

1. Copy this folder to `scripts/landing/` in your repository (or run the kit's `install.sh`).
2. Edit `scripts/landing/gates.conf`: one line per gate, `name | quick or full | paths | command`.
   The shipped lines assume `backend/`, `tests/` and `frontend/`. Check with
   `bash scripts/landing/gates.sh --list`, then run `bash scripts/landing/gates.sh` once on `main`.
3. Optional settings, in `.claude/dev-kit.json` at the top of the repository:

   | Key | Default | Meaning |
   |---|---|---|
   | `main_branch` | `main` | The branch changes land on. Set `"dev"` when you land on `dev` and promote from there |
   | `promotion_chain` | none | The branches a change is promoted through, in order, starting with `main_branch` |
   | `promotion_gates` | `ci`, then `sign-off` | The condition for moving each later branch |
   | `ci_workflow` | `.github/workflows/ci.yml` | The hosted workflow whose runs on that branch count as CI |
   | `land_main_ci` | `true` | `false` when there is no hosted CI to ask |
   | `land_train_cap` | `6` | The most branches one train carries |
   | `generated_files` | API types, OpenAPI documents, EF model snapshots | Files a tool regenerates; only an exact stale copy counts as undoing them |

4. Commit `scripts/landing/` and land it the old way one last time.


### Database tests

`with-postgres.sh` runs one command against a Postgres container that exists only for that command,
on a free port, and removes it afterwards. The command reads `TEST_POSTGRES_CONNECTION`. Tests that
need a database never see a development or live one.

## Watch the train: the panel

The train needs no panel; everything above works without one. The panel is a separate Claude Code
plugin that shows, beside the chat, what these scripts write down:

```
/plugin marketplace add ZPrins/spa-dev-kit
/plugin install land-train-panel@spa-dev-kit
```

It opens by itself when a session starts in a repository that has `scripts/landing/land.sh`;
`/landing-train` opens it by hand. It only reads; it never changes the queue or a landing.

| The panel shows | Which these scripts provide |
|---|---|
| Who is checking before the queue, who is queued, who rides the running train | The queue entries and the locks `land-lock.py` holds |
| Each gate of the running train, and its time so far against its usual time | The `[gates]` lines `gates.sh` prints |
| A red train being split, and which branch is tried alone | What `land-record.py` writes down |
| Each refused branch, its failed gates and the next step | The block `land-summary.py` writes |
| The last landings | The history `land-record.py` keeps |
| Whether hosted CI on the landing branch is green | `gh`, for the `ci_workflow` setting |

It also shows the machine, because a slow gate is either the gate or a busy machine:

- **Four lines: CPU, RAM, DISK, NET.** When Docker is running, each has a key under it that splits
  the figure by group of containers:

  ```
  CPU  ████████░░░░  37% of 12 cores  ·  load 4.4
       ■SHOP 3.0  ■GATE 2.0  ■OTH 0.3  ■HOST 2.8  cores
  ```

  `GATE` is the throwaway database `with-postgres.sh` starts for a gate (containers named
  `gates-pg-...`). `HOST` is what no container accounts for, which includes the gates' own build and
  test processes. The other groups are Docker Compose projects, or your own: set `panel_groups` in
  `.claude/dev-kit.json`, for example `{ "APP": ["shop-api", "shop-web"], "DB": ["postgres"] }`.
- **A keep-warm section**, when the optional `keep-warm` plugin is installed: how many sessions are
  open, how many pings went out in the last hour, and when the next is due.

Two limits follow from how the train works: the panel shows the train of the machine it runs on,
because the queue lives in that machine's temp folder, and a train that ended green leaves no gate
rows, because `land.sh` deletes a green train's log.

It works on Linux and on Windows. [The panel's own README](https://github.com/ZPrins/spa-dev-kit/blob/main/landing-panel/README.md) has
everything it shows, its limits and where it stands on Windows.

## Files


| File | What it does |
|---|---|
| `land.sh` | The landing itself; its header explains every step and why it is there |
| `gates.sh`, `gates.conf` | Runs the project's gates and prints what the other scripts read |
| `with-postgres.sh` | A throwaway Postgres for one command |
| `check-landing-reverts.py` | Refuses a landing that undoes a change already on `main` |
| `land-checks.py` | Migration timestamp clashes; whether a red CI run is only the network; settings |
| `land-blame.py` | Which branch of a red train to try alone first |
| `land-summary.py` | The block a refused landing ends on |
| `land-record.py` | Writes down each train and each result, for a status panel or a later reader |
| `land-lock.py` | The landing lock and the mark that a landing is alive; ends with its landing however that ends |
| `land-env.sh` | What differs between Linux and Windows, settled once: which Python, path spelling, UTF-8 |
| `promote.sh` | Moves the later branches of the chain forward, one gate at a time |
| `check-promote.sh` | `promote.sh`'s own test, on throwaway repositories |
| `check-land-train.sh` | The train's own test, on throwaway repositories with stub gates |

## Test the kit itself

```
bash landing/check-land-train.sh
bash landing/check-promote.sh
for f in land-checks land-record land-summary check-landing-reverts; do python3 landing/$f.py --selftest | tail -1; done
```
