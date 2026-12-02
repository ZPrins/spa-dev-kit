#!/usr/bin/env bash
#
# Self-test of land.sh's landing train, on throwaway git repositories. Nothing here touches this repository,
# GitHub or a real gate: each case builds a bare `origin`, gives it the land.sh beside this file, and stubs what
# land.sh calls (gates.sh, the reverts check, `gh`).
#
# It may run inside a landing's own gates, on a host that is running other gates, so nothing here may depend on
# how fast anything runs: a gate that must still be running is held by a file, not by a sleep.
#
# The stub gate is red when the tree holds a file named `bad`, and counts its full runs, because the number
# of runs is what the train exists to reduce. It is also red when the tree holds a `fail-*` file, and then
# prints that file -- a failing test as `dotnet test` prints it -- and a gates summary naming the db
# job, so the blame cases (land-blame.py) read the output they will read for real.
#
# The record cases read what land.sh writes down (land-record.py): one attempt record per train, held against
# the riders and suspects halving and blame really used, and one history line per settled entry, held against
# what that entry's own land.sh read from its result file.
#
#   bash scripts/landing/check-land-train.sh

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=land-env.sh
. "$HERE/land-env.sh"       # python3 and `native` paths, the same on Linux and in Git Bash on Windows
HERE="$(native "$HERE")"
LAND_LOCK_PY="$HERE/land-lock.py"
LAND_ENV="$HERE/land-env.sh"
LAND_SH="${LAND_SH_UNDER_TEST:-$HERE/land.sh}"
LAND_BLAME="${LAND_BLAME_UNDER_TEST:-$HERE/land-blame.py}"
LAND_RECORD="${LAND_RECORD_UNDER_TEST:-$HERE/land-record.py}"
LAND_CHECKS="$HERE/land-checks.py"
LAND_SUMMARY="$HERE/land-summary.py"
LANDING_REVERTS="$HERE/check-landing-reverts.py"
# This may run inside land.sh's own gates. The owner's prefix on that land is for that land, not for these.
unset KIT_CI_RED_APPROVED LAND_LOCK LAND_QUEUE
WORK="$(native "$(mktemp -d)")"
FAILS=0
PIDS=()

cleanup() {
  for pid in "${PIDS[@]:-}"; do [[ -n "$pid" ]] && kill "$pid" 2>/dev/null; done
  # LAND_TEST_SHOW_LOGS=1: what the first failing landings printed, for a run nobody can look into (CI).
  if [[ "${LAND_TEST_SHOW_LOGS:-}" == 1 && "$FAILS" -gt 0 ]]; then
    local shown=0 log
    for log in "$WORK"/*/*.log; do
      [[ -f "$log" ]] && grep -q 'REFUSED' "$log" || continue
      echo "---- $log"; sed 's/\x1b\[[0-9;]*m//g' "$log" | tail -n 25
      shown=$((shown + 1)); [[ "$shown" -ge 4 ]] && break
    done
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

ok()   { echo "ok    $1"; }
fail() { echo "FAIL  $1"; FAILS=$((FAILS + 1)); }
expect_eq() { if [[ "$2" == "$3" ]]; then ok "$1"; else fail "$1 (expected '$3', got '$2')"; fi; }

# A fresh repository with a worktree per branch. $CASE is this case's directory.
new_case() {
  CASE="$WORK/$1"
  mkdir -p "$CASE/bin"
  git init -q --bare -b main "$CASE/origin.git"
  git clone -q "$CASE/origin.git" "$CASE/main" 2>/dev/null
  (
    cd "$CASE/main" || exit 1
    git config user.email t@example.invalid
    git config user.name t
    git checkout -q -b main 2>/dev/null
    mkdir -p scripts/landing
    cp "$LAND_SH" scripts/landing/land.sh
    cp "$LAND_BLAME" scripts/landing/land-blame.py
    cp "$LAND_RECORD" scripts/landing/land-record.py
    cp "$LAND_CHECKS" scripts/landing/land-checks.py
    cp "$LAND_SUMMARY" scripts/landing/land-summary.py
    cp "$LAND_LOCK_PY" scripts/landing/land-lock.py
    cp "$LAND_ENV" scripts/landing/land-env.sh
    cp "$HERE/.gitattributes" scripts/landing/.gitattributes     # LF for the scripts, whatever core.autocrlf says
    # The gates the stub declares, and the paths blame reads as each one's area.
    printf 'backend | full | Backend/,Testing/Backend/ | true\ndb | full | Backend/,Testing/Backend/ | true\nfrontend | full | Frontend/ | true\n' > scripts/landing/gates.conf
    mkdir -p Backend/Migrations
    printf 'class Base {}\n' > Backend/Migrations/20260101000000_Base.cs
    mkdir -p Testing/Backend
    for cls in BTests ETests XTests NobodyTests; do
      printf 'namespace Backend.Tests;\n\npublic class %s\n{\n}\n' "$cls" > "Testing/Backend/$cls.cs"
    done
    cat > scripts/landing/gates.sh <<'EOF'
#!/usr/bin/env bash
case "${1:-}" in
  --quick)
    [[ -f "$PRECHECK_RED" ]] && { echo "stub quick gates red"; exit 1; }
    exit 0 ;;
esac
echo run >> "$GATE_RUNS"
compgen -G 'flake-*' >/dev/null && cat flake-*
ls >> "$GATE_RUNS.trees"
echo --- >> "$GATE_RUNS.trees"
echo "$(git log --reverse --format=%s origin/main..HEAD)" >> "$GATE_RUNS.carried"
echo --- >> "$GATE_RUNS.carried"
while [[ -f "$GATE_HOLD" ]]; do sleep 0.05; done
[[ -f "$FLAKE_ONCE" ]] && { cat "$FLAKE_ONCE"; rm -f "$FLAKE_ONCE"; echo "stub gate red: a flake"; exit 1; }
[[ -f bad ]] && { echo "stub gate red: bad"; exit 1; }
if compgen -G 'fail-*' >/dev/null; then
  cat fail-*
  printf '\n\033[1m[gates] summary\033[0m\n  db         FAIL (1s)\n'
  exit 1
fi
exit 0
EOF
    cat > scripts/landing/check-landing-reverts.py <<'EOF'
import os, sys
# `undoes`: refused wherever it is checked; `undoes-in-train`: only in the train's worktree, as when main
# moves between a branch's check before the queue and its train.
in_train = os.path.basename(os.getcwd()).startswith("land-train.")
if os.path.exists("undoes") or (in_train and os.path.exists("undoes-in-train")):
    print("stub: this undoes a change already on main")
    sys.exit(1)
EOF
    echo base > base.txt
    git add -A
    git commit -q -m "base"
    git push -q origin main
  )
  # `gh`, as land.sh calls it. The listing prints $MAIN_VERDICT ("success", or "failure <run id>": land.sh asks
  # for "<conclusion> <id>"). A run read by its id prints $GH_STUB/state ("<status> <conclusion> <attempt>")
  # -- after a re-run, `in_progress` for as many reads as $GH_STUB/polls-left says, then $GH_STUB/state-final;
  # its jobs $GH_STUB/jobs ("<job id>\t<name>" lines), a job's failed log $GH_STUB/job-<id>.log. A re-run is
  # written to $GH_STUB/reruns-called. The listing never changes by itself: GitHub's lags a re-run.
  cat > "$CASE/bin/gh" <<'EOF'
#!/usr/bin/env bash
case "$1 $2" in
  "run list") cat "$MAIN_VERDICT" ;;
  "run view")
    if [[ "$3" == --job ]]; then cat "$GH_STUB/job-$4.log" 2>/dev/null; exit 0; fi
    case "$*" in
      *status,conclusion,attempt*)
        n="$(cat "$GH_STUB/polls-left" 2>/dev/null || echo 0)"
        if [[ "$n" -gt 0 ]]; then
          echo $(( n - 1 )) > "$GH_STUB/polls-left"
          [[ "$n" == 1 ]] && cp "$GH_STUB/state-final" "$GH_STUB/state"
          echo "in_progress null $(cat "$GH_STUB/rerun-attempt")"
        else
          cat "$GH_STUB/state" 2>/dev/null
        fi ;;
      *jobs*) cat "$GH_STUB/jobs" 2>/dev/null ;;
    esac ;;
  "run rerun")
    echo "$3 $4" >> "$GH_STUB/reruns-called"
    [[ -f "$GH_STUB/state-final" ]] && echo 2 > "$GH_STUB/polls-left" ;;
esac
EOF
  chmod +x "$CASE/bin/gh"
  mkdir -p "$CASE/gh"
  export GH_STUB="$CASE/gh"
  export LAND_RERUN_POLL=0.05
  echo success > "$CASE/verdict"
  : > "$CASE/gate-runs"
  # The stand-in `gh` comes first. In its POSIX spelling: bash would read the colon of C:/ as the end of the entry.
  export PATH="$(posix "$CASE/bin"):$ORIGINAL_PATH"
  export MAIN_VERDICT="$CASE/verdict"
  export GATE_RUNS="$CASE/gate-runs"
  export GATE_HOLD="$CASE/gate-hold"
  export FLAKE_ONCE="$CASE/flake-once"
  export PRECHECK_RED="$CASE/precheck-red"
  export LAND_LOCK="$CASE/lock"
  export LAND_QUEUE="$CASE/queue"
}

# new_branch NAME FILE [CLASS]: a worktree on a branch adding FILE, one commit.
new_branch() {
  local name="$1" file="$2" class="${3:-REFACTOR}"
  git -C "$CASE/main" worktree add -q -b "$name" "$CASE/wt-$name" origin/main
  (
    cd "$CASE/wt-$name" || exit 1
    git config user.email t@example.invalid
    git config user.name t
    echo "$name" > "$file"
    git add "$file"
    git commit -q -m "$name

Change-Class: $class"
  )
}

# change_in NAME PATH: NAME's commit also changes PATH (a line appended), as one commit still.
change_in() {
  ( cd "$CASE/wt-$1" || exit 1
    mkdir -p "$(dirname "$2")"
    echo "// $1" >> "$2"
    git add "$2"
    git commit -q --amend --no-edit )
}

# fails_in NAME CLASS: NAME's commit makes the stub gate red, printing a failing test of CLASS the way the
# sharded db lane does: in colour, behind its shard prefix.
fails_in() {
  ( cd "$CASE/wt-$1" || exit 1
    printf '[shard 2] \033[31m  Failed Backend.Tests.%s.It_holds(skip: 0, filtered: True) [12 ms]\033[0m\n' "$2" > "fail-$1"
    git add "fail-$1"
    git commit -q --amend --no-edit )
}

# The branches the Nth gate run carried on top of main, in the train's order.
run_carried() {
  awk -v n="$1" '/^---$/ { r++; next } r == n - 1 && NF { printf "%s ", $0 }' "$GATE_RUNS.carried" | sed 's/ $//'
}

# queue_in_order NAME...: each lands in turn, queued one at a time behind a held lock, so the order is
# fixed; then the lock goes and $codes holds their exit codes, in that order.
queue_in_order() {
  TRAIN=()
  local n=0 b
  hold_lock
  for b in "$@"; do
    land "$b"; TRAIN+=("$LAST_PID")
    n=$((n + 1))
    wait_queued "$n"
  done
  release_lock
  codes=""
  for pid in "${TRAIN[@]}"; do codes+="$(result_of "$pid")"; done
}

# exit_code_to FILE: the last command's exit code, written whole. A reader waits for FILE to exist, so it must
# never see it empty: `echo $? > FILE` creates it before writing, and a reader on a busy runner read '' between
# the two.
exit_code_to() { local rc=$?; echo "$rc" > "$1.tmp" && mv -f "$1.tmp" "$1"; }

# land NAME [ARGS]: starts land.sh in NAME's worktree, in the background, logging to $CASE/NAME.log.
land() {
  local name="$1"; shift
  (
    cd "$CASE/wt-$name" || exit 1
    bash scripts/landing/land.sh "$@" &
    echo "$!" > "$CASE/pid.$name"      # land.sh's own process, for the case that kills it
    wait "$!"
    exit_code_to "$CASE/rc.$BASHPID"
  ) > "$CASE/$name.log" 2>&1 &
  LAST_PID=$!
  PIDS+=("$LAST_PID")
}

# Runs under the landing lock, inside other gates, so nothing here may wait without a limit.
wait_for() {
  local tries=0
  until eval "$1"; do
    sleep 0.05
    tries=$((tries + 1))
    [[ "$tries" -gt 2400 ]] && return 1
  done
  return 0
}

# Read from a file because a `$(...)` is a subshell, which cannot wait for its sibling.
result_of() {
  wait_for "[[ -f '$CASE/rc.$1' ]]" || { echo "timeout"; return; }
  cat "$CASE/rc.$1"
}

# The landing lock, held as land.sh holds it: by land-lock.py, for as long as a pipe stays open.
hold_lock() {
  rm -f "$CASE/release" "$CASE/held"
  (exec 8> >(python3 "$LAND_LOCK_PY" hold "$LAND_LOCK" --ready "$CASE/held"); while [[ ! -f "$CASE/release" ]]; do sleep 0.05; done) &
  HOLDER=$!
  PIDS+=("$HOLDER")
  wait_for '[[ -f "$CASE/held" ]]'
}
release_lock() { touch "$CASE/release"; wait "$HOLDER" 2>/dev/null; }

# wait_queued N: until N entries are queued. Every caller holds the lock, so a landing that has exited by then
# never queued: that is the failure, said at once with the landing's own reason, not after the 120 s limit.
wait_queued() {
  local want="$1" tries=0 gone
  while [[ "$(entries)" -lt "$want" ]]; do
    gone="$(compgen -G "$CASE/rc.*" | grep -v '\.tmp$')"
    if [[ -n "$gone" || "$tries" -gt 2400 ]]; then
      echo "FAIL  only $(entries) of $want queued$([[ -n "$gone" ]] && echo ': a landing exited before it queued')"
      for log in "$CASE"/*.log; do
        grep -q '^\[land\] REFUSED' "$log" && sed 's/\x1b\[[0-9;]*m//g; s/^/        /' "$log" | grep -E 'REFUSED|fatal|error' | head -4
      done
      FAILS=$((FAILS + 1))
      return 1
    fi
    sleep 0.05
    tries=$((tries + 1))
  done
}

gate_runs() { wc -l < "$GATE_RUNS" | tr -d ' '; }

# The exit code of a landing within SECONDS, or "waiting": a check before the queue answers while another
# session holds the lock; one that only the train makes would still be waiting for it.
result_within() {
  local tries=0
  until [[ -f "$CASE/rc.$2" ]]; do
    sleep 0.05
    tries=$((tries + 1))
    [[ "$tries" -gt $(( $1 * 20 )) ]] && { echo waiting; return; }
  done
  cat "$CASE/rc.$2"
}
entries() { find "$LAND_QUEUE" -maxdepth 1 -name '*.entry' 2>/dev/null | wc -l | tr -d ' '; }
# The refusal summary NAME's land.sh ended on: from its `[land] REFUSED <code>:` line to the end, colour gone.
summary_of() {
  sed 's/\x1b\[[0-9;]*m//g' "$CASE/$1.log" |
    awk '{ l[NR] = $0 } /^\[land\] REFUSED [a-z-]+: / { m = NR } END { if (m) for (i = m; i <= NR; i++) print l[i] }'
}
# summary_has NAME LABEL TEXT...: each TEXT is a line of NAME's summary (a fixed-string match on the line).
summary_has() {
  local name="$1" label="$2" s t missing=""
  shift 2
  s="$(summary_of "$name")"
  for t in "$@"; do grep -q -F -- "$t" <<<"$s" || missing+=" [$t]"; done
  if [[ -z "$missing" && -n "$s" ]]; then ok "$label"; else fail "$label: missing$missing in: $(tr '\n' '|' <<<"$s" | cut -c1-600)"; fi
}
# The "summary" object of NAME's last history line, as "<reason>|<culprit>|<gates>|<first test>|<known flaky>".
history_summary() {
  python3 - "$LAND_QUEUE" "$1" <<'PY'
import json, os, sys
p = os.path.join(sys.argv[1], "history.jsonl")
lines = [json.loads(x) for x in open(p)] if os.path.exists(p) else []
h = [x for x in lines if x["branch"] == sys.argv[2]]
s = (h[-1].get("summary") if h else None) or {}
print("|".join([s.get("reason", "-"), s.get("culprit", "-"), ",".join(s.get("gates", [])),
                (s.get("tests") or [{"name": "-"}])[0]["name"], ",".join(s.get("knownFlaky", []))]))
PY
}
on_main() { git -C "$CASE/origin.git" log main --format=%s | grep -c -x -F "$1"; }

# The attempt records land.sh wrote, in the order the trains ran, joined by '|':
#   <kind> <riders> / <suspects> -> <outcome> <landed> / <refused> / <suspectsAfter>
attempts() {
  python3 - "$LAND_QUEUE" <<'PY'
import glob, json, os, sys
recs = [json.load(open(p)) for p in glob.glob(os.path.join(sys.argv[1], "attempts", "*.json"))]
def b(xs):
    return "?" if xs is None else " ".join(x["branch"] for x in xs)
print("|".join(
    f'{r["kind"]} {b(r["riders"])} / {b(r["suspects"])} -> {r["outcome"]} {b(r["landed"])} / {b(r["refused"])} / {b(r["suspectsAfter"])}'
    for r in sorted(recs, key=lambda r: r["startedAt"])))
PY
}

# The history land.sh wrote, in queue order: "<branch>:<outcome> ...". Then each line is held against what the
# branch's own land.sh read from its result file and printed (landed in <sha>, red with <log>, conflict with
# <sha>), and against the attempt record it names; any disagreement is printed after the list.
history_vs_results() {
  python3 - "$LAND_QUEUE" "$CASE" <<'PY'
import glob, json, os, sys
q, case = sys.argv[1], sys.argv[2]
path = os.path.join(q, "history.jsonl")
lines = [json.loads(x) for x in open(path)] if os.path.exists(path) else []
out, bad = [], []
for h in sorted(lines, key=lambda h: (h["queuedAt"] or 0)):
    out.append(f'{h["branch"]}:{h["outcome"]}')
    term = open(os.path.join(case, h["branch"] + ".log"), errors="replace").read()
    o, sha = h["outcome"], (h["mainSha"] or "")
    want = {"landed": f"landed on main in {sha[:8]}", "red": f"(log: {h['log']})",
            "conflict": f"conflicts with origin/main ({sha[:8]})"}.get(o)
    if want is not None and want not in term:
        bad.append(f'{h["branch"]}: terminal lacks {want!r}')
    if len(h["sha"] or "") != 40:
        bad.append(f'{h["branch"]}: sha {h["sha"]!r}')
    if o in ("landed", "red") and h["lead"] is not None:
        rec = os.path.join(q, "attempts", f'{h["lead"]}-{h["attempt"]}.json')
        r = json.load(open(rec)) if os.path.exists(rec) else None
        # An entry already on main is settled while the train is stacked, not as a rider: no record at all
        # when nobody rides, and a "skipped" one when somebody does.
        if r is not None and not any(s["branch"] == h["branch"] and s["reason"] == "already-on-main" for s in r["skipped"]):
            settled = {x["branch"]: x for x in (r["landed"] if o == "landed" else r["refused"])}
            x = settled.get(h["branch"])
            if x is None:
                bad.append(f'{h["branch"]}: record {rec} does not list it as {o}')
            elif o == "landed" and (x["mainSha"], r["mainSha"]) != (h["mainSha"], h["mainSha"]):
                bad.append(f'{h["branch"]}: record mainSha {x["mainSha"]}/{r["mainSha"]} != {h["mainSha"]}')
            elif o == "red" and (x["log"], x["reason"]) != (h["log"], "red"):
                bad.append(f'{h["branch"]}: record refusal {x["reason"]} {x["log"]} != {h["log"]}')
print(" ".join(out) + ("" if not bad else " MISMATCH " + "; ".join(bad)))
PY
}
# Python on Windows ends a line with CR LF. A caller that splits and sorts this output would carry the CR
# into the middle of what it compares, so every use goes through here.
history_sorted() { history_vs_results | tr -d '\r' | tr " " "\n" | sort | paste -sd" "; }

ORIGINAL_PATH="$PATH"

# ---- the record writer's own cases (scripts/landing/land-record.py), before land.sh drives it ------------------
if out="$(python3 "$LAND_RECORD" --selftest 2>&1)"; then ok "land-record.py --selftest"; else fail "land-record.py --selftest: $(grep FAIL <<<"$out" | head -3)"; fi
if out="$(python3 "$LAND_SUMMARY" --selftest 2>&1)"; then ok "land-summary.py --selftest"; else fail "land-summary.py --selftest: $(grep FAIL <<<"$out" | head -3)"; fi
if out="$(python3 "$LAND_CHECKS" --selftest 2>&1)"; then ok "land-checks.py --selftest"; else fail "land-checks.py --selftest: $(grep FAIL <<<"$out" | head -3)"; fi

# ---- one branch, nobody waiting: the same result as before the train -------------------------------
new_case single
new_branch a a.txt
land a
expect_eq "a lone branch exits 0" "$(result_of "$LAST_PID")" 0
expect_eq "a lone branch reaches main" "$(on_main a)" 1
expect_eq "a lone branch costs one gate run" "$(gate_runs)" 1
expect_eq "the branch ends on main's tip" \
  "$(git -C "$CASE/wt-a" rev-parse HEAD)" "$(git -C "$CASE/origin.git" rev-parse main)"
expect_eq "the temporary worktree is gone" "$(git -C "$CASE/main" worktree list | grep -c land-train)" 0

# ---- three waiting: one gate run lands all three ---------------------------------------------------
new_case three
new_branch a a.txt; new_branch b b.txt; new_branch c c.txt
hold_lock
land a; A=$LAST_PID; land b; B=$LAST_PID; land c; C=$LAST_PID
wait_queued 3
release_lock
expect_eq "train: a exits 0" "$(result_of "$A")" 0
expect_eq "train: b exits 0" "$(result_of "$B")" 0
expect_eq "train: c exits 0" "$(result_of "$C")" 0
expect_eq "train: one gate run for three branches" "$(gate_runs)" 1
expect_eq "train: all three on main" "$(on_main a)$(on_main b)$(on_main c)" 111
expect_eq "train: the gate saw all three together" \
  "$(grep -c -E '^(a|b|c)\.txt$' "$GATE_RUNS.trees")" 3
expect_eq "train: a waiter's worktree is back on main's tip" \
  "$(git -C "$CASE/wt-b" rev-parse HEAD)" "$(git -C "$CASE/origin.git" rev-parse main)"
# The record of a green train: kept, with its riders landed at main's tip; its log is deleted as before.
expect_eq "record green: one attempt, all landed, nobody suspected" "$(attempts | sed -E "s/[abc] [abc] [abc]/a b c/g")" \
  "full a b c /  -> green a b c /  / "
GREEN_REC="$(ls "$LAND_QUEUE"/attempts/*.json 2>/dev/null)"
expect_eq "record green: named as its train log, which is gone" \
  "$(python3 -c 'import json,os,sys; r=json.load(open(sys.argv[1])); print(os.path.basename(sys.argv[1]) == "%d-%d.json" % (r["lead"], r["attempt"]), os.path.basename(r["log"]) == "train-%d-%d.log" % (r["lead"], r["attempt"]), os.path.exists(r["log"]), r["mainSha"] == sys.argv[2], r["endedAt"] >= r["startedAt"])' "$GREEN_REC" "$(git -C "$CASE/origin.git" rev-parse main)")" \
  "True True False True True"
expect_eq "record green: one history line per branch, as its result said" "$(history_sorted)" \
  "a:landed b:landed c:landed"

# ---- a bad branch: the rest land, only it is refused -----------------------------------------------
new_case bad
new_branch a a.txt; new_branch b bad; new_branch c c.txt; new_branch d d.txt
hold_lock
land a; A=$LAST_PID; land b; B=$LAST_PID; land c; C=$LAST_PID; land d; D=$LAST_PID
wait_queued 4
release_lock
expect_eq "bad: the good branches exit 0" "$(result_of "$A")$(result_of "$C")$(result_of "$D")" 000
expect_eq "bad: the bad branch exits 2" "$(result_of "$B")" 2
expect_eq "bad: the good ones are on main" "$(on_main a)$(on_main c)$(on_main d)" 111
expect_eq "bad: the bad one is not" "$(on_main b)" 0
if grep -q 'gates are red' "$CASE/b.log"; then ok "bad: the refusal says the gates were red"; else fail "bad: refusal wording: $(tail -2 "$CASE/b.log")"; fi
summary_has b "summary red: the refused session's last lines say red alone, its train, its log and what next" \
  "[land] REFUSED red: b $(git -C "$CASE/wt-b" rev-parse --short=8 HEAD) (attempt " \
  "[land]   culprit: yes (red alone)" "[land]   log: $LAND_QUEUE/train-" "[land]   next: fix the failing tests"
expect_eq "summary red: they are the last lines it printed" "$(tail -1 "$CASE/b.log" | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-15)" "[land]   next: "

# ---- halving never re-tests a group that must hold the bad branch ------------------------------------
# Queued one at a time, so the order is fixed: A B C D E F with E bad.
#   A-F red; A B C green; D E red; D green; E red, refused; F green. Six runs, and no D E F or E F.
new_case halving
TRAIN=()
n=0
for b in a b c d bad f; do
  file="$b.txt"; [[ "$b" == bad ]] && file=bad
  new_branch "$b" "$file"
done
hold_lock
for b in a b c d bad f; do
  land "$b"; TRAIN+=("$LAST_PID")
  n=$((n + 1))
  wait_queued "$n"
done
release_lock
codes=""
for pid in "${TRAIN[@]}"; do codes+="$(result_of "$pid")"; done
expect_eq "halving: only the bad branch is refused" "$codes" 000020
expect_eq "halving: six runs for six branches" "$(gate_runs)" 6
expect_eq "halving: everything good is on main" "$(on_main a)$(on_main b)$(on_main c)$(on_main d)$(on_main f)$(on_main bad)" 111110
expect_eq "halving: nothing is left suspected" "$(cat "$LAND_QUEUE/halving" 2>/dev/null || echo none)" none
# Each train as land.sh recorded it: who rode, who was suspected at its start, and how it ended.
expect_eq "record halving: the six attempts" "$(attempts)" \
"full a b c d bad f /  -> red  /  / a b c d bad f|\
halving a b c / a b c d bad f -> green a b c /  / d bad f|\
halving d bad / d bad f -> red  /  / d bad|\
halving d / d bad -> green d /  / bad|\
halving bad / bad -> red  / bad / |\
full f /  -> green f /  / "
expect_eq "record halving: history matches every result" "$(history_vs_results)" \
  "a:landed b:landed c:landed d:landed bad:red f:landed"
expect_eq "record halving: a red train's log is kept, a green one's deleted; limit and count as land.sh read them" \
  "$(python3 -c '
import glob, json, os, sys
for r in sorted((json.load(open(p)) for p in glob.glob(sys.argv[1] + "/attempts/*.json")), key=lambda r: r["startedAt"]):
    print(r["outcome"], os.path.exists(r["log"]), r["limit"], r["suspectsBefore"], end=",")' "$LAND_QUEUE")" \
  "red True 6 0,green False 3 6,red True 2 3,green False 1 2,red True 1 1,green False 6 0,"

# A flake: red once with nothing wrong. Everything lands, and no branch is refused for it.
new_case flake
TRAIN=()
n=0
for b in a b c d; do new_branch "$b" "$b.txt"; done
touch "$FLAKE_ONCE"
hold_lock
for b in a b c d; do
  land "$b"; TRAIN+=("$LAST_PID")
  n=$((n + 1))
  wait_queued "$n"
done
release_lock
codes=""
for pid in "${TRAIN[@]}"; do codes+="$(result_of "$pid")"; done
expect_eq "flake: nobody is refused" "$codes" 0000
expect_eq "flake: all on main" "$(on_main a)$(on_main b)$(on_main c)$(on_main d)" 1111
# Four, where running the rest whole would take three: the price of the six above.
expect_eq "flake: red once, then a b, c, d" "$(gate_runs)" 4
expect_eq "flake: nothing is left suspected" "$(cat "$LAND_QUEUE/halving" 2>/dev/null || echo none)" none

# ---- blame: a red train runs the branch its failure points at alone first ----------------------------
# Riders a b c d e f; e changes the failing test's own file. Halving takes six runs (above); blame: a-f red,
# e alone red and refused, a b c d f green. Three.
new_case blame_test_file
for b in a b c d e f; do new_branch "$b" "$b.txt"; done
fails_in e ETests
change_in e Testing/Backend/ETests.cs
queue_in_order a b c d e f
expect_eq "blame test file: only the culprit is refused" "$codes" 000020
expect_eq "blame test file: three runs, not halving's six" "$(gate_runs)" 3
expect_eq "blame test file: the second run carried the culprit alone" "$(run_carried 2)" "e"
expect_eq "blame test file: the rest ran together" "$(run_carried 3)" "a b c d f"
expect_eq "blame test file: everything good is on main" \
  "$(on_main a)$(on_main b)$(on_main c)$(on_main d)$(on_main f)$(on_main e)" 111110
if grep -q -h -F 'blame: e touches Testing/Backend/ETests.cs, the file of the failing Backend.Tests.ETests' "$CASE"/*.log; then
  ok "blame test file: the lock holder says why"
else fail "blame test file: wording: $(grep -h blame "$CASE"/*.log | head -3)"; fi
expect_eq "blame test file: nothing is left suspected or blamed" \
  "$(ls "$LAND_QUEUE/halving" "$LAND_QUEUE/blame" 2>/dev/null | wc -l | tr -d ' ')" 0
expect_eq "record blame: red train, the blamed branch alone, then the rest" "$(attempts)" \
"full a b c d e f /  -> red  /  / a b c d e f|\
blame e / a b c d e f -> red  / e / |\
full a b c d f /  -> green a b c d f /  / "
expect_eq "record blame: the blame run names its branch and why, and who it passed over" \
  "$(python3 -c '
import glob, json, sys
r = [json.load(open(p)) for p in glob.glob(sys.argv[1] + "/attempts/*.json")]
b = [x for x in r if x["kind"] == "blame"][0]
print(b["blame"]["branch"], b["blame"]["why"].startswith("e touches Testing/Backend/ETests.cs"),
      " ".join(s["branch"] + ":" + s["reason"] for s in b["skipped"]),
      [x["blame"] for x in r if x["kind"] != "blame"])' "$LAND_QUEUE")" \
  "e True a:blame-alone-first b:blame-alone-first c:blame-alone-first d:blame-alone-first f:blame-alone-first [None, None]"
expect_eq "record blame: history matches every result" "$(history_vs_results)" \
  "a:landed b:landed c:landed d:landed e:red f:landed"

# Blame on an innocent: b changes the failing test's file, d is what fails. b alone is green, so it LANDS --
# it was gated on main with it included -- and halving finds d. Nobody innocent is refused.
new_case blame_innocent
for b in a b c d; do new_branch "$b" "$b.txt"; done
change_in b Testing/Backend/XTests.cs
fails_in d XTests
queue_in_order a b c d
expect_eq "blame innocent: only the culprit is refused" "$codes" 0002
expect_eq "blame innocent: the blamed branch ran alone, green" "$(run_carried 2)" "b"
expect_eq "blame innocent: then halving the rest: a c, then d alone" "$(run_carried 3) | $(run_carried 4)" "a c | d"
expect_eq "blame innocent: four runs, as halving alone takes" "$(gate_runs)" 4
expect_eq "blame innocent: a b c on main, d not" "$(on_main a)$(on_main b)$(on_main c)$(on_main d)" 1110
if grep -q -h -F 'blame: b was green alone and landed' "$CASE"/*.log; then ok "blame innocent: the lock holder says it landed"; else fail "blame innocent: wording"; fi

# No branch touches what failed: exactly today's halving, run for run.
new_case blame_none
for b in a b c d e f; do new_branch "$b" "$b.txt"; done
fails_in e NobodyTests
queue_in_order a b c d e f
expect_eq "blame none: only the culprit is refused" "$codes" 000020
expect_eq "blame none: six runs, as halving" "$(gate_runs)" 6
runs=""
for r in 1 2 3 4 5 6; do runs+="$(run_carried "$r")|"; done
expect_eq "blame none: halving's own order" "$runs" \
  "a b c d e f|a b c|d e|d|e|f|"
if grep -q -h -F 'blame: no branch touches what failed' "$CASE"/*.log; then ok "blame none: the lock holder says why it halves"; else fail "blame none: wording"; fi

# Two culprits, each changing its own failing test's file: b is blamed first (a tie; the oldest), refused;
# the rest run whole, red on e alone, which is blamed and refused; a c d f land. Five runs; halving takes nine.
new_case blame_two
for b in a b c d e f; do new_branch "$b" "$b.txt"; done
fails_in b BTests; change_in b Testing/Backend/BTests.cs
fails_in e ETests; change_in e Testing/Backend/ETests.cs
queue_in_order a b c d e f
expect_eq "blame two: both culprits, and only they, are refused" "$codes" 020020
expect_eq "blame two: five runs, not halving's nine" "$(gate_runs)" 5
expect_eq "blame two: b alone, then the rest, then e alone" "$(run_carried 2) | $(run_carried 3) | $(run_carried 4)" \
  "b | a c d e f | e"
expect_eq "blame two: a c d f on main" "$(on_main a)$(on_main c)$(on_main d)$(on_main f)$(on_main b)$(on_main e)" 111100

# A flake whose failing test b's change touches: b runs alone, green, and lands; the rest are halved, green.
# Nobody is refused for a flake.
new_case blame_flake
for b in a b c d; do new_branch "$b" "$b.txt"; done
change_in b Testing/Backend/BTests.cs
printf '  Failed Backend.Tests.BTests.It_holds [3 ms]\n' > "$FLAKE_ONCE"
queue_in_order a b c d
expect_eq "blame flake: nobody is refused" "$codes" 0000
expect_eq "blame flake: all on main" "$(on_main a)$(on_main b)$(on_main c)$(on_main d)" 1111
expect_eq "blame flake: b alone, then a c, then d" "$(run_carried 2) | $(run_carried 3) | $(run_carried 4)" "b | a c | d"
expect_eq "blame flake: nothing is left suspected or blamed" \
  "$(ls "$LAND_QUEUE/halving" "$LAND_QUEUE/blame" 2>/dev/null | wc -l | tr -d ' ')" 0

# A blame record naming nobody waiting (a session that died, or one that has since landed) changes nothing.
new_case stale_blame
new_branch a a.txt; new_branch b b.txt
mkdir -p "$LAND_QUEUE"
printf '%s\t%s\t%s\t%s\n' "$LAND_QUEUE/1-1.entry" 0000000 gone stub > "$LAND_QUEUE/blame"
queue_in_order a b
expect_eq "stale blame: both land" "$codes" 00
expect_eq "stale blame: one run, at full size" "$(gate_runs)" 1
expect_eq "stale blame: the record is gone" "$(ls "$LAND_QUEUE/blame" 2>/dev/null | wc -l | tr -d ' ')" 0

# ---- a stale record cannot shrink trains for ever ------------------------------------------------
new_case stale_halving
new_branch a a.txt; new_branch b b.txt
mkdir -p "$LAND_QUEUE"
echo 2 > "$LAND_QUEUE/halving"
touch -d '2 days ago' "$LAND_QUEUE/halving"
hold_lock
land a; A=$LAST_PID; land b; B=$LAST_PID
wait_queued 2
release_lock
expect_eq "stale record: both land" "$(result_of "$A")$(result_of "$B")" 00
expect_eq "stale record: one run, at full size" "$(gate_runs)" 1

# ---- a conflict: left out of the train, refused only when it conflicts with main itself ------------
new_case conflict
new_branch a same.txt; new_branch b same.txt; new_branch c c.txt
hold_lock
land a; A=$LAST_PID; land b; B=$LAST_PID; land c; C=$LAST_PID
wait_queued 3
release_lock
# a and b start together, so either can queue first: the rule is that one of the pair lands.
codes="$(result_of "$A") $(result_of "$B")"
case "$codes" in
  "0 2") refused=b ;;
  "2 0") refused=a ;;
  *) refused=""; fail "conflict: one of the pair lands, one is refused (got $codes)" ;;
esac
expect_eq "conflict: c lands" "$(result_of "$C")" 0
expect_eq "conflict: one gate run" "$(gate_runs)" 1
if [[ -n "$refused" ]] && grep -q 'conflict' "$CASE/$refused.log"; then ok "conflict: the refusal names the conflict"; else fail "conflict: wording"; fi
[[ -n "$refused" ]] && summary_has "$refused" "summary conflict: reason, no culprit, and how to rebase" \
  "[land] REFUSED conflict: $refused " "[land]   culprit: n/a" "[land]   next: git fetch origin main && git rebase origin/main"
[[ -n "$refused" ]] && expect_eq "summary conflict: in its history line too" "$(history_summary "$refused" | cut -d'|' -f1-2)" "conflict|n/a"
if [[ -n "$refused" ]]; then
  landed_one=a; [[ "$refused" == a ]] && landed_one=b
  # One train: the refused branch is passed over for the stack, then refused alone against main, which settles
  # it with nobody riding, so no second record.
  # The three start together, so the queue order is not fixed: compared as sets.
  expect_eq "record conflict: one attempt, the conflicting branch passed over" \
    "$(python3 -c '
import glob, json, sys
r = [json.load(open(p)) for p in glob.glob(sys.argv[1] + "/attempts/*.json")]
s = lambda xs: " ".join(sorted(x["branch"] for x in xs))
print(len(r), r[0]["kind"], s(r[0]["riders"]), r[0]["outcome"], s(r[0]["landed"]),
      " ".join(x["branch"] + ":" + x["reason"] for x in r[0]["skipped"]))' "$LAND_QUEUE")" \
    "1 full $(printf '%s\n' "$landed_one" c | sort | paste -sd' ') green $(printf '%s\n' "$landed_one" c | sort | paste -sd' ') $refused:conflict-with-stack"
  hist="$(history_vs_results)"
  expect_eq "record conflict: history matches every result" "$(tr ' ' '\n' <<<"$hist" | sort | paste -sd' ')" \
    "$(for b in a b c; do [[ "$b" == "$refused" ]] && echo "$b:conflict" || echo "$b:landed"; done | sort | paste -sd' ')"
fi

# ---- a revert lands alone, even on a red main ------------------------------------------------------
new_case revert
new_branch a a.txt
(
  cd "$CASE/wt-a" || exit 1
  git commit -q --amend -m "Revert a thing

This reverts commit 0000000.
Change-Class: REFACTOR"
)
new_branch b b.txt
hold_lock
land a; A=$LAST_PID; land b; B=$LAST_PID
wait_queued 2
echo failure > "$CASE/verdict"
release_lock
expect_eq "revert: lands on a red main" "$(result_of "$A")" 0
expect_eq "revert: the other branch is refused on a red main" "$(result_of "$B")" 2
expect_eq "revert: alone in its gate run" "$(gate_runs)" 1
expect_eq "revert: the other branch did not reach main" "$(on_main b)" 0
summary_has b "summary main-red: main is red, not this branch" "[land] REFUSED main-red: b " "[land]   culprit: n/a" \
  "[land]   next: main itself is red"
expect_eq "summary main-red: in its history line" "$(history_summary b | cut -d'|' -f1)" "main-red"

# ---- the owner's approval to land on a red main carries nobody else ---------------------------------
new_case approved
new_branch a a.txt; new_branch b b.txt
hold_lock
(
  cd "$CASE/wt-a" || exit 1
  KIT_CI_RED_APPROVED=1 bash scripts/landing/land.sh
  exit_code_to "$CASE/rc.approved"
) > "$CASE/a.log" 2>&1 &
PIDS+=("$!")
land b; B=$LAST_PID
wait_queued 2
echo failure > "$CASE/verdict"
release_lock
expect_eq "approved: the other branch is refused" "$(result_of "$B")" 2
wait_for "[[ -f '$CASE/rc.approved' ]]"
expect_eq "approved: the approved branch lands" "$(cat "$CASE/rc.approved")" 0
expect_eq "approved: the other branch did not reach main" "$(on_main b)" 0

# ---- that approval on a green main still goes alone: it is not known to be needed, or for whom ------
new_case approved_green
new_branch a a.txt; new_branch b b.txt
hold_lock
(
  cd "$CASE/wt-a" || exit 1
  KIT_CI_RED_APPROVED=1 bash scripts/landing/land.sh
  exit_code_to "$CASE/rc.approved"
) > "$CASE/a.log" 2>&1 &
PIDS+=("$!")
land b; B=$LAST_PID
wait_queued 2
release_lock
wait_for "[[ -f '$CASE/rc.approved' ]]"
expect_eq "approved on green: both land" "$(cat "$CASE/rc.approved")$(result_of "$B")" 00
expect_eq "approved on green: two gate runs" "$(gate_runs)" 2

# ---- --solo stays out of the train -----------------------------------------------------------------
new_case solo
new_branch a a.txt; new_branch b b.txt
hold_lock
land a --solo; A=$LAST_PID; land b; B=$LAST_PID
wait_queued 2
release_lock
expect_eq "solo: both land" "$(result_of "$A")$(result_of "$B")" 00
expect_eq "solo: two gate runs" "$(gate_runs)" 2

# ---- --dry-run pushes nothing and takes nobody with it ---------------------------------------------
new_case dry
new_branch a a.txt; new_branch b b.txt
hold_lock
land a --dry-run; A=$LAST_PID; land b; B=$LAST_PID
wait_queued 2
release_lock
expect_eq "dry: both exit 0" "$(result_of "$A")$(result_of "$B")" 00
expect_eq "dry: pushes nothing of its own" "$(on_main a)" 0
expect_eq "dry: the other branch landed" "$(on_main b)" 1
expect_eq "dry: not stacked, two gate runs" "$(gate_runs)" 2
expect_eq "record dry: a dry-run attempt, green, nothing landed" \
  "$(attempts | tr '|' '\n' | grep '^dry-run')" "dry-run a /  -> green  /  / "
expect_eq "record dry: history" "$(history_sorted)" "a:dry-run b:landed"

# ---- amended while waiting: not the commit that was checked, so not landed -------------------------
new_case amended
new_branch a a.txt; new_branch b b.txt
hold_lock
land a; A=$LAST_PID; land b; B=$LAST_PID
wait_queued 2
git -C "$CASE/wt-b" commit -q --amend -m "b amended

Change-Class: REFACTOR"
release_lock
expect_eq "amended: the other branch lands" "$(result_of "$A")" 0
expect_eq "amended: it is refused" "$(result_of "$B")" 2
expect_eq "amended: nothing of it reached main" "$(on_main 'b amended')$(on_main b)" 00
if grep -q 'changed while' "$CASE/b.log"; then ok "amended: the refusal says so"; else fail "amended: wording: $(tail -2 "$CASE/b.log")"; fi
# b refuses itself -- no result file -- and still writes it down.
expect_eq "record amended: history" "$(history_sorted)" "a:landed b:amended"
summary_has b "summary amended: says to land again" "[land] REFUSED amended: b " "[land]   next: the branch moved after it was queued"
expect_eq "summary amended: in its history line" "$(history_summary b | cut -d'|' -f1-2)" "amended|n/a"

# ---- amended under the gates: must not be reported as landed, and must not land ---------------------
new_case amended_late
new_branch a a.txt; new_branch b b.txt
touch "$GATE_HOLD"
hold_lock
land a; A=$LAST_PID; land b; B=$LAST_PID
wait_queued 2
release_lock
wait_for '[[ "$(gate_runs)" -ge 1 ]]'
git -C "$CASE/wt-b" commit -q --amend -m "b amended

Change-Class: REFACTOR"
rm -f "$GATE_HOLD"
expect_eq "amended late: the other branch lands" "$(result_of "$A")" 0
expect_eq "amended late: it is refused" "$(result_of "$B")" 2
expect_eq "amended late: nothing of it reached main" "$(on_main 'b amended')$(on_main b)" 00
if grep -q 'land again' "$CASE/b.log" && ! grep -q 'landed on main' "$CASE/b.log"; then ok "amended late: not told it landed"; else fail "amended late: wording: $(tail -2 "$CASE/b.log")"; fi

# ---- the reverts check refuses a stack: the branch is told why, in its own terminal -----------------
new_case undoes
new_branch a undoes-in-train; new_branch c c.txt
hold_lock
land a; A=$LAST_PID; land c; C=$LAST_PID
wait_queued 2
release_lock
expect_eq "undoes: refused" "$(result_of "$A")" 2
expect_eq "undoes: the other branch lands" "$(result_of "$C")" 0
expect_eq "undoes: nothing of it reached main" "$(on_main a)" 0
if grep -q 'undoes a change already on main' "$CASE/a.log"; then ok "undoes: the refused session sees the reason"; else fail "undoes: wording: $(tail -3 "$CASE/a.log")"; fi

# ---- a queue entry whose process number is now someone else's is a dead session ----------------------
new_case reused_pid
new_branch a a.txt; new_branch dead dead.txt
mkdir -p "$LAND_QUEUE"
# An unrelated process that has the dead session's number AND sits in its worktree: it holds no lock on the
# entry's .alive file, which is the only thing that says a landing is alive.
( cd "$CASE/wt-dead" && exec sleep 30 ) &
UNRELATED=$!
PIDS+=("$UNRELATED")
printf '%s\t%s\t%s\t%s\t%s\n' "$UNRELATED" dead "$(git -C "$CASE/wt-dead" rev-parse HEAD)" 0 "$CASE/wt-dead" > "$LAND_QUEUE/1-$UNRELATED.entry"
land a; A=$LAST_PID
expect_eq "reused pid: the live branch lands" "$(result_of "$A")" 0
expect_eq "reused pid: the dead session's branch does not" "$(on_main dead)" 0

# ---- the check before the queue: red never waits for the lock --------------------------------------
new_case precheck
new_branch a a.txt
touch "$PRECHECK_RED"
hold_lock
land a; A=$LAST_PID
expect_eq "precheck: refused while the lock is held by someone else" "$(result_of "$A")" 2
release_lock
expect_eq "precheck: never queued" "$(find "$LAND_QUEUE" -name '*.entry' 2>/dev/null | wc -l | tr -d ' ')" 0
expect_eq "precheck: no full gate run" "$(gate_runs)" 0
expect_eq "precheck: a refused landing leaves no mark" "$(ls "$LAND_QUEUE" | grep -c '^pre-[0-9]')" 0
summary_has a "summary quick: before the queue, this branch, the command to see it" \
  "[land] REFUSED quick: a " "(before the queue)" "[land]   culprit: yes (this branch alone, before the queue)" \
  "[land]   log: $LAND_QUEUE/prequeue-" "[land]   next: bash scripts/landing/gates.sh --quick"

# ---- the lock holder dies mid-run: the next in line carries on --------------------------------------
new_case crash
new_branch a a.txt; new_branch b b.txt
touch "$GATE_HOLD"
land a; A=$LAST_PID
wait_for '[[ "$(gate_runs)" -ge 1 ]]'
land b; B=$LAST_PID
wait_queued 2
kill -KILL "$(cat "$CASE/pid.a")" 2>/dev/null     # land.sh itself, with no chance to clean up
kill -KILL "$A" 2>/dev/null
wait "$A" 2>/dev/null
rm -f "$GATE_HOLD"
expect_eq "crash: the waiter lands" "$(result_of "$B")" 0
expect_eq "crash: the waiter reached main" "$(on_main b)" 1
# The dead lead's train is closed by the next holder as aborted; its session, gone before a result, withdrawn.
expect_eq "record crash: the dead lead's attempt is aborted, the next one green" "$(attempts)" \
  "full a /  -> aborted  /  / ?|full b /  -> green b /  / "
expect_eq "record crash: history" "$(history_vs_results)" "a:withdrawn b:landed"

# ---- the record is best effort: when it cannot be written, every landing is what it would have been ---
new_case record_fails
( cd "$CASE/main" || exit 1
  printf 'import sys\nsys.exit("planted: the record cannot be written")\n' > scripts/landing/land-record.py
  git commit -q -a -m "the record breaks"
  git push -q origin main )
new_branch a a.txt; new_branch b bad
queue_in_order a b
expect_eq "record fails: the same results" "$codes" 02
expect_eq "record fails: the same runs (a b red, a green, b red)" "$(gate_runs)" 3
expect_eq "record fails: a on main, b not" "$(on_main a)$(on_main b)" 10
if grep -q -h -F 'warning: could not write the landing record' "$CASE"/*.log; then ok "record fails: a warning says so"; else fail "record fails: no warning"; fi
expect_eq "record fails: nothing written" "$(find "$LAND_QUEUE" -name '*.json' -o -name history.jsonl | wc -l | tr -d ' ')" 0

# ---- the cap: seven waiting takes two trains -------------------------------------------------------
new_case cap
for n in a b c d e f g; do new_branch "$n" "$n.txt"; done
hold_lock
TRAIN=()
for n in a b c d e f g; do land "$n"; TRAIN+=("$LAST_PID"); done
wait_queued 7
release_lock
codes=""
for pid in "${TRAIN[@]}"; do codes+="$(result_of "$pid")"; done
expect_eq "cap: all seven exit 0" "$codes" 0000000
expect_eq "cap: two gate runs" "$(gate_runs)" 2

# ---- landings take turns at `git worktree add` and `remove` ------------------------------------------
# git 2.55 dies reading a worktree another process is half-way through making or removing ("fatal: failed to read
# .git/worktrees/land-pre.*/commondir"), so of three landings started together one was refused "cannot create
# a worktree". That race does not come on demand; the turns do: while another holds the turn, a landing stacking
# itself on origin/main waits for it and has not queued, and once the turn is free it lands.
new_case wt_turns
new_branch a a.txt
WT_TURN="$CASE/main/.git/land-worktrees.lock"
(exec 7> >(python3 "$LAND_LOCK_PY" hold "$WT_TURN" --ready "$CASE/wt-held"); while [[ ! -f "$CASE/wt-release" ]]; do sleep 0.05; done) &
WT_HOLDER=$!
PIDS+=("$WT_HOLDER")
wait_for '[[ -f "$CASE/wt-held" ]]'
land a; A=$LAST_PID
# land-lock.py leaves <lock>.waiting.<pid> for as long as it waits for the turn.
if wait_for 'compgen -G "$WT_TURN.waiting.*" >/dev/null'; then
  ok "worktree turns: a landing waits for the turn to stack itself on origin/main"
else
  fail "worktree turns: it never waited for the turn ($(grep -m1 -E 'REFUSED|queue' "$CASE/a.log"))"
fi
expect_eq "worktree turns: not queued while it waits" "$(entries)" 0
# Before the queue a landing is known by its mark: a locked pre-<pid>.checking, and who it is in pre-<pid>.info.
expect_eq "worktree turns: it is marked as checking before the queue" "$(python3 "$LAND_LOCK_PY" held "$LAND_QUEUE"/pre-*.checking | wc -l | tr -d ' ')" 1
expect_eq "worktree turns: the mark names its branch and what it is doing" "$(cut -f1,3 "$LAND_QUEUE"/pre-*.info | tr '\t' ':')" "a:checks"
touch "$CASE/wt-release"
wait "$WT_HOLDER" 2>/dev/null
expect_eq "worktree turns: then it lands" "$(result_of "$A")" 0
expect_eq "worktree turns: no mark is left once it has landed" "$(ls "$LAND_QUEUE" | grep -c '^pre-[0-9]')" 0
expect_eq "worktree turns: no throwaway worktree is left" "$(git -C "$CASE/main" worktree list | grep -c -E 'land-(pre|train)\.')" 0

# ==== before the queue: what one branch carries alone is refused before it waits or rides ====
# Each refusal below answers while another session holds the lock: it never queued, so it waited for nobody,
# and no train ran it. Before these checks, the same branch waited for the lock and turned a train red.

# ---- a stale copy of a file, judged as the train will stack it: the real reverts guard ------------------
# main changes bench.md after the branch began; the branch, rebased, commits the OLD bench.md back (a benchmark
# artifact regenerated from a stale tree). On its own range the guard cannot even decide (its base is
# not an ancestor); stacked on origin/main it refuses, naming the file and the commit, and `Reverts:` lifts it.
new_case pre_stale
( cd "$CASE/main" || exit 1
  cp "$LANDING_REVERTS" scripts/landing/check-landing-reverts.py
  printf 'bench v0\n' > bench.md
  git add -A; git commit -q -m "the real reverts guard, and bench v0"
  git push -q origin main )
new_branch a a.txt
( cd "$CASE/main" || exit 1
  git pull -q origin main 2>/dev/null
  printf 'bench v1\n' > bench.md
  git commit -q -a -m "main moves bench on"
  git push -q origin main )
BENCH_V1="$(git -C "$CASE/origin.git" rev-parse main)"
( cd "$CASE/wt-a" || exit 1
  git fetch -q origin main && git rebase -q origin/main
  printf 'bench v0\n' > bench.md
  git add bench.md
  git commit -q --amend --no-edit )
hold_lock
land a; A=$LAST_PID
expect_eq "pre stale: refused while another session holds the lock" "$(result_within 60 "$A")" 2
expect_eq "pre stale: never queued" "$(entries)" 0
release_lock
expect_eq "pre stale: no gate run" "$(gate_runs)" 0
summary_has a "pre stale: the summary names the file, the commit it undoes, and the fix" \
  "[land] REFUSED reverts: a " "[land]   failed gates: landing-reverts" "[land]   undoes: bench.md (${BENCH_V1:0:7}" \
  "[land]   log: $LAND_QUEUE/prequeue-" "[land]   next: take main's copy of each file listed"
expect_eq "pre stale: no throwaway worktree is left" "$(git -C "$CASE/main" worktree list | grep -c -E 'land-(pre|train)\.')" 0
( cd "$CASE/wt-a" || exit 1
  git commit -q --amend -m "a
Reverts: ${BENCH_V1:0:12}

Change-Class: REFACTOR" )
land a; A=$LAST_PID
expect_eq "pre stale: with Reverts: naming that commit, it lands" "$(result_of "$A")" 0

# ---- a migration in a slot origin/main already holds --------------------------------------------------
new_case pre_migration_main
new_branch a Backend/Migrations/20260101000000_Other.cs
hold_lock
land a; A=$LAST_PID
expect_eq "pre migration vs main: refused while another session holds the lock" "$(result_within 60 "$A")" 2
expect_eq "pre migration vs main: never queued" "$(entries)" 0
release_lock
summary_has a "pre migration vs main: both files, and where the other is" \
  "[land] REFUSED migration-clash: a " "[land]   failed gates: migration-timestamps" \
  "[land]   clash 20260101000000: Backend/Migrations/20260101000000_Other.cs (this branch) and Backend/Migrations/20260101000000_Base.cs (origin/main)" \
  "[land]   next: give the migration this branch adds a timestamp of its own"

# ---- a migration in a slot a queued branch takes ---------------------------------------------
new_case pre_migration_queue
new_branch x Backend/Migrations/20260202000000_FromX.cs; new_branch y Backend/Migrations/20260202000000_FromY.cs
X_SHA="$(git -C "$CASE/wt-x" rev-parse HEAD)"
hold_lock
land x; X=$LAST_PID
wait_queued 1
land y; Y=$LAST_PID
expect_eq "pre migration vs queue: refused while the queued one waits for the lock" "$(result_within 60 "$Y")" 2
expect_eq "pre migration vs queue: only the first is queued" "$(entries)" 1
release_lock
expect_eq "pre migration vs queue: the queued one lands" "$(result_of "$X")" 0
summary_has y "pre migration vs queue: names the queued branch and its file" \
  "[land] REFUSED migration-clash: y " \
  "[land]   clash 20260202000000: Backend/Migrations/20260202000000_FromY.cs (this branch) and Backend/Migrations/20260202000000_FromX.cs (queued branch x (${X_SHA:0:8}))"
expect_eq "pre migration vs queue: one gate run, x alone" "$(gate_runs) $(run_carried 1)" "1 x"

# ---- --solo and --dry-run pass the same checks ---------------------------------------------------------
new_case pre_solo
new_branch a Backend/Migrations/20260101000000_Other.cs; new_branch d d.txt
( cd "$CASE/wt-d" && touch undoes && git add undoes && git commit -q --amend --no-edit )
land a --solo; A=$LAST_PID
expect_eq "pre solo: a --solo clash is refused" "$(result_of "$A")" 2
land d --dry-run; D=$LAST_PID
expect_eq "pre dry-run: a --dry-run that undoes work is refused" "$(result_of "$D")" 2
expect_eq "pre solo/dry-run: no gate run" "$(gate_runs)" 0
summary_has d "pre dry-run: the reverts refusal" "[land] REFUSED reverts: d "

# ==== main red only from the network: re-run once, wait for it, land ==================================
new_case net_rerun
new_branch a a.txt; new_branch b b.txt
echo "failure 42" > "$CASE/verdict"
echo "completed failure 1" > "$GH_STUB/state"
echo "completed success 2" > "$GH_STUB/state-final"
echo 2 > "$GH_STUB/rerun-attempt"
printf '901\tEngineering contract references\n902\tBackend build and tests\n' > "$GH_STUB/jobs"
printf 'Engineering contract references\tlabels\t2026-11-11T07:50:07.5Z http.client.IncompleteRead: IncompleteRead(4096 bytes read)\n' > "$GH_STUB/job-901.log"
printf 'Backend build and tests\tbuild\t2026-11-11T07:50:07.5Z curl: (22) The requested URL returned error: 503\n' > "$GH_STUB/job-902.log"
queue_in_order a b
expect_eq "net rerun: both land" "$codes" 00
expect_eq "net rerun: the failed jobs re-run exactly once" "$(cat "$GH_STUB/reruns-called" 2>/dev/null)" "42 --failed"
expect_eq "net rerun: written down so it is never re-run again" "$(cut -d' ' -f1-2 "$LAND_QUEUE/main-ci-reruns" 2>/dev/null)" "42 1"
expect_eq "net rerun: one gate run for both" "$(gate_runs)" 1
if grep -q -h -F "main's CI run 42 is red only from the network (Engineering contract references: IncompleteRead;Backend build and tests: HTTP 502/503/504)" "$CASE"/*.log; then
  ok "net rerun: says why it re-ran"; else fail "net rerun: wording: $(grep -h 'CI run 42' "$CASE"/*.log | head -3)"; fi
if grep -q -h -F "read by its id, it is green now" "$CASE"/*.log; then ok "net rerun: the lagging listing is read past by the run's id"; else fail "net rerun: lag wording"; fi

# A red that is not only the network is refused as before, and nothing is re-run.
new_case net_real
new_branch a a.txt
echo "failure 43" > "$CASE/verdict"
echo "completed failure 1" > "$GH_STUB/state"
echo "completed success 2" > "$GH_STUB/state-final"
printf '903\tBackend build and tests\n' > "$GH_STUB/jobs"
printf 'x\ty\t2026-11-11T07:50:07.5Z Connection reset by peer\nx\ty\t2026-11-11T07:50:08.5Z   Failed Backend.Tests.X.Y [3 ms]\n' > "$GH_STUB/job-903.log"
land a; A=$LAST_PID
expect_eq "net real: refused" "$(result_of "$A")" 2
expect_eq "net real: nothing re-run" "$(cat "$GH_STUB/reruns-called" 2>/dev/null || echo none)" none
summary_has a "net real: main-red, the run and why it is not the network" "[land] REFUSED main-red: a " \
  "[land]   main CI run: gh run view 43" "[land]   CI job 'Backend build and tests': not transient: an xUnit failure"

# A run land.sh re-ran once that is red again is refused, never re-run a second time.
new_case net_twice
new_branch a a.txt
echo "failure 44" > "$CASE/verdict"
echo "completed failure 2" > "$GH_STUB/state"
printf '904\tEngineering contract references\n' > "$GH_STUB/jobs"
printf 'x\ty\t2026-11-11T07:50:07.5Z IncompleteRead\n' > "$GH_STUB/job-904.log"
mkdir -p "$LAND_QUEUE"
echo "44 1 0" > "$LAND_QUEUE/main-ci-reruns"
land a; A=$LAST_PID
expect_eq "net twice: refused" "$(result_of "$A")" 2
expect_eq "net twice: not re-run again" "$(cat "$GH_STUB/reruns-called" 2>/dev/null || echo none)" none
summary_has a "net twice: says it was re-run once" "[land] REFUSED main-red: a " "re-run once for a network failure (from attempt 1)"

# ==== the summary of a red-alone branch: its tests, their first error lines, the known flakes ============
# f prints a flake line (a test that failed, then passed on one rerun): land.sh writes it to flakes.jsonl.
# r fails RTests, which f's flake line names, so r's summary marks it known flaky. Three trains print the flake:
# f r (red), f alone (green, lands), and r alone, stacked on a main that now holds f.
new_case summary_tests
new_branch f f.txt; new_branch r r.txt
( cd "$CASE/wt-f" || exit 1
  printf '[shard 1] \033[1m[gates] flake: db Backend.Tests.RTests.It_breaks\033[0m\n' > flake-f
  git add flake-f; git commit -q --amend --no-edit )
( cd "$CASE/wt-r" || exit 1
  printf '  Failed Backend.Tests.RTests.It_breaks [3 ms]\n  Error Message:\n   Assert.Contains() Failure: Item not found in collection\n' > fail-r
  printf '\033[1m[gates] 01:02:03 finished backend: FAIL (9s)\033[0m\n' >> fail-r
  git add fail-r; git commit -q --amend --no-edit )
queue_in_order f r
expect_eq "summary tests: r is refused, f lands" "$codes" 02
summary_has r "summary tests: the failing test with its first error line, the gates, known flaky" \
  "[land] REFUSED red: r " "[land]   culprit: yes (red alone)" "[land]   failed gates: backend, db" \
  "[land]   failing tests (first error line each):" \
  "[land]     Backend.Tests.RTests.It_breaks — Assert.Contains() Failure: Item not found in collection" \
  "[land]   known flaky (seen in flakes.jsonl): Backend.Tests.RTests.It_breaks"
expect_eq "summary tests: the same summary in r's history line" "$(history_summary r)" \
  "red|yes (red alone)|backend,db|Backend.Tests.RTests.It_breaks|Backend.Tests.RTests.It_breaks"
expect_eq "flakes: one line per flake per train, with its gate, test, lead, attempt and log" "$(python3 -c '
import json, os, sys
q = sys.argv[1]
p = os.path.join(q, "flakes.jsonl")
fl = [json.loads(x) for x in open(p)] if os.path.exists(p) else []
print(len(fl), sorted({(x["v"], x["gate"], x["test"]) for x in fl}),
      all(os.path.basename(x["log"]) == "train-%d-%d.log" % (x["lead"], x["attempt"]) for x in fl))' "$LAND_QUEUE")" \
  "3 [(1, 'db', 'Backend.Tests.RTests.It_breaks')] True"

# ---- the branch changes land on is a setting, not `main` ----------------------------------------------
# A team that lands on `dev` and promotes dev -> test -> prod: the train stacks on origin/dev, asks for
# dev's CI state and pushes to dev. `main` is another branch and nothing reaches it.
new_case target_dev
(
  cd "$CASE/main" || exit 1
  mkdir -p .claude
  printf '{ "main_branch": "dev" }\n' > .claude/dev-kit.json
  git add .claude/dev-kit.json
  git commit -q -m "this repository lands on dev"
  git push -q origin HEAD:refs/heads/dev
  git fetch -q origin
)
for name in a b; do
  git -C "$CASE/main" worktree add -q -b "$name" "$CASE/wt-$name" origin/dev
  ( cd "$CASE/wt-$name" && git config user.email t@example.invalid && git config user.name t &&
    echo "$name" > "$name.txt" && git add "$name.txt" && git commit -q -m "$name

Change-Class: REFACTOR" )
done
queue_in_order a b
on_branch() { git -C "$CASE/origin.git" log "$1" --format=%s | grep -c -x -F "$2"; }
expect_eq "target dev: both land" "$codes" 00
expect_eq "target dev: one gate run" "$(gate_runs)" 1
expect_eq "target dev: both are on dev" "$(on_branch dev a)$(on_branch dev b)" 11
expect_eq "target dev: nothing reached main" "$(on_branch main a)$(on_branch main b)" 00
expect_eq "target dev: a landed worktree ends on dev's tip" "$(git -C "$CASE/wt-a" rev-parse HEAD)" "$(git -C "$CASE/origin.git" rev-parse dev)"
if grep -q -h -F "landed on dev in" "$CASE"/a.log; then ok "target dev: the landing names the branch it landed on"; else fail "target dev: wording: $(tail -n 3 "$CASE/a.log")"; fi
git -C "$CASE/main" worktree add -q -B dev "$CASE/wt-dev" origin/dev
( cd "$CASE/wt-dev" && bash scripts/landing/land.sh > "$CASE/on-dev.log" 2>&1 ); rc=$?
expect_eq "target dev: land.sh refuses to run from dev itself" "$rc" 2

echo
if [[ "$FAILS" -gt 0 ]]; then
  echo "[land-train] $FAILS case(s) failed"
  exit 1
fi
echo "[land-train] all passed"
