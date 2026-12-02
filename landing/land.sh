#!/usr/bin/env bash
#
# Land the current branch on `main`: stack it with the branches waiting, run every gate locally, fast-forward push.
#
# WHY THIS EXISTS
#
# While a product is in development, a change can reach `main` by passing the gates on the development host
# instead of by a pull request waiting on hosted checks. Hosted CI still runs on every push to `main`, as
# detection after the fact; this script is the gate before it. README.md beside this file has the policy.
#
# WHAT IT DOES
#
#   1. Refuses unless: this is a branch (not `main`) with no uncommitted tracked changes, every commit
#      since origin/main carries a `Change-Class:` trailer, and a VISIBLE commit also carries an
#      `Owner-Sign-Off:` line (what the owner approved, and where -- the session, on a date). Then, so a
#      change that would be refused anyway never waits for the lock or turns a whole train red, before it
#      joins the queue:
#        - no migration it adds shares a timestamp with one on origin/main, another it adds, or one added
#          by any other live queue entry (land-checks.py migrations; it names both files);
#        - stacked on origin/main as the train will stack it (a throwaway worktree, the same cherry-pick),
#          it conflicts with nothing and undoes nothing already there (check-landing-reverts.py);
#        - the quick gates (`gates.sh --quick`): whatever the project marks as fast enough to run first.
#      --solo, --dry-run, a revert and KIT_CI_RED_APPROVED=1 pass the same checks.
#   2. Joins the queue and takes the landing lock (one per repository on this host). The lock, and the
#      mark that says this landing is alive, are held by land-lock.py: they end with this script however it
#      ends, and they work the same on Linux and on Windows.
#   3. Refuses while `main`'s latest completed CI run is red, unless every commit being landed is a
#      `git revert` -- revert first, fix after. The user's KIT_CI_RED_APPROVED=1 prefix overrides.
#      A red that is only the network (every failed job's failed steps show a signature land-checks.py
#      ci-transient knows -- IncompleteRead, a reset connection, a 502/503/504, an unresolved host, a TLS
#      handshake timeout -- and no failing test) is re-run once (`gh run rerun <id> --failed`, written down
#      in $QUEUE/main-ci-reruns so it is never re-run twice), and land.sh waits for it, up to 20 minutes,
#      with the lock released, reading the run by its id: the completed-runs listing lags a re-run.
#      A project with no hosted CI sets `"land_main_ci": false` in .claude/dev-kit.json and skips this step.
#   4. Lands THE TRAIN: every branch waiting, oldest first, up to the cap, stacked in a temporary
#      worktree on origin/main and gated ONCE by gates.sh. If origin/main moves while it runs, it stacks
#      and runs again. Before the gates, check-landing-reverts.py refuses a stack that undoes a change
#      already on main -- a commit squashed onto a stale tree is "up to date" to the rebase and green to
#      the gates. `Reverts: <sha>` in a commit message is how a landing says it means to.
#   5. Pushes the stack to main (fast-forward only). Each waiting land.sh then gets the lock, reads that
#      its branch landed, moves its own worktree onto main and exits 0.
#
# WHY A TRAIN. Gates that take 30 minutes, with one landing holding the lock at a time, make eight waiting
# branches cost four hours to land changes the same run could have proved together.
#
#   - It never touches another session's worktree: it reads their commits from the shared object store,
#     and each land.sh moves its own branch.
#   - A red train keeps its first half and runs again, down to the one branch that is red alone. That
#     branch gets the refusal; the others go on. When a half is green, what is left of that red train must
#     hold the cause, so it is halved too rather than run whole again. Only a branch red ALONE is refused, so
#     a flake can cost a run, never a branch. The count of suspects is a file in the queue directory, because
#     the lock holder exits as soon as its own branch is settled and the next one has to know.
#   - Before halving, a red train is read for blame (land-blame.py): the gates that failed and the
#     failing tests, against the files each branch changes. When one branch stands out -- it changes a failing
#     test's file, a type that file names, a table it reads, or alone touches the failed gate's area -- the
#     next train is that branch ALONE. Red alone, it is refused, as any branch red alone is; green alone, it
#     lands (it was gated on main with it included) and halving carries on with the rest. Blame only orders
#     the search, so a wrong guess costs one run, never a branch. It is a file beside `halving`, for the same
#     reason, and expires the same way.
#   - A branch that conflicts with the stack is left for a later train; one that conflicts with main alone
#     is refused. So is one amended while it waited, or while the gates ran: that is not the commit that
#     was checked, and the train runs again without it.
#   - A revert, a --solo, a --dry-run and a land on KIT_CI_RED_APPROVED=1 are never stacked with anything.
#   - Nothing central: a result is a file beside the queue entry, written under the lock, and the next in
#     line depends on nothing a dead lock holder left. Gates it had started may run on, but only land.sh
#     pushes, so they can reach nothing. If it died between its push and its results, a carried branch can
#     be refused as conflicting with main even though it landed: safe, and visible on main.
#
# WHAT IT WRITES DOWN. A reader (or a status panel) should see what land.sh did, never what it infers
# from the logs, so land.sh writes the facts it decides by (land-record.py has the shapes):
#   - $QUEUE/attempts/<pid>-<attempt>.json, one per train (named as its train-<pid>-<attempt>.log): its kind,
#     riders, suspects, blame and the entries it passed over, written when the riders are fixed; rewritten at
#     its end with the outcome, who landed, who was refused and who is still suspected. Kept 7 days.
#   - $QUEUE/history.jsonl, one line for every entry settled: each result file written, a session refused
#     by its own land.sh (amended while it waited, main red, an error), and a session gone before a result
#     (withdrawn). Never truncated here.
#   - $QUEUE/flakes.jsonl, one line for every `[gates] flake: <gate> <test>` a train's log holds: a test that
#     failed and then passed on one rerun.
#   Every write is best effort: a failed one is a warning line, never a different landing.
#
# WHAT A REFUSED SESSION IS TOLD. Every refusal ends on the same block (land-summary.py),
# so the agent that owns the branch can act without reading a log of thousands of lines: the reason, whether
# this branch is known to be the cause (red alone) or not (and whom it rode with), the failed gates, the
# failing tests with the first line of each error, which of them were flakes before (flakes.jsonl), the log,
# and the next step. A refusal written into history.jsonl carries the same block as its "summary".
#
# COSTS. Each run is a fresh worktree, so package restores and the build start cold. A train with one bad branch
# costs a few runs, and a failure that hits every branch costs several halvings before each is refused;
# the lock is held throughout, with the attempts capped below.
#
# `Closes #N` in a commit message closes the issue on push, linked to the commit, which carries the
# change class and the proof -- the record a PR description used to hold.
#
# SETTINGS, all optional, in .claude/dev-kit.json at the repository root:
#   "ci_workflow"     the hosted workflow whose runs on main are "CI" (default .github/workflows/ci.yml)
#   "land_main_ci"    false = do not ask GitHub for main's CI state (a project with no hosted CI)
#   "land_train_cap"  the most branches one train carries (default 6)
#   "main_branch"     the branch changes land on (default main). A team that lands on `dev` and promotes
#                     dev -> test -> prod sets it to "dev"; promote.sh beside this file moves the others.
#
# Usage:
#   bash scripts/landing/land.sh            # from a worktree branch
#   bash scripts/landing/land.sh --solo     # gate this branch alone, for a change too risky to share a run with
#   bash scripts/landing/land.sh --dry-run  # everything except the push; alone, so nobody else's push depends on it
#   bash scripts/landing/check-land-train.sh   # the train's self-test, on throwaway repositories

set -uo pipefail

# HERE is where the landing scripts are; ROOT the worktree being landed; REL the first inside the second,
# which is also where the train's own worktree holds its copy of the gates.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=land-env.sh
. "$HERE/land-env.sh"       # python3 and `native` paths, the same on Linux and in Git Bash on Windows
HERE="$(native "$HERE")"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null)" || { echo "[land] REFUSED: $HERE is not inside a git repository" >&2; exit 2; }
REL="$(git -C "$HERE" rev-parse --show-prefix)"; REL="${REL%/}"; REL="${REL:-.}"
cd "$ROOT"

setting() { python3 "$HERE/land-checks.py" config "$1" 2>/dev/null; }
# One queue and one lock per repository on this host, whichever worktree a landing starts from.
REPO_ID="$(git rev-parse --path-format=absolute --git-common-dir | cksum | cut -d' ' -f1)"
LOCK="$(native "${LAND_LOCK:-/tmp/land-$REPO_ID.lock}")"
QUEUE="$(native "${LAND_QUEUE:-/tmp/land-queue-$REPO_ID}")"
TRAIN_CAP="$(setting land_train_cap)"; [[ "$TRAIN_CAP" =~ ^[1-9][0-9]*$ ]] || TRAIN_CAP=6
CI_WORKFLOW="$(setting ci_workflow)"; CI_WORKFLOW="${CI_WORKFLOW##*/}"; CI_WORKFLOW="${CI_WORKFLOW:-ci.yml}"
MAIN_CI="$(setting land_main_ci)"; [[ "$MAIN_CI" == off ]] || MAIN_CI=on
# The branch changes land on: "main_branch" in .claude/dev-kit.json (`dev`, `trunk`, ...), `main` when not
# set. Everywhere below, and in every comment of this file, "main" means that branch.
MAIN="$(setting main_branch)"; MAIN="${MAIN:-main}"
export LAND_MAIN_BRANCH="$MAIN"     # gates.sh measures a change against the same branch
CLASSES="TEXT|GATE|BUILD|REFACTOR|VISIBLE"

say() { printf '\033[1m[land] %s\033[0m\n' "$*"; }

# The refusal summary (WHAT A REFUSED SESSION IS TOLD). Each refusing path sets what it knows before `die`.
REFUSE_CODE=""      # the reason: red, conflict, amended, reverts, migration-clash, quick, main-red, ...
REFUSE_CULPRIT=""   # "yes (red alone)", "no (rode with: a, b)"; empty is n/a
REFUSE_WHERE=""     # "before the queue" when there is no train to name
REFUSE_LEAD=""; REFUSE_ATTEMPT=""; REFUSE_LOG=""; REFUSE_NEXT=""
REFUSE_GATES=(); REFUSE_DETAILS=()
SUMMARY_JSON=""     # the same facts as JSON, for this session's own history line
next_step() {
  case "$1" in
    red) echo "fix the failing tests above on the branch (the log has the full output), commit, and land again" ;;
    conflict) echo "git fetch origin $MAIN && git rebase origin/$MAIN, resolve on the branch, and land again" ;;
    amended) echo "the branch moved after it was queued; land again, and the new head is what will be checked" ;;
    reverts) echo "take main's copy of each file listed (git checkout origin/$MAIN -- <path>) and amend, or, if undoing it is the change, add 'Reverts: <sha>' to a commit message; land again" ;;
    migration-clash) echo "give the migration this branch adds a timestamp of its own (rename the file and its [Migration] id, nothing else), commit, and land again" ;;
    quick) echo "bash $REL/gates.sh --quick shows the same failure; fix it on the branch, commit, and land again" ;;
    checks) echo "fix the commit message(s) as the REFUSED line says (git commit --amend or a rebase), and land again" ;;
    main-red) echo "main itself is red: revert the change that broke it (git revert <sha>, land that) or wait for its fix, then land again; nothing is wrong with this branch as far as known" ;;
    gave-up) echo "nothing is known to be wrong with this branch alone; land again when the queue is quieter" ;;
    *) echo "read the REFUSED line above, fix what it names, and land again" ;;
  esac
}
refusal_summary() {
  local code="${REFUSE_CODE:-${EXIT_OUTCOME:-error}}" g d next
  next="${REFUSE_NEXT:-$(next_step "$code")}"
  local args=(render --reason "$code" --branch "${BRANCH:-?}" --sha "${HEAD_SHA:-$(git rev-parse HEAD 2>/dev/null)}"
              --culprit "${REFUSE_CULPRIT:-n/a}" --flakes "$QUEUE/flakes.jsonl" --next "$next")
  [[ -n "$REFUSE_LEAD" && -n "$REFUSE_ATTEMPT" ]] && args+=(--lead "$REFUSE_LEAD" --attempt "$REFUSE_ATTEMPT")
  [[ -n "$REFUSE_WHERE" ]] && args+=(--where "$REFUSE_WHERE")
  [[ -n "$REFUSE_LOG" ]] && args+=(--log "$REFUSE_LOG")
  for g in "${REFUSE_GATES[@]}"; do args+=(--gate "$g"); done
  for d in "${REFUSE_DETAILS[@]}"; do args+=(--detail "$d"); done
  SUMMARY_JSON="$(native "$(mktemp "${TMPDIR:-/tmp}/land-summary.XXXXXX")")" && args+=(--json-out "$SUMMARY_JSON")
  python3 "$HERE/land-summary.py" "${args[@]}" 9>&- 8>&- 2>/dev/null ||
    printf '[land] REFUSED %s: %s %s\n[land]   next: %s\n' "$code" "${BRANCH:-?}" "${HEAD_SHA:-}" "$next"
}
# The REFUSED line, then the summary block as the last lines this landing prints.
die() {
  EXIT_OUTCOME="${EXIT_OUTCOME:-error}"
  echo "[land] REFUSED: $*" >&2
  refusal_summary >&2
  exit 2
}

DRY=0
SOLO=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --solo) SOLO=1 ;;
    *) REFUSE_CODE=usage; die "unknown argument '$arg' (--solo, --dry-run)" ;;
  esac
done

# ---- the locks -----------------------------------------------------------------------------------
# bash has no lock of its own, so a helper holds each one (land-lock.py) for exactly as long as a pipe
# stays open that only this script holds: fd 7 for "this landing is in its checks before the queue", fd 8
# for "this landing is alive" in the queue, fd 9 for the landing lock.
# When this script exits, is killed or closes the pipe, the helper ends and the operating system
# releases the lock: nothing has to be cleaned up after a crash, on Linux or on Windows.
# EVERY CHILD CLOSES THEM (9>&- 8>&-, and 7>&- before the queue). A child that kept one open and outlived this script would keep
# the lock, or keep a dead landing looking alive: `dotnet build` starts a compiler server that does
# exactly that, and the next landing then waits on "another session is landing" with nobody landing.
ALIVE_PID=""
LOCK_PID=""
# await_helper READY_FILE WAITING_FILE HELPER_PID: until the helper has its lock; 1 when it died first.
await_helper() {
  local ready="$1" waiting="$2" pid="$3" said=0
  until [[ -f "$ready" ]]; do
    if ! kill -0 "$pid" 2>/dev/null; then [[ -f "$ready" ]] && return 0; return 1; fi
    if [[ "$said" == 0 && -n "$waiting" && -f "$waiting" ]]; then
      say "another session is landing; waiting for the lock ($LOCK)"
      said=1
    fi
    sleep 0.05
  done
}
await_exit() { local n=0; while kill -0 "$1" 2>/dev/null && (( n++ < 200 )); do sleep 0.05; done; }
take_landing_lock() {
  rm -f "$SELF.lock.ready" "$SELF.lock.waiting"
  exec 9> >(python3 "$HERE/land-lock.py" hold "$LOCK" --ready "$SELF.lock.ready" --waiting "$SELF.lock.waiting" 8>&-)
  LOCK_PID=$!
  await_helper "$SELF.lock.ready" "$SELF.lock.waiting" "$LOCK_PID" || die "cannot take the landing lock $LOCK"
}
release_landing_lock() {
  exec 9>&-
  [[ -n "$LOCK_PID" ]] && await_exit "$LOCK_PID"
  LOCK_PID=""
  rm -f "$SELF.lock.ready" "$SELF.lock.waiting"
}

# The mark that this landing is in its checks before the queue, for whoever watches the queue (the panel):
# `pre-<pid>.checking` is locked for as long as the checks run, `pre-<pid>.info` says which branch, since
# when, and what it is doing now. A landing that died leaves an unlocked mark, which nobody reads.
PRE_MARK=""
PRE_PID=""
checking() { [[ -n "$PRE_MARK" ]] && printf '%s\t%s\t%s\n' "$BRANCH" "$PRE_SINCE" "$1" > "$PRE_MARK.info" 2>/dev/null; return 0; }
end_checking() {
  [[ -n "$PRE_MARK" ]] || return 0
  exec 7>&-
  [[ -n "$PRE_PID" ]] && await_exit "$PRE_PID"
  rm -f "$PRE_MARK.checking" "$PRE_MARK.ready" "$PRE_MARK.info"
  PRE_MARK=""; PRE_PID=""
}

# ---- 1. what is being landed ----------------------------------------------------------------------
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
[[ "$BRANCH" != "$MAIN" && "$BRANCH" != "HEAD" ]] ||
  die "run this from a branch in a worktree, not from '$BRANCH' (the main checkout is shared and never switches branch)"
git diff --quiet && git diff --cached --quiet ||
  die "uncommitted changes to tracked files -- commit them (stage by explicit path) or set them aside first"

git fetch -q origin "$MAIN" || die "could not fetch origin/$MAIN"
COMMITS="$(git rev-list --reverse origin/$MAIN..HEAD)"
[[ -n "$COMMITS" ]] || die "nothing to land: HEAD has no commits that are not on origin/$MAIN"

ALL_REVERTS=1
for c in $COMMITS; do
  msg="$(git log -1 --format=%B "$c")"
  subj="$(git log -1 --format='%h %s' "$c")"
  cls="$(grep -oE "^Change-Class: *($CLASSES)\b" <<<"$msg" | head -1 | sed 's/.*: *//')"
  [[ -n "$cls" ]] || REFUSE_CODE=checks die "$subj -- no 'Change-Class: <$CLASSES>' line. README.md beside land.sh says which, and what the class must prove."
  if [[ "$cls" == VISIBLE ]] && ! grep -qE '^Owner-Sign-Off: *[^ ]' <<<"$msg"; then
    REFUSE_CODE=checks die "$subj -- VISIBLE, but no 'Owner-Sign-Off: <what was approved, where, when>' line. The owner signs a VISIBLE change off before it lands."
  fi
  grep -qE '^This reverts commit [0-9a-f]{7,40}' <<<"$msg" || ALL_REVERTS=0
done
say "landing $(wc -w <<<"$COMMITS") commit(s) from $BRANCH"

# ---- 1c. what would be refused anyway, before the wait --------------------------------------------
# Only the before-the-queue mark is open in this step (fd 7); the landing's locks start in step 2.
HEAD_SHA="$(git rev-parse HEAD)"
mkdir -p "$QUEUE" || die "cannot create the landing queue $QUEUE"
find "$QUEUE" -maxdepth 1 \( -name 'train-*.log' -o -name 'prequeue-*.log' -o -name 'pre-*.info' -o -name 'pre-*.checking' -o -name 'pre-*.ready' \) -mtime +7 -delete 2>/dev/null
PRE_MARK="$QUEUE/pre-$$"
PRE_SINCE="$(date +%s)"
rm -f "$PRE_MARK.ready"
exec 7> >(python3 "$HERE/land-lock.py" hold "$PRE_MARK.checking" --ready "$PRE_MARK.ready")
PRE_PID=$!
# A watcher's mark is not worth refusing a landing for: without it the landing goes on, unseen until it queues.
await_helper "$PRE_MARK.ready" "" "$PRE_PID" || { exec 7>&-; PRE_MARK=""; PRE_PID=""; }
checking "checks"
COMMON_DIR="$(git rev-parse --path-format=absolute --git-common-dir)"
TRAIN_PARENT="$(dirname "$(dirname "$COMMON_DIR")")"
# `git worktree add` and `remove` read every other worktree's files under .git/worktrees/, and git dies on
# one that another process is half-way through writing or deleting ("fatal: failed to read
# .git/worktrees/<name>/commondir"). Landings that start together stack themselves on origin/main at the
# same moment, so they take turns, per repository; each turn is one short git command.
WT_LOCK="$COMMON_DIR/land-worktrees.lock"
wt() { python3 "$HERE/land-lock.py" run --timeout 300 "$WT_LOCK" -- git worktree "$@" 9>&- 8>&- 7>&-; }
PRE_LOG="$QUEUE/prequeue-$$.log"     # what these checks printed; kept for a refusal, deleted when they pass
PRE_DIR=""
drop_prequeue() {
  if [[ -n "$PRE_DIR" ]]; then
    wt remove --force "$PRE_DIR" 2>/dev/null
    rm -rf "$PRE_DIR"
    PRE_DIR=""
  fi
}
trap 'drop_prequeue; end_checking; [[ -n "$SUMMARY_JSON" ]] && rm -f "$SUMMARY_JSON"' EXIT   # finish (step 2) replaces it
REFUSE_WHERE="before the queue"
REFUSE_CULPRIT="yes (this branch alone, before the queue)"
PRE_START=$SECONDS
: > "$PRE_LOG"

# Migration timestamps: against main, the branch itself, and every live queue entry (they land first).
say "checking the timestamps of the migrations this branch adds"
clash="$(python3 "$HERE/land-checks.py" migrations --base origin/$MAIN --head "$HEAD_SHA" --queue "$QUEUE" 2>&1)"
case $? in
  0) ;;
  1)
    while IFS=$'\t' read -r _ ts mine theirs where; do
      [[ -n "$ts" ]] && REFUSE_DETAILS+=("clash $ts: $mine (this branch) and $theirs ($where)")
    done <<<"$clash"
    REFUSE_GATES=(migration-timestamps)
    REFUSE_CODE=migration-clash die "a migration this branch adds shares its timestamp with another (below); two migrations in one slot apply in an order nobody chose, and would turn every train they ride red" ;;
  *) REFUSE_CODE=error die "could not check the migration timestamps: ${clash:0:400}" ;;
esac

# The branch as the train will stack it: a throwaway worktree on origin/main, the same cherry-pick, then the
# reverts guard on that view (it judges a range whose base is an ancestor of its head, which this branch, made
# on an older main, often is not). Not named land-train.*: those are the running train's.
PICKS_PRE="$(git rev-list --reverse --no-merges --right-only --cherry-pick "origin/$MAIN...$HEAD_SHA")"
if [[ -n "$PICKS_PRE" ]]; then
  say "stacking the branch on origin/$MAIN, as the train will, to check it undoes nothing already there"
  { PRE_DIR="$(mktemp -d "$TRAIN_PARENT/land-pre.XXXXXX")" && wt add -q --detach "$PRE_DIR" origin/$MAIN; } ||
    die "cannot create a worktree to stack the branch on origin/$MAIN"
  # shellcheck disable=SC2086 # one word per commit
  if ! git -C "$PRE_DIR" -c core.hooksPath=/dev/null cherry-pick $PICKS_PRE >>"$PRE_LOG" 2>&1; then
    REFUSE_DETAILS+=("conflicting: $(git -C "$PRE_DIR" diff --name-only --diff-filter=U 2>/dev/null | paste -sd' ' | cut -c1-300)")
    git -C "$PRE_DIR" cherry-pick --abort 2>/dev/null
    REFUSE_LOG="$PRE_LOG"
    REFUSE_CODE=conflict die "this branch conflicts with origin/$MAIN -- rebase and resolve it on the branch, then land again"
  fi
  ( cd "$PRE_DIR" && python3 "$REL/check-landing-reverts.py" --base origin/$MAIN --head HEAD ) 2>&1 7>&- | tee -a "$PRE_LOG" 7>&-
  if [[ "${PIPESTATUS[0]}" != 0 ]]; then
    REFUSE_GATES=(landing-reverts)
    REFUSE_LOG="$PRE_LOG"
    REFUSE_CODE=reverts die "stacked on origin/$MAIN, this branch undoes work already on $MAIN, or the check could not decide (above, with the fix)"
  fi
  drop_prequeue
fi

# The quick gates: what the project marks as fast enough to run before the wait (gates.conf, `quick`).
say "running the quick gates ($REL/gates.sh --quick) before joining the queue"
checking "quick gates"
bash "$HERE/gates.sh" --quick 2>&1 7>&- | tee -a "$PRE_LOG" 7>&-
if [[ "${PIPESTATUS[0]}" != 0 ]]; then
  REFUSE_GATES=(quick)
  REFUSE_LOG="$PRE_LOG"
  REFUSE_CODE=quick die "the quick gates are red -- fix on the branch and land again"
fi
[[ "$(git rev-parse HEAD)" == "$HEAD_SHA" ]] || REFUSE_CODE=amended die "the branch changed during those jobs -- land again"
say "checks before the queue passed in $(( SECONDS - PRE_START ))s"
end_checking
rm -f "$PRE_LOG"
REFUSE_WHERE=""
REFUSE_CULPRIT=""

# ---- 2. the queue, and one landing at a time ------------------------------------------------------
mkdir -p "$QUEUE/attempts" 2>/dev/null
find "$QUEUE/attempts" -maxdepth 1 -name '*.json' -mtime +7 -delete 2>/dev/null
ALONE=0
# KIT_CI_RED_APPROVED=1 is the owner's word for this branch in this command, so it carries nobody with it.
[[ "$DRY" == 1 || "$SOLO" == 1 || "$ALL_REVERTS" == 1 || "${KIT_CI_RED_APPROVED:-}" == 1 ]] && ALONE=1
SELF="$QUEUE/$(date +%s%N)-$$"
TRAIN_DIR=""

# The record of what this landing did (see WHAT IT WRITES DOWN, above). Never fails, never prints to stdout.
record() {
  local err
  err="$(python3 "$HERE/land-record.py" "$@" 9>&- 8>&- 2>&1 >/dev/null)" ||
    say "warning: could not write the landing record ($1): ${err:0:300}" >&2
  return 0
}
# set_result ENTRY KIND DETAIL [history options]: the result file, exactly as before, then its history line.
# A red or conflict result names its lead and attempt after the detail (`red <log> <lead> <attempt>`), so the
# session it refuses can say which train; readers of the first two words are unchanged. Its history line
# carries the same summary that session prints (refused_summary_json, below).
set_result() {
  local entry="$1" kind="$2" detail="$3" sj=""
  shift 3
  case "$kind" in
    red|conflict)
      echo "$kind $detail $$ $attempt" > "${entry%.entry}.result"
      sj="$(refused_summary_json "$entry" "$kind" "$detail" "$$" "$attempt")" ;;
    *) echo "$kind $detail" > "${entry%.entry}.result" ;;
  esac
  if [[ -n "$sj" ]]; then
    record history "$QUEUE" "$entry" "$kind" "$@" --summary-file "$sj"
    rm -f "$sj"
  else
    record history "$QUEUE" "$entry" "$kind" "$@"
  fi
}
# What a red-alone or conflicting entry's own land.sh will print, built from the same facts: a JSON file, or
# nothing when it could not be built (the history line is then written without it).
refused_summary_json() {
  local entry="$1" kind="$2" detail="$3" lead="$4" att="$5" sj e_branch e_head
  IFS=$'\t' read -r _ e_branch e_head _ < "$entry" 2>/dev/null || return 0
  sj="$(native "$(mktemp "${TMPDIR:-/tmp}/land-summary.XXXXXX")")" || return 0
  local args=(render --reason "$kind" --branch "$e_branch" --sha "$e_head" --lead "$lead" --attempt "$att"
              --flakes "$QUEUE/flakes.jsonl" --next "$(next_step "$kind")" --json-out "$sj")
  if [[ "$kind" == red ]]; then args+=(--culprit "yes (red alone)" --log "$detail"); fi
  python3 "$HERE/land-summary.py" "${args[@]}" 9>&- 8>&- >/dev/null 2>&1 && echo "$sj" || rm -f "$sj"
}
ATTEMPT_OPEN=""   # the attempt whose record is written and not yet closed
RODE_WITH=""      # the other riders of the last train this landing rode in
EXIT_OUTCOME=""   # how this landing ends when no result file says so: its own history line's outcome
SKIP_FILE="$QUEUE/.skipped-$$"

drop_train_worktree() {
  if [[ -n "$TRAIN_DIR" ]]; then
    wt remove --force "$TRAIN_DIR" 2>/dev/null
    rm -rf "$TRAIN_DIR"
    TRAIN_DIR=""
  fi
}
finish() {
  [[ -n "$ATTEMPT_OPEN" ]] && end_attempt aborted --reason "${EXIT_OUTCOME:-withdrawn}"
  # A result file was written, and its history line, by whoever settled it. Without one, this landing
  # settles itself: refused by its own checks, or gone (a signal) before any result.
  if [[ -f "$SELF.entry" && ! -f "$SELF.result" ]]; then
    if [[ -n "$SUMMARY_JSON" ]]; then
      record history "$QUEUE" "$SELF.entry" "${EXIT_OUTCOME:-withdrawn}" --summary-file "$SUMMARY_JSON"
    else
      record history "$QUEUE" "$SELF.entry" "${EXIT_OUTCOME:-withdrawn}"
    fi
  fi
  [[ -n "$SUMMARY_JSON" ]] && rm -f "$SUMMARY_JSON"
  rm -f "$SKIP_FILE"
  drop_prequeue
  drop_train_worktree
  rm -f "$SELF.entry" "$SELF.result"
  # Let go of both locks, and wait for the helpers to end: Windows does not delete a file that is open.
  exec 9>&- 8>&-
  [[ -n "$LOCK_PID" ]] && await_exit "$LOCK_PID"
  [[ -n "$ALIVE_PID" ]] && await_exit "$ALIVE_PID"
  rm -f "$SELF.alive" "$SELF.alive.ready" "$SELF.lock.ready" "$SELF.lock.waiting"
}
trap finish EXIT
WORKTREE="$(native "$(pwd -P)")"

# Alive first, then the entry: an entry is only ever seen with its landing already marked alive.
exec 8> >(python3 "$HERE/land-lock.py" hold "$SELF.alive" --ready "$SELF.alive.ready")
ALIVE_PID=$!
await_helper "$SELF.alive.ready" "" "$ALIVE_PID" || die "cannot mark this landing alive in the queue $QUEUE"
printf '%s\t%s\t%s\t%s\t%s\n' "$$" "$BRANCH" "$HEAD_SHA" "$ALONE" "$WORKTREE" > "$SELF.entry" ||
  die "cannot write to the landing queue $QUEUE"

take_landing_lock
# Under the lock nobody else runs a train: a record still open is from a lead that died in one.
record abort-open "$QUEUE" "$$"

# Under the lock nobody else can be pushing from one of these: what is here is from a land that died.
drop_stale_train_worktrees() {
  local stale
  for stale in "$TRAIN_PARENT"/land-train.*; do
    [[ -d "$stale" && "$stale" != "$TRAIN_DIR" ]] || continue
    wt remove --force "$stale" 2>/dev/null
    rm -rf "$stale"
  done
}

# ---- 3. never onto a red main ---------------------------------------------------------------------
main_verdict() {  # prints "<conclusion> <run id>" of main's latest COMPLETED, non-cancelled CI run, or "none"
  gh run list --branch "$MAIN" --workflow "$CI_WORKFLOW" --event push --status completed --limit 20 \
    --json conclusion,databaseId \
    --jq '[.[] | select(.conclusion != "cancelled" and .conclusion != "skipped")][0] | if . == null then "none" else "\(.conclusion) \(.databaseId)" end'
}
run_state() {  # "<status> <conclusion> <attempt>" of one run, read by its id: the listing above lags a re-run
  gh run view "$1" --json status,conclusion,attempt --jq '"\(.status) \(.conclusion) \(.attempt)"'
}
RERUNS="$QUEUE/main-ci-reruns"   # "<run id> <attempt it was re-run from> <epoch>", one line per re-run land.sh asked for
RERUN_WAIT="${LAND_RERUN_WAIT:-1200}"
RERUN_POLL="${LAND_RERUN_POLL:-30}"

# Waits, with the landing lock released, until run $1 has completed an attempt after $2; then takes the lock
# again. Bounded by RERUN_WAIT: a re-run that does not finish is a refusal, never an endless wait.
wait_for_rerun() {
  local id="$1" after="$2" deadline=$(( SECONDS + RERUN_WAIT )) status="" conc="" att=""
  say "waiting up to $(( RERUN_WAIT / 60 )) min for main's CI run $id to finish its re-run; the landing lock is released meanwhile"
  release_landing_lock
  while :; do
    read -r status conc att <<<"$(run_state "$id" 2>/dev/null)"
    [[ "$status" == completed && "${att:-0}" =~ ^[0-9]+$ && "$att" -gt "$after" ]] && break
    if (( SECONDS >= deadline )); then
      REFUSE_DETAILS+=("main CI run $id: its re-run did not finish within $(( RERUN_WAIT / 60 )) min (gh run view $id)")
      refuse_main_red "main's CI run $id is red and its re-run did not finish in time -- land again once it has"
    fi
    sleep "$RERUN_POLL"
  done
  say "main's CI run $id finished its re-run: $conc; taking the landing lock again"
  take_landing_lock
  act_on_result
  [[ "$(git rev-parse HEAD)" == "$HEAD_SHA" ]] || {
    EXIT_OUTCOME=amended
    REFUSE_CODE=amended die "the branch changed while it waited -- what was checked is not what is here now; land again"
  }
}

# Returns when the train may run on main's CI state; refuses otherwise. A red that is only the network is re-run
# once and waited for (WHAT IT DOES, step 3).
refuse_main_red() {
  EXIT_OUTCOME=main-red
  REFUSE_LEAD="$$"
  REFUSE_ATTEMPT="$attempt"
  REFUSE_CODE=main-red die "$1"
}
main_ci_gate() {
  local v verdict run_id status conc att rec_att jobs jid name why all_net net refuse
  [[ "$MAIN_CI" == on ]] || return 0   # "land_main_ci": false -- there is no hosted CI to ask
  while :; do
    v="$(main_verdict)" || die "could not read main's CI state from GitHub, so it is not known to be green"
    read -r verdict run_id <<<"$v"
    [[ -n "$verdict" ]] || die "could not read main's CI state from GitHub, so it is not known to be green"
    [[ "$verdict" == success || "$verdict" == none ]] && return 0
    if [[ "${KIT_CI_RED_APPROVED:-}" == 1 ]]; then
      say "main's latest CI run is '$verdict'; landing anyway on the user's KIT_CI_RED_APPROVED=1"
      return 0
    elif [[ "$ALL_REVERTS" == 1 ]]; then
      say "main's latest CI run is '$verdict'; landing because every commit is a revert"
      return 0
    fi
    refuse="main's latest completed CI run is '$verdict'. Revert the change that broke it first (git revert <sha>, land that), then land this. Check: gh run list --branch $MAIN --workflow $CI_WORKFLOW"
    REFUSE_DETAILS=()
    [[ -n "$run_id" ]] || refuse_main_red "$refuse"
    REFUSE_DETAILS+=("main CI run: gh run view $run_id")
    read -r status conc att <<<"$(run_state "$run_id" 2>/dev/null)"
    [[ -n "$status" ]] || refuse_main_red "$refuse"
    if [[ "$status" == completed && "$conc" == success ]]; then
      say "the completed-runs listing still says main's CI run $run_id is '$verdict'; read by its id, it is green now (re-run)"
      return 0
    fi
    [[ "$att" =~ ^[0-9]+$ ]] || att=1
    rec_att="$(awk -v id="$run_id" '$1 == id { a = $2 } END { print a }' "$RERUNS" 2>/dev/null)"
    if [[ "$status" != completed ]]; then
      # Being re-run now, by land.sh or by hand: wait for the attempt under way.
      wait_for_rerun "$run_id" "$(( att - 1 ))"
      continue
    fi
    if [[ -n "$rec_att" ]]; then
      # land.sh re-ran it before: wait if that re-run has not shown up yet, and never re-run it again.
      if [[ "$att" -le "$rec_att" ]]; then wait_for_rerun "$run_id" "$rec_att"; continue; fi
      REFUSE_DETAILS+=("it was re-run once for a network failure (from attempt $rec_att) and is still '$conc' (attempt $att)")
      refuse_main_red "$refuse"
    fi
    # Completed, red, never re-run by land.sh: is every failed job only the network?
    all_net=1
    net=()
    jobs="$(gh run view "$run_id" --json jobs --jq '.jobs[] | select(.conclusion == "failure" or .conclusion == "timed_out") | "\(.databaseId)\t\(.name)"' 2>/dev/null)"
    [[ -n "$jobs" ]] || { all_net=0; REFUSE_DETAILS+=("its failed jobs could not be listed"); }
    while IFS=$'\t' read -r jid name; do
      [[ -n "$jid" ]] || continue
      why="$(gh run view --job "$jid" --log-failed 2>/dev/null | python3 "$HERE/land-checks.py" ci-transient 9>&- 8>&-)" || all_net=0
      REFUSE_DETAILS+=("CI job '$name': ${why:-its log could not be read}")
      net+=("$name: ${why#transient: }")
    done <<<"$jobs"
    [[ "$all_net" == 1 ]] || refuse_main_red "$refuse"
    echo "$run_id $att $(date +%s)" >> "$RERUNS"
    say "main's CI run $run_id is red only from the network ($(IFS=';'; echo "${net[*]}")); re-running its failed jobs once: gh run rerun $run_id --failed"
    gh run rerun "$run_id" --failed 9>&- 8>&- || refuse_main_red "$refuse (its re-run could not be started)"
    wait_for_rerun "$run_id" "$att"
  done
}

# A result written by a lock holder, for this branch. Returns only when there is nothing to act on.
act_on_result() {
  [[ -f "$SELF.result" ]] || return 0
  local kind detail r_lead r_attempt
  read -r kind detail r_lead r_attempt < "$SELF.result"
  REFUSE_LEAD="$r_lead"
  REFUSE_ATTEMPT="$r_attempt"
  case "$kind" in
    landed)
      [[ "$(git rev-parse HEAD)" == "$HEAD_SHA" ]] ||
        REFUSE_CODE=amended die "${HEAD_SHA:0:8} landed in ${detail:0:8}, but this branch has since changed, and that change is NOT on $MAIN -- land again"
      # Moved, not rebased: every commit here is on main already.
      git fetch -q origin "$MAIN" || say "landed, but could not fetch origin/$MAIN to move this branch"
      git reset -q --keep origin/$MAIN || say "landed; this branch could not move onto $MAIN, so it stays where it was"
      say "landed on $MAIN in ${detail:0:8}. CI on $MAIN runs as detection after the fact:"
      echo "    gh run list --branch $MAIN --workflow $CI_WORKFLOW --commit $detail"
      echo "    Clean up: git worktree remove <this worktree>, and delete the branch."
      exit 0 ;;
    red)
      [[ -f "$detail" ]] && tail -n 40 "$detail" >&2
      REFUSE_CULPRIT="yes (red alone)"
      REFUSE_LOG="$detail"
      REFUSE_CODE=red die "the local gates are red on this branch alone (log: $detail) -- fix on the branch and land again" ;;
    conflict) REFUSE_CODE=conflict die "this branch conflicts with origin/$MAIN ($detail) -- rebase and resolve it on the branch, then land again" ;;
    *) die "unreadable result for this landing: $kind $detail" ;;
  esac
}

read_entry() { IFS=$'\t' read -r ENTRY_PID ENTRY_BRANCH ENTRY_HEAD ENTRY_ALONE ENTRY_WORKTREE < "$1"; }
entry_is_current() { [[ "$(git rev-parse -q --verify "refs/heads/$ENTRY_BRANCH" 2>/dev/null)" == "$ENTRY_HEAD" ]]; }

# Prints the waiting entries that may share a train with this one, oldest first, this one among them.
# Plain, it removes a dead session's entry (writing it down as withdrawn) and lists in $SKIP_FILE the entries
# it passes over; `train_candidates look` lists the same entries and changes nothing, for the record.
train_candidates() {
  local entry mode="${1:-}" alive
  [[ -z "$mode" ]] && : > "$SKIP_FILE" 2>/dev/null
  # Which landings are alive: each holds the lock on its own .alive file for as long as it runs.
  alive="$(python3 "$HERE/land-lock.py" held "$QUEUE"/*.alive 9>&- 8>&-)"
  for entry in "$QUEUE"/*.entry; do
    [[ -f "$entry" ]] || continue
    read_entry "$entry" || continue
    [[ -f "${entry%.entry}.result" ]] && continue
    # Not the process number in the entry: after a restart that number can be anything, and a dead
    # session's branch must not land because something unrelated now holds it. The lock cannot be faked.
    if [[ "${entry%.entry}" != "$SELF" ]] && ! grep -qxF -- "${entry%.entry}.alive" <<<"$alive"; then
      [[ -z "$mode" ]] || continue
      record history "$QUEUE" "$entry" withdrawn
      rm -f "$entry" "${entry%.entry}.result" "${entry%.entry}.alive" "${entry%.entry}.alive.ready"
      continue
    fi
    if [[ "${entry%.entry}" != "$SELF" ]]; then
      if [[ "$ENTRY_ALONE" == 1 ]]; then
        [[ -z "$mode" ]] && echo "alone=$entry" >> "$SKIP_FILE" 2>/dev/null
        continue
      fi
      if ! entry_is_current; then
        [[ -z "$mode" ]] && echo "amended=$entry" >> "$SKIP_FILE" 2>/dev/null
        continue
      fi
    fi
    echo "$entry"
  done | LC_ALL=C sort
}

# How many of the oldest waiting branches are still under suspicion from a red train, and so how many the
# next train may carry. A record this old is from a queue that drained or a land that died.
HALVING="$QUEUE/halving"
find "$QUEUE" -maxdepth 1 -name halving -mmin +720 -delete 2>/dev/null
halving_count() {
  local n=0
  [[ -f "$HALVING" ]] && read -r n < "$HALVING"
  [[ "$n" =~ ^[0-9]+$ ]] || n=0
  echo "$n"
}
read_suspects() {
  SUSPECTS="$(halving_count)"
  if [[ "$SUSPECTS" -gt 0 ]]; then LIMIT=$(( (SUSPECTS + 1) / 2 )); else LIMIT="$TRAIN_CAP"; fi
}
# WHICH branches are suspected. The halving file holds only a count; the suspects are the oldest that many of
# the train candidates (train_candidates: this lock holder among them, in queue order). That is what the count
# has always meant -- a red train of N writes N, its riders being the oldest candidates, and a green half
# subtracts what it landed -- written out here so the record names the branches the count stands for.
# suspect_entries COUNT CANDIDATES
suspect_entries() { [[ "$1" -gt 0 ]] && awk -v n="$1" 'NF && ++i <= n' <<<"$2"; return 0; }
write_suspects() {
  if [[ "$1" -gt 0 ]]; then echo "$1" > "$HALVING"; else rm -f "$HALVING"; fi
}

# The rider of a red train to run alone first: entry, head, branch, why. Kept until that run has a verdict,
# so a lock holder that dies under it, or origin/main moving, leaves the next one to run it alone again.
BLAME="$QUEUE/blame"
find "$QUEUE" -maxdepth 1 -name blame -mmin +720 -delete 2>/dev/null
declare -A PICKS=()
# Reads the red train's log against what each rider changes; writes $BLAME, or removes it when no rider
# stands out. Never decides a result: only which train runs next.
blame_train() {
  local riders="" entry path out kind b_entry b_branch why
  for entry in "${TRAIN[@]}"; do
    read_entry "$entry" || continue
    while IFS= read -r path; do
      [[ -n "$path" ]] && riders+="$entry"$'\t'"$ENTRY_BRANCH"$'\t'"$path"$'\n'
    done < <(git diff-tree -r --name-only --no-commit-id --stdin <<<"${PICKS[$entry]}" | LC_ALL=C sort -u)
  done
  out="$(printf '%s' "$riders" | python3 "$HERE/land-blame.py" --log "$LOG" --tree "$TRAIN_DIR" 9>&- 8>&- 2>&1)"
  IFS=$'\t' read -r kind b_entry b_branch why <<<"$out"
  if [[ "$kind" == BLAME && -f "$b_entry" ]] && read_entry "$b_entry"; then
    printf '%s\t%s\t%s\t%s\n' "$b_entry" "$ENTRY_HEAD" "$b_branch" "$why" > "$BLAME"
    say "blame: $why; running $b_branch alone first" | tee -a "$LOG"
    return 0
  fi
  rm -f "$BLAME"
  if [[ "$kind" == NONE ]]; then why="$b_entry"; else why="the blame helper gave no answer: ${out:0:200}"; fi
  say "blame: $why; halving" | tee -a "$LOG"
  return 1
}

# The attempt record, written when the train's riders are fixed, before its gates start.
start_attempt() {
  local kind entry args
  if [[ "$DRY" == 1 ]]; then kind=dry-run
  elif [[ "$SOLO" == 1 ]]; then kind=solo
  elif [[ "$ALL_REVERTS" == 1 ]]; then kind=revert
  elif [[ "$ALONE" == 1 ]]; then kind=approved   # KIT_CI_RED_APPROVED=1: alone, and none of the above
  elif [[ "$BLAME_RUN" == 1 ]]; then kind=blame
  elif [[ "$SUSPECTS" -gt 0 ]]; then kind=halving
  else kind=full
  fi
  args=(start "$QUEUE" "$$" "$attempt" "$LOG" "$kind" "$LIMIT" "$SUSPECTS")
  [[ "$BLAME_RUN" == 1 ]] && args+=(--blame "$B_BRANCH" "$B_WHY")
  for entry in "${TRAIN[@]}"; do args+=(--rider "$entry"); done
  while IFS= read -r entry; do [[ -n "$entry" ]] && args+=(--suspect "$entry"); done \
    <<<"$(suspect_entries "$SUSPECTS" "$ALL_CANDIDATES")"
  for entry in "${SKIPS[@]}"; do args+=(--skip "$entry"); done
  record "${args[@]}"
  ATTEMPT_OPEN="$attempt"
}
# end_attempt OUTCOME [--reason R] [--main-sha SHA] [--log PATH] [--landed ENTRY]... [--refused REASON=ENTRY]...
# Closes the record, naming who is still suspected by the same rule as at its start.
end_attempt() {
  local args=(end "$QUEUE" "$$" "$attempt" "$@") entry
  ATTEMPT_OPEN=""
  while IFS= read -r entry; do [[ -n "$entry" ]] && args+=(--suspect-after "$entry"); done \
    <<<"$(suspect_entries "$(halving_count)" "$(train_candidates look)")"
  record "${args[@]}"
}

for attempt in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  act_on_result
  read_suspects
  [[ "$(git rev-parse HEAD)" == "$HEAD_SHA" ]] || {
    EXIT_OUTCOME=amended
    REFUSE_LEAD="$$"
    REFUSE_ATTEMPT="$attempt"
    REFUSE_CODE=amended die "the branch changed while it waited for the lock -- what was checked is not what is here now; land again"
  }

  main_ci_gate

  # ---- 4. stack the train and run the gates once ---------------------------------------------------
  git fetch -q origin "$MAIN" || die "could not fetch origin/$MAIN"
  BASE="$(git rev-parse origin/$MAIN)"
  drop_train_worktree
  drop_stale_train_worktrees
  TRAIN_DIR="$(mktemp -d "$TRAIN_PARENT/land-train.XXXXXX")" || die "cannot create the train's worktree"
  wt add -q --detach "$TRAIN_DIR" "$BASE" || die "cannot create the train's worktree"

  BLAME_RUN=0
  SKIPS=()
  if [[ "$ALONE" == 1 ]]; then
    CANDIDATES="$SELF.entry"
    ALL_CANDIDATES="$(train_candidates look)"
  else
    CANDIDATES="$(train_candidates)"
    ALL_CANDIDATES="$CANDIDATES"
    [[ -f "$SKIP_FILE" ]] && mapfile -t SKIPS < "$SKIP_FILE"
    if [[ -f "$BLAME" ]]; then
      IFS=$'\t' read -r B_ENTRY B_HEAD B_BRANCH B_WHY < "$BLAME"
      if grep -qxF -- "$B_ENTRY" <<<"$CANDIDATES" && read_entry "$B_ENTRY" && [[ "$ENTRY_HEAD" == "$B_HEAD" ]]; then
        while IFS= read -r entry; do
          [[ -n "$entry" && "$entry" != "$B_ENTRY" ]] && SKIPS+=("blame-alone-first=$entry")
        done <<<"$CANDIDATES"
        CANDIDATES="$B_ENTRY"
        BLAME_RUN=1
        say "blame: $B_BRANCH runs alone first ($B_WHY)"
      else
        rm -f "$BLAME"
      fi
    fi
  fi
  TRAIN=()
  while IFS= read -r entry; do
    [[ -n "$entry" ]] || continue
    # Past the limit nothing more rides; the loop only writes down who waits for a later train.
    if [[ "${#TRAIN[@]}" -ge "$LIMIT" ]]; then SKIPS+=("over-limit=$entry"); continue; fi
    read_entry "$entry" || continue
    # --cherry-pick: a commit already on main by patch is not landed twice, which is where a lock holder
    # that died between its push and its results leaves the branches it carried.
    picks="$(git rev-list --reverse --no-merges --right-only --cherry-pick "$BASE...$ENTRY_HEAD")"
    PICKS[$entry]="$picks"
    if [[ -z "$picks" ]]; then
      set_result "$entry" landed "$BASE" --lead "$$" --attempt "$attempt" --main-sha "$BASE"
      SKIPS+=("already-on-main=$entry")
      continue
    fi
    # shellcheck disable=SC2086 # one word per commit
    if git -C "$TRAIN_DIR" -c core.hooksPath=/dev/null cherry-pick $picks >/dev/null 2>&1; then
      TRAIN+=("$entry")
      say "in this train: $ENTRY_BRANCH"
    else
      git -C "$TRAIN_DIR" cherry-pick --abort 2>/dev/null
      if [[ "${#TRAIN[@]}" == 0 ]]; then
        set_result "$entry" conflict "${BASE:0:8}" --lead "$$" --attempt "$attempt" --main-sha "$BASE"
        SKIPS+=("conflict-with-main=$entry")
      else
        say "left for a later train, it conflicts with this one: $ENTRY_BRANCH"
        SKIPS+=("conflict-with-stack=$entry")
      fi
    fi
  done <<<"$CANDIDATES"

  if [[ "${#TRAIN[@]}" == 0 ]]; then
    [[ "$BLAME_RUN" == 1 ]] && rm -f "$BLAME"
    continue
  fi

  # Whom this landing last rode with, for its own refusal summary should it give up.
  if [[ " ${TRAIN[*]} " == *" $SELF.entry "* ]]; then
    RODE_WITH=""
    for entry in "${TRAIN[@]}"; do
      [[ "$entry" != "$SELF.entry" ]] && read_entry "$entry" && RODE_WITH+="${RODE_WITH:+, }$ENTRY_BRANCH"
    done
  fi

  LOG="$QUEUE/train-$$-$attempt.log"
  start_attempt
  GREEN=1
  ( cd "$TRAIN_DIR" && python3 "$REL/check-landing-reverts.py" --base origin/$MAIN --head HEAD ) 9>&- 8>&- 2>&1 | tee "$LOG" 9>&- 8>&-
  if [[ "${PIPESTATUS[0]}" != 0 ]]; then
    say "the stack undoes work that is already on $MAIN (listed above, with the fix)"
    GREEN=0
  fi
  if [[ "$GREEN" == 1 ]]; then
    say "running $REL/gates.sh on ${#TRAIN[@]} branch(es) (log: $LOG)"
    # 9>&- 8>&-: the gates do not inherit the landing lock. `dotnet build` starts a compiler server that outlives
    # this script; holding fd 9, it would keep the lock and the next landing would wait on "another session
    # is landing" with nobody landing, until someone shut the server down.
    ( cd "$TRAIN_DIR" && bash "$REL/gates.sh" ) 9>&- 8>&- 2>&1 | tee -a "$LOG" 9>&- 8>&-
    [[ "${PIPESTATUS[0]}" == 0 ]] || GREEN=0
    # The tests the gates saw fail and then pass on one rerun, for the summaries' "known flaky" (green or red).
    record flakes "$QUEUE" "$LOG" "$$" "$attempt"
  fi

  if [[ "$GREEN" == 0 ]]; then
    if [[ "${#TRAIN[@]}" == 1 ]]; then
      set_result "${TRAIN[0]}" red "$LOG" --lead "$$" --attempt "$attempt" --log "$LOG"
      write_suspects 0
      if [[ "$BLAME_RUN" == 1 ]]; then
        say "blame: $B_BRANCH is red alone, so it is refused; the rest go on"
        rm -f "$BLAME"
      fi
      end_attempt red --log "$LOG" --refused "red=${TRAIN[0]}"
    else
      write_suspects "${#TRAIN[@]}"
      blame_train ||
        say "the train of ${#TRAIN[@]} is red; running the first $(( (${#TRAIN[@]} + 1) / 2 )) to find which"
      end_attempt red
    fi
    continue
  fi

  git fetch -q origin "$MAIN" || die "could not fetch origin/$MAIN"
  if [[ "$(git rev-parse origin/$MAIN)" != "$BASE" ]]; then
    say "origin/$MAIN moved while the gates ran; stacking and running them again"
    end_attempt aborted --reason main-moved
    continue
  fi

  # What was gated must still be what each session means to land. Its branch moved under the gates, so
  # those gates proved something it no longer wants: run again without it.
  CHANGED=0
  for entry in "${TRAIN[@]}"; do
    read_entry "$entry" && entry_is_current && continue
    say "changed while the gates ran, so it leaves this train: $ENTRY_BRANCH"
    CHANGED=1
  done
  [[ "$CHANGED" == 0 ]] || { end_attempt aborted --reason rider-changed; continue; }

  # ---- 5. push -----------------------------------------------------------------------------------
  TIP="$(git -C "$TRAIN_DIR" rev-parse HEAD)"
  if [[ "$DRY" == 1 ]]; then
    say "dry run: gates green; would push ${TIP:0:8} to $MAIN"
    end_attempt green --reason dry-run
    EXIT_OUTCOME=dry-run
    exit 0
  fi
  git -C "$TRAIN_DIR" push -q origin "HEAD:refs/heads/$MAIN" || {
    say "the push was refused (not a fast-forward?); stacking again"
    end_attempt conflict --reason push-refused
    continue
  }
  LANDED=()
  for entry in "${TRAIN[@]}"; do
    set_result "$entry" landed "$TIP" --lead "$$" --attempt "$attempt" --main-sha "$TIP"
    LANDED+=(--landed "$entry")
  done
  rm -f "$LOG"
  [[ "$BLAME_RUN" == 1 ]] && say "blame: $B_BRANCH was green alone and landed; halving the rest"
  [[ "$BLAME_RUN" == 1 ]] && rm -f "$BLAME"
  LEFT=$(( SUSPECTS - ${#TRAIN[@]} ))
  [[ "$LEFT" -gt 0 ]] || LEFT=0
  write_suspects "$LEFT"
  end_attempt green --main-sha "$TIP" "${LANDED[@]}"
done

act_on_result
EXIT_OUTCOME=gave-up
REFUSE_LEAD="$$"
REFUSE_ATTEMPT="$attempt"
[[ -n "$RODE_WITH" ]] && REFUSE_CULPRIT="no (rode with: $RODE_WITH)"
REFUSE_CODE=gave-up die "20 trains ran under this landing without settling it -- land again when it is quiet"
