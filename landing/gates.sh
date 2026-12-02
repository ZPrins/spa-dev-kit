#!/usr/bin/env bash
#
# Run the project's gates: what must be green before a change reaches `main`.
#
# land.sh calls this twice: `gates.sh --quick` on the branch before it joins the queue, and `gates.sh` once
# per train, in the train's worktree. You can run either by hand, from anywhere in the repository.
#
# WHAT A GATE IS. One line of gates.conf, beside this file:
#
#     name | when | paths | command
#
#   name     one word; it is what a refusal names ("failed gates: backend").
#   when     `quick` = fast enough to run before the wait (it also runs in the full set); `full` = the rest.
#   paths    comma-separated path prefixes this gate is about. Only land-blame.py reads them, to guess which
#            branch of a red train to try alone first. They never decide whether a gate runs.
#   command  run with `bash -c` from the top of the repository. Exit 0 is green.
#
# WHAT RUNS. Every gate, every time -- except that a change touching only documentation (every changed
# path ends in .md or .txt, or is under docs/) runs the `quick` gates alone. GATES_ALL=1 turns that off.
# A change this script cannot measure against origin/main is treated as code.
#
# WHAT IT PRINTS, which land-summary.py, land-blame.py and land-record.py read:
#     [gates] HH:MM:SS finished <name>: pass|FAIL (Ns)      as each gate ends
#     the whole output of a gate that failed (a green gate's output is kept out of the log)
#     [gates] summary, then one `  <name>  pass|FAIL (Ns)` line per gate
# A command that reruns a failed test and sees it pass may print `[gates] flake: <name> <test name>`;
# land.sh keeps those, and later refusals say which failing tests were flaky before.
#
#   bash scripts/landing/gates.sh            every gate
#   bash scripts/landing/gates.sh --quick    the quick gates
#   bash scripts/landing/gates.sh --only backend,frontend
#   bash scripts/landing/gates.sh --list     what would run, and why
#
# GATES_JOBS (default 1) is how many gates run at once: raise it only when no two gates build into the same
# folders (two `dotnet test` runs of one solution do). GATES_VERBOSE=1 prints green output too.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
CONF="${GATES_CONF:-$HERE/gates.conf}"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null)" || { echo "[gates] $HERE is not inside a git repository" >&2; exit 2; }
cd "$ROOT" || exit 2

QUICK=0; LIST=0; ONLY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --quick) QUICK=1; shift ;;
    --list) LIST=1; shift ;;
    --only) ONLY="${2:-}"; shift 2 || { echo "[gates] --only takes a comma-separated list of gate names" >&2; exit 2; } ;;
    *) echo "[gates] unknown argument '$1' (--quick, --only a,b, --list)" >&2; exit 2 ;;
  esac
done
[[ -f "$CONF" ]] || { echo "[gates] no gates.conf at $CONF: nothing is declared, so nothing can be shown green" >&2; exit 2; }

NAMES=(); WHENS=(); COMMANDS=()
while IFS= read -r line || [[ -n "$line" ]]; do
  [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
  IFS='|' read -r name when _paths command <<<"$line"
  name="$(xargs <<<"$name")"; when="$(xargs <<<"$when")"
  command="${command#"${command%%[![:space:]]*}"}"
  if [[ ! "$name" =~ ^[A-Za-z0-9_]+$ || ! "$when" =~ ^(quick|full)$ || -z "$command" ]]; then
    echo "[gates] gates.conf: cannot read this line (name | quick or full | paths | command): $line" >&2
    exit 2
  fi
  NAMES+=("$name"); WHENS+=("$when"); COMMANDS+=("$command")
done < "$CONF"
[[ "${#NAMES[@]}" -gt 0 ]] || { echo "[gates] gates.conf declares no gate: nothing can be shown green" >&2; exit 2; }

# The branch changes land on: what land.sh passes, else "main_branch" in .claude/dev-kit.json, else main.
MAIN="${LAND_MAIN_BRANCH:-}"
if [[ -z "$MAIN" && -f "$HERE/land-env.sh" && -f "$HERE/land-checks.py" ]]; then
  MAIN="$( . "$HERE/land-env.sh" >/dev/null 2>&1 && python3 "$HERE/land-checks.py" config main_branch 2>/dev/null )"
fi
MAIN="${MAIN:-main}"

# Documentation only? Decided on what the change touches against origin/$MAIN; unknown is code.
CHANGE="code"; WHY="could not be measured against origin/$MAIN"
if base="$(git merge-base "origin/$MAIN" HEAD 2>/dev/null)"; then
  changed="$(git diff --name-only "$base" HEAD 2>/dev/null; git diff --name-only HEAD 2>/dev/null)"
  first_code="$(grep -v -E '(\.md|\.txt)$|^docs/' <<<"$changed" | grep -m1 .)"
  if [[ -z "$(grep -m1 . <<<"$changed")" ]]; then WHY="no change against origin/$MAIN"
  elif [[ -n "$first_code" ]]; then WHY="changes $first_code"
  else CHANGE="docs"; WHY="every changed path is documentation"
  fi
fi
[[ "${GATES_ALL:-}" == 1 && "$CHANGE" == docs ]] && { CHANGE="code"; WHY="GATES_ALL=1"; }
echo "[gates] change vs origin/$MAIN: $CHANGE ($WHY)"

RUN=()
for i in "${!NAMES[@]}"; do
  if [[ -n "$ONLY" ]]; then
    [[ ",$ONLY," == *",${NAMES[$i]},"* ]] && RUN+=("$i")
  elif [[ "$QUICK" == 1 || "$CHANGE" == docs ]]; then
    [[ "${WHENS[$i]}" == quick ]] && RUN+=("$i")
  else
    RUN+=("$i")
  fi
done
if [[ -n "$ONLY" ]]; then
  for want in ${ONLY//,/ }; do
    [[ " ${NAMES[*]} " == *" $want "* ]] || { echo "[gates] --only names '$want', which gates.conf does not declare" >&2; exit 2; }
  done
fi
names=""; for i in "${RUN[@]:-}"; do [[ -n "$i" ]] && names+="${NAMES[$i]} "; done
echo "[gates] gates: ${names:-none}"
[[ "$LIST" == 1 ]] && exit 0
[[ "${#RUN[@]}" -gt 0 ]] || { echo "[gates] nothing to run"; exit 0; }

OUT="$(mktemp -d "${TMPDIR:-/tmp}/gates.XXXXXX")" || exit 2
trap 'rm -rf "$OUT"' EXIT
JOBS="${GATES_JOBS:-1}"; [[ "$JOBS" =~ ^[1-9][0-9]*$ ]] || JOBS=1

run_gate() {  # index: runs it, writes its result, prints its line (and its output when it failed)
  local i="$1" name="${NAMES[$1]}" start=$SECONDS rc verdict
  bash -c "${COMMANDS[$i]}" > "$OUT/$name.log" 2>&1 < /dev/null
  rc=$?
  if [[ "$rc" == 0 ]]; then verdict=pass; else verdict=FAIL; fi
  echo "$verdict $(( SECONDS - start ))" > "$OUT/$name.result"
  {
    if [[ "$verdict" == FAIL || "${GATES_VERBOSE:-}" == 1 ]]; then
      echo "[gates] ---- output of $name (exit $rc) ----"
      cat "$OUT/$name.log"
      echo "[gates] ---- end of $name ----"
    fi
    printf '\033[1m[gates] %s finished %s: %s (%ss)\033[0m\n' "$(date +%H:%M:%S)" "$name" "$verdict" "$(( SECONDS - start ))"
  } > "$OUT/$name.print"
  # One write, so two gates ending together do not interleave their lines.
  cat "$OUT/$name.print"
}

running=0
for i in "${RUN[@]}"; do
  if [[ "$running" -ge "$JOBS" ]]; then wait -n; running=$(( running - 1 )); fi
  echo "[gates] $(date +%H:%M:%S) started ${NAMES[$i]}: ${COMMANDS[$i]}"
  run_gate "$i" &
  running=$(( running + 1 ))
done
wait

FAILED=0
printf '\n\033[1m[gates] summary\033[0m\n'
for i in "${RUN[@]}"; do
  name="${NAMES[$i]}"
  if read -r verdict secs < "$OUT/$name.result" 2>/dev/null; then :; else verdict=FAIL; secs="?"; fi
  [[ "$verdict" == pass ]] || FAILED=1
  printf '  %-12s %s (%ss)\n' "$name" "$verdict" "$secs"
done
exit "$FAILED"
