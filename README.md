# spa-dev-kit

Working practices for teams building single-page apps on React, ASP.NET Core and Postgres with
Claude Code: guard hooks, a landing train, and engineering contracts.

| Part | Folder | Status |
|---|---|---|
| Guard hooks (Claude Code plugin) | [`plugin/`](plugin/) | ready |
| Landing train | [`landing/`](landing/README.md) | ready |
| Engineering contracts | `contracts/` | in progress |
| Optional personal setup | `personal/` | in progress |

## Install the guard hooks

Requires Python 3.9+ and, for two of the guards, the `gh` CLI.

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
| `ci-green-guard` | A PR merge whose CI run is not green; a push to the main branch while its CI is red | Any push to the main branch typed by hand |
| `gh-provenance-guard` | A `gh` comment, issue, PR or review whose body does not say who wrote it; an agent applying the go-ahead label | |

A refusal names the reason and what to do instead. Each guard has a one-shot override prefix
(`KIT_STORE_OPS_APPROVED=1`, `KIT_CI_RED_APPROVED=1`, `KIT_PROVENANCE_APPROVED=1`) that only the
user may authorise, in their own message. The header of each file in
[`plugin/hooks/`](plugin/hooks/) explains why the guard exists and what it deliberately does not cover.

## Settings

`.claude/dev-kit.json` at the root of your project. All keys are optional.

| Key | Default | Meaning |
|---|---|---|
| `main_branch` | `main` | The protected branch |
| `repo` | from `git remote` | `owner/name` on GitHub |
| `ci_workflow` | `.github/workflows/ci.yml` | The workflow whose conclusion counts as CI |
| `pr_body_workflow` | none | A second workflow that must be green before a PR merge |
| `land_command` | `bash scripts/landing/land.sh` | What an agent is told to use instead of a hand-typed push |
| `store_services` | common database names | Name fragments that mark a container or volume as a data store |
| `deploy_scripts`, `restore_scripts` | `deploy.sh`, `restore.sh` | Scripts that restart the running stack |
| `owner_login` | none | GitHub login that counts as "the owner" in a provenance line |
| `gated_label` | `ready-for-agent` | A label only the owner may apply; empty gates none |

## Set up the landing train

Copy [`landing/`](landing/) to `scripts/landing/` in your repository and edit `gates.conf`.
[`landing/README.md`](landing/README.md) has the policy, the steps and the settings
(`land_main_ci`, `land_train_cap`, `generated_files`, read from the same `.claude/dev-kit.json`).

## Run the tests

```
python3 -m unittest discover -s plugin/hooks/tests
for f in ci-green-guard gh-provenance-guard provenance shell_parse; do python3 plugin/hooks/$f.py --selftest | tail -1; done
bash landing/check-land-train.sh
for f in land-checks land-record land-summary check-landing-reverts; do python3 landing/$f.py --selftest | tail -1; done
```
