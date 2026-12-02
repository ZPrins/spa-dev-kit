#!/usr/bin/env bash
#
# Self-test of promote.sh, on throwaway git repositories. Nothing here touches this repository or GitHub:
# each case builds a bare `origin`, gives a clone the promote.sh beside this file, and stands in for `gh`.
# It runs on Linux and in Git Bash on Windows.
#
# The chain under test is named develop -> staging -> live on purpose: no branch name is built in.
#
#   bash scripts/landing/check-promote.sh

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=land-env.sh
. "$HERE/land-env.sh"
HERE="$(native "$HERE")"
WORK="$(native "$(mktemp -d)")"
FAILS=0
trap 'rm -rf "$WORK"' EXIT

ok()   { echo "ok    $1"; }
fail() { echo "FAIL  $1"; FAILS=$((FAILS + 1)); }
expect_eq() { if [[ "$2" == "$3" ]]; then ok "$1"; else fail "$1 (expected '$3', got '$2')"; fi; }
expect_has() { if grep -q -F -- "$3" <<<"$2"; then ok "$1"; else fail "$1 (no '$3' in: $(tail -n 3 <<<"$2" | tr '\n' '|'))"; fi; }

CHAIN_JSON='{ "main_branch": "develop", "promotion_chain": ["develop", "staging", "live"] }'

new_case() {
  CASE="$WORK/$1"
  mkdir -p "$CASE/bin"
  git init -q --bare -b develop "$CASE/origin.git"
  git clone -q "$CASE/origin.git" "$CASE/repo" 2>/dev/null
  (
    cd "$CASE/repo" || exit 1
    git config user.email t@example.invalid
    git config user.name t
    git checkout -q -b develop 2>/dev/null
    mkdir -p scripts/landing .claude
    cp "$HERE/promote.sh" "$HERE/land-env.sh" "$HERE/land-checks.py" "$HERE/.gitattributes" scripts/landing/
    printf '%s\n' "$CHAIN_JSON" > .claude/dev-kit.json
    echo base > base.txt
    git add scripts .claude base.txt
    git commit -q -m base
    git push -q origin develop
  )
  # `gh run list ... --commit SHA`, as promote.sh calls it: prints what $CI_STATE holds, "<status> <conclusion> <id>".
  cat > "$CASE/bin/gh" <<'EOF'
#!/usr/bin/env bash
case "$1 $2" in
  "run list") echo "$*" >> "$GH_CALLS"; cat "$CI_STATE" ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
EOF
  chmod +x "$CASE/bin/gh"
  export CI_STATE="$CASE/ci-state" GH_CALLS="$CASE/gh-calls"
  echo "completed success 77" > "$CI_STATE"
  : > "$GH_CALLS"
  export PATH="$(posix "$CASE/bin"):$ORIGINAL_PATH"
}

# change NAME: one more commit on develop, pushed.
change() { ( cd "$CASE/repo" && git checkout -q develop && echo "$1" > "$1.txt" && git add "$1.txt" && git commit -q -m "$1" && git push -q origin develop ); }
# promote ARGS...: runs promote.sh; its output is in $out, its exit status in $rc.
promote() { out="$(cd "$CASE/repo" && bash scripts/landing/promote.sh "$@" 2>&1)"; rc=$?; out="$(sed 's/\x1b\[[0-9;]*m//g' <<<"$out")"; }
tip() { git -C "$CASE/origin.git" rev-parse -q --verify "refs/heads/$1" 2>/dev/null || echo none; }
tags() { git -C "$CASE/origin.git" tag -l "promoted/$1/*" | wc -l | tr -d ' '; }
config() { printf '%s\n' "$1" > "$CASE/repo/.claude/dev-kit.json"; }

ORIGINAL_PATH="$PATH"

# ---- the first promotion creates the branch, on a green CI run -------------------------------------------
new_case first
promote --status
expect_has "status: a branch that was never promoted to" "$out" "staging: not on origin yet"
promote staging
expect_eq "first: exits 0" "$rc" 0
expect_eq "first: staging is created at develop's tip" "$(tip staging)" "$(tip develop)"
expect_eq "first: one record" "$(tags staging)" 1
expect_has "first: the record names the CI run" "$(git -C "$CASE/origin.git" for-each-ref 'refs/tags/promoted/staging/*' --format='%(contents)')" "CI: run 77 on develop, success"
expect_has "first: it asked CI about that commit on develop" "$(cat "$GH_CALLS")" "--branch develop"
expect_has "first: ...by its sha" "$(cat "$GH_CALLS")" "--commit $(tip develop)"
expect_has "first: it says what comes next" "$out" "promote.sh live   [gate: sign-off]"
promote staging
expect_eq "again: nothing to do exits 0" "$rc" 0
expect_has "again: and says so" "$out" "nothing to do: staging is already at"
expect_eq "again: no second record" "$(tags staging)" 1

# ---- the CI gate ------------------------------------------------------------------------------------------
new_case ci_gate
promote staging; change one; before="$(tip staging)"
echo "completed failure 78" > "$CI_STATE"; promote staging
expect_eq "ci red: refused" "$rc" 2
expect_has "ci red: says why" "$out" "concluded 'failure' (gh run view 78)"
echo "in_progress  79" > "$CI_STATE"; promote staging
expect_eq "ci running: refused" "$rc" 2
expect_has "ci running: says why" "$out" "has not finished"
echo "none" > "$CI_STATE"; promote staging
expect_eq "no ci run: refused" "$rc" 2
expect_has "no ci run: says why" "$out" "there is no CI run for"
expect_eq "ci gate: staging did not move through any of it" "$(tip staging)" "$before"
echo "completed success 80" > "$CI_STATE"; promote staging
expect_eq "ci green: promoted" "$rc$(tip staging)" "0$(tip develop)"
config '{ "main_branch": "develop", "promotion_chain": ["develop", "staging", "live"], "land_main_ci": false }'
change two; promote staging
expect_eq "no hosted ci at all: a ci gate cannot be met" "$rc" 2
expect_has "no hosted ci at all: says what to set" "$out" "\"promotion_gates\""

# ---- the sign-off gate ------------------------------------------------------------------------------------
new_case signoff
promote staging
promote live
expect_eq "sign-off: refused without one" "$rc" 2
expect_has "sign-off: says what is needed" "$out" "--sign-off \"<what was approved, by whom, when>\""
promote live --sign-off "ok"
expect_eq "sign-off: a word is not a sign-off" "$rc" 2
expect_eq "sign-off: live was not created" "$(tip live)" none
calls_before="$(wc -l < "$GH_CALLS" | tr -d ' ')"
promote live --sign-off "UAT round 3 passed, approved by Sam Okafor, 3 March"
expect_eq "sign-off: promoted" "$rc$(tip live)" "0$(tip staging)"
expect_has "sign-off: the record carries the approver's words" "$(git -C "$CASE/origin.git" for-each-ref 'refs/tags/promoted/live/*' --format='%(contents)')" "Sign-Off: UAT round 3 passed, approved by Sam Okafor, 3 March"
expect_eq "sign-off: a sign-off gate does not ask CI" "$(wc -l < "$GH_CALLS" | tr -d ' ')" "$calls_before"

# ---- only forward, only what the branch before has ----------------------------------------------------------
new_case forward
promote staging
change one; first="$(tip develop)"; change two
promote staging --commit "$first"
expect_eq "--commit: staging moves to the commit named, not the tip" "$rc$(tip staging)" "0$first"
promote staging --commit "$(git -C "$CASE/repo" rev-parse "$first^")"
expect_eq "backwards: refused" "$rc" 2
expect_has "backwards: says why" "$out" "already ahead"
( cd "$CASE/repo" && git checkout -q -b side "$first" && echo side > side.txt && git add side.txt && git commit -q -m side )
promote staging --commit "$(git -C "$CASE/repo" rev-parse side)"
expect_eq "a commit that is not on develop: refused" "$rc" 2
expect_has "a commit that is not on develop: says why" "$out" "is not on origin/develop"
expect_eq "forward: staging is where the one good promotion left it" "$(tip staging)" "$first"
# Someone pushes to staging by hand: it now holds a commit develop does not have.
( cd "$CASE/repo" && git checkout -q -B hand "$(tip staging)" && echo hot > hot.txt && git add hot.txt && git commit -q -m "hotfix by hand" && git push -q origin hand:staging )
by_hand="$(tip staging)"
promote staging
expect_eq "changed by hand: refused" "$rc" 2
expect_has "changed by hand: says so" "$out" "holds commits that develop does not have"
expect_eq "changed by hand: never overwritten" "$(tip staging)" "$by_hand"
promote --status
expect_has "status: shows the branch that was changed by hand" "$out" "HOLDS COMMITS develop DOES NOT HAVE"

# ---- what is and is not in the chain -------------------------------------------------------------------------
new_case chain
promote develop
expect_eq "the landing branch: refused" "$rc" 2
expect_has "the landing branch: says where promotion starts" "$out" "promotion starts at 'staging'"
promote prod
expect_eq "a branch outside the chain: refused" "$rc" 2
expect_has "a branch outside the chain: names the chain" "$out" "(develop staging live)"
promote
expect_eq "no branch named: refused" "$rc" 2
promote staging --dry-run
expect_eq "dry run: exits 0 and moves nothing" "$rc$(tip staging)$(tags staging)" "0none0"
config '{ "main_branch": "develop" }'
promote staging
expect_eq "no chain set: refused" "$rc" 2
expect_has "no chain set: says what to add" "$out" "\"promotion_chain\": [\"develop\", \"test\", \"prod\"]"
config '{ "main_branch": "main", "promotion_chain": ["develop", "staging"] }'
promote staging
expect_eq "a chain that does not start where changes land: refused" "$rc" 2
expect_has "...and says so" "$out" "must be the one changes land on"

# ---- a gate of the team's own choosing ---------------------------------------------------------------------
new_case gates
config '{ "main_branch": "develop", "promotion_chain": ["develop", "staging", "live"], "promotion_gates": { "staging": "none", "live": "ci+sign-off" } }'
echo "completed failure 90" > "$CI_STATE"
promote staging
expect_eq "gate none: promotes whatever CI says" "$rc$(tip staging)" "0$(tip develop)"
expect_eq "gate none: does not ask CI" "$(wc -l < "$GH_CALLS" | tr -d ' ')" 0
promote live --sign-off "UAT passed, approved by Sam Okafor, 3 March"
expect_eq "gate ci+sign-off: a sign-off does not make up for red CI" "$rc" 2
expect_has "gate ci+sign-off: it asks CI about the branch before, staging" "$(cat "$GH_CALLS")" "--branch staging"
echo "completed success 91" > "$CI_STATE"
promote live
expect_eq "gate ci+sign-off: green CI does not make up for a missing sign-off" "$rc" 2
promote live --sign-off "UAT passed, approved by Sam Okafor, 3 March"
expect_eq "gate ci+sign-off: both, and it is promoted" "$rc$(tip live)" "0$(tip staging)"
config '{ "main_branch": "develop", "promotion_chain": ["develop", "staging"], "promotion_gates": { "staging": "whenever" } }'
change one; promote staging
expect_eq "an unknown gate: refused" "$rc" 2

echo
if [[ "$FAILS" -gt 0 ]]; then
  echo "[promote] $FAILS case(s) failed"
  exit 1
fi
echo "[promote] all passed"
