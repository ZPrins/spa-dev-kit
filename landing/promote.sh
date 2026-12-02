#!/usr/bin/env bash
#
# Promote: move the next branch of the chain forward to a commit the branch before it already has.
#
# WHY THIS EXISTS
#
# A team that lands on one branch and releases from others (dev -> test -> prod, or whatever it calls
# them) needs the later branches to hold exactly what was tested on the earlier one. A merge, a
# cherry-pick or a push typed by hand can each put something on `prod` that `test` never saw. So the
# later branches never receive commits of their own: they only ever move FORWARD, to a commit that is
# already on the branch before them, and only when that step's condition is met.
#
# THE CHAIN is a setting, in .claude/dev-kit.json. The names are yours:
#
#     "main_branch": "dev",
#     "promotion_chain": ["dev", "test", "prod"],
#     "promotion_gates": { "test": "ci", "prod": "sign-off" }
#
#   The first branch is the one changes land on (land.sh), so it must be "main_branch".
#   Each later branch has a gate, the condition for moving it:
#     ci            the hosted CI run for that commit, on the branch before, concluded success
#     sign-off      a person approved it: --sign-off "<what was approved, by whom, when>"
#     ci+sign-off   both
#     none          nothing but the rules below
#   Not named: "ci" for the second branch of the chain, "sign-off" for every branch after it.
#
# WHAT IT DOES
#
#   1. Finds the branch before the one you name; that is where the commit comes from.
#   2. Refuses unless the commit (--commit, else the tip of the branch before) is on the branch before,
#      and the target can reach it by moving forward only. A target that holds a commit the earlier
#      branch lacks was changed by hand; that is refused, never overwritten.
#   3. Checks the gate.
#   4. Pushes the commit to the target (fast-forward; never forced), and records the promotion as an
#      annotated tag, promoted/<target>/<UTC time>-<short sha>, whose message carries the sign-off and
#      the CI run. The record travels with the repository and needs no extra commit.
#
# An agent never writes a sign-off of its own: the person gives it, and the line records what they said.
# The `ci-green-guard` hook asks the user before any promotion and refuses a push to a later branch of
# the chain typed by hand.
#
# Usage:
#   bash scripts/landing/promote.sh <target branch> [--commit SHA] [--sign-off "TEXT"] [--dry-run]
#   bash scripts/landing/promote.sh --status        where each branch of the chain is
#   bash scripts/landing/check-promote.sh           this script's self-test, on throwaway repositories

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=land-env.sh
. "$HERE/land-env.sh"       # python3 and `native` paths, the same on Linux and in Git Bash on Windows
HERE="$(native "$HERE")"
git -C "$HERE" rev-parse --show-toplevel >/dev/null 2>&1 || { echo "[promote] REFUSED: $HERE is not inside a git repository" >&2; exit 2; }
REL="$(git -C "$HERE" rev-parse --show-prefix)"; REL="${REL%/}"; REL="${REL:-.}"     # where these scripts are, from the top
cd "$(git -C "$HERE" rev-parse --show-toplevel)" || exit 2

say() { printf '\033[1m[promote] %s\033[0m\n' "$*"; }
die() { echo "[promote] REFUSED: $*" >&2; exit 2; }
setting() { python3 "$HERE/land-checks.py" config "$1" 2>/dev/null; }

MAIN="$(setting main_branch)"; MAIN="${MAIN:-main}"
mapfile -t CHAIN < <(setting promotion_chain)
CI_WORKFLOW="$(setting ci_workflow)"; CI_WORKFLOW="${CI_WORKFLOW##*/}"; CI_WORKFLOW="${CI_WORKFLOW:-ci.yml}"

[[ "${#CHAIN[@]}" -ge 2 ]] ||
  die "no promotion chain is set. Add to .claude/dev-kit.json, with your own branch names: \"promotion_chain\": [\"$MAIN\", \"test\", \"prod\"]"
[[ "${CHAIN[0]}" == "$MAIN" ]] ||
  die "the chain starts at '${CHAIN[0]}', but changes land on '$MAIN' (\"main_branch\"). The first branch of \"promotion_chain\" must be the one changes land on."
for i in "${!CHAIN[@]}"; do
  for j in "${!CHAIN[@]}"; do
    [[ "$i" -lt "$j" && "${CHAIN[$i]}" == "${CHAIN[$j]}" ]] && die "'${CHAIN[$i]}' is in the promotion chain twice"
  done
done

gate_of() {  # the gate of the branch at index $1 of the chain
  local name="${CHAIN[$1]}" line gate=""
  while IFS= read -r line; do
    [[ "${line%%=*}" == "$name" ]] && gate="${line#*=}"
  done < <(setting promotion_gates)
  if [[ -z "$gate" ]]; then
    if [[ "$1" == 1 ]]; then gate="ci"; else gate="sign-off"; fi
  fi
  echo "$gate"
}

tip_of() { git rev-parse -q --verify "refs/remotes/origin/$1^{commit}" 2>/dev/null; }

if [[ "${1:-}" == "--status" ]]; then
  git fetch -q origin 2>/dev/null || die "could not fetch origin"
  prev=""
  for i in "${!CHAIN[@]}"; do
    b="${CHAIN[$i]}"; t="$(tip_of "$b")"
    if [[ -z "$t" ]]; then
      line="$b: not on origin yet"
    elif [[ -z "$prev" ]]; then
      line="$b: ${t:0:8}  (changes land here)"
    elif [[ "$t" == "$prev" ]]; then
      line="$b: ${t:0:8}  up to date with ${CHAIN[$((i - 1))]}  [gate: $(gate_of "$i")]"
    elif git merge-base --is-ancestor "$t" "$prev" 2>/dev/null; then
      line="$b: ${t:0:8}  $(git rev-list --count "$t..$prev") commit(s) behind ${CHAIN[$((i - 1))]}  [gate: $(gate_of "$i")]"
    else
      line="$b: ${t:0:8}  HOLDS COMMITS ${CHAIN[$((i - 1))]} DOES NOT HAVE: it was changed by hand"
    fi
    echo "$line"
    [[ -n "$t" ]] && prev="$t"
  done
  exit 0
fi

TARGET=""; COMMIT=""; SIGNOFF=""; DRY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --commit) COMMIT="${2:-}"; shift 2 || die "--commit takes a commit" ;;
    --sign-off) SIGNOFF="${2:-}"; shift 2 || die "--sign-off takes the approval, in quotes" ;;
    --dry-run) DRY=1; shift ;;
    -*) die "unknown option '$1' (--commit SHA, --sign-off \"TEXT\", --dry-run, --status)" ;;
    *) [[ -z "$TARGET" ]] || die "name one branch to promote to, not '$TARGET' and '$1'"
       TARGET="$1"; shift ;;
  esac
done
[[ -n "$TARGET" ]] || die "name the branch to promote to: one of ${CHAIN[*]:1}"

INDEX=-1
for i in "${!CHAIN[@]}"; do [[ "${CHAIN[$i]}" == "$TARGET" ]] && INDEX="$i"; done
[[ "$INDEX" -ge 0 ]] || die "'$TARGET' is not in the promotion chain (${CHAIN[*]})"
[[ "$INDEX" -ge 1 ]] || die "'$TARGET' is where changes land (bash $REL/land.sh puts them there); promotion starts at '${CHAIN[1]}'"
SOURCE="${CHAIN[$((INDEX - 1))]}"
GATE="$(gate_of "$INDEX")"
case "$GATE" in ci|sign-off|ci+sign-off|none) ;; *) die "the gate of '$TARGET' is '$GATE'; it must be ci, sign-off, ci+sign-off or none" ;; esac

# ---- 1. the commit, and that the target can only move forward to it -----------------------------------
git fetch -q origin "$SOURCE" || die "could not fetch origin/$SOURCE"
git fetch -q origin "$TARGET" 2>/dev/null     # it may not exist yet: the first promotion creates it
SOURCE_TIP="$(tip_of "$SOURCE")"
[[ -n "$SOURCE_TIP" ]] || die "origin has no branch '$SOURCE'"
if [[ -n "$COMMIT" ]]; then
  SHA="$(git rev-parse -q --verify "$COMMIT^{commit}" 2>/dev/null)" || die "'$COMMIT' is not a commit here"
else
  SHA="$SOURCE_TIP"
fi
git merge-base --is-ancestor "$SHA" "$SOURCE_TIP" ||
  die "${SHA:0:8} is not on origin/$SOURCE. Only what is on '$SOURCE' can be promoted to '$TARGET'."
TARGET_TIP="$(tip_of "$TARGET")"
if [[ -n "$TARGET_TIP" ]]; then
  if [[ "$TARGET_TIP" == "$SHA" ]]; then
    say "nothing to do: $TARGET is already at ${SHA:0:8}"
    exit 0
  fi
  if ! git merge-base --is-ancestor "$TARGET_TIP" "$SHA"; then
    if git merge-base --is-ancestor "$SHA" "$TARGET_TIP"; then
      die "$TARGET (${TARGET_TIP:0:8}) is already ahead of ${SHA:0:8}. A promotion only moves a branch forward."
    fi
    die "$TARGET (${TARGET_TIP:0:8}) holds commits that $SOURCE does not have, so it cannot move forward to ${SHA:0:8}. Something was put on '$TARGET' by hand. Land that change on '$MAIN' and promote it, or tell the user; this script never overwrites a branch."
  fi
  COUNT="$(git rev-list --count "$TARGET_TIP..$SHA")"
else
  COUNT="$(git rev-list --count "$SHA")"
fi
say "$SOURCE -> $TARGET: ${SHA:0:8} ($COUNT commit(s)), gate: $GATE"

# ---- 2. the gate ----------------------------------------------------------------------------------------
CI_NOTE=""
if [[ "$GATE" == ci* ]]; then
  [[ "$(setting land_main_ci)" != off ]] ||
    die "the gate of '$TARGET' is '$GATE', but this repository has no hosted CI to ask (\"land_main_ci\": false). Give '$TARGET' the gate \"sign-off\" or \"none\" in \"promotion_gates\"."
  runs="$(gh run list --branch "$SOURCE" --workflow "$CI_WORKFLOW" --commit "$SHA" --limit 20 \
            --json conclusion,status,databaseId \
            --jq '[.[] | select(.conclusion != "cancelled" and .conclusion != "skipped")][0] | if . == null then "none" else "\(.status) \(.conclusion) \(.databaseId)" end')" ||
    die "could not read the CI state of ${SHA:0:8} from GitHub, so it is not known to be green"
  read -r status conclusion run_id <<<"$runs"
  case "$status $conclusion" in
    "completed success") CI_NOTE="CI: run $run_id on $SOURCE, success" ;;
    "none "*|" "*) die "there is no CI run for ${SHA:0:8} on '$SOURCE'. '$TARGET' only takes a commit whose own CI run is green; wait for it, or promote a commit that has one (--commit)." ;;
    completed*) die "the CI run for ${SHA:0:8} on '$SOURCE' concluded '$conclusion' (gh run view $run_id). '$TARGET' only takes a commit whose CI run is green." ;;
    *) die "the CI run for ${SHA:0:8} on '$SOURCE' has not finished ($status; gh run view $run_id). Promote once it is green." ;;
  esac
  say "$CI_NOTE"
fi
if [[ "$GATE" == *sign-off ]]; then
  [[ -n "${SIGNOFF// /}" ]] ||
    die "'$TARGET' needs a sign-off: --sign-off \"<what was approved, by whom, when>\". The person who approved gives it; an agent does not write one of its own."
  [[ "${#SIGNOFF}" -ge 12 ]] ||
    die "the sign-off '$SIGNOFF' does not say what was approved, by whom and when"
fi

# ---- 3. move the branch, and write it down ----------------------------------------------------------------
if [[ "$DRY" == 1 ]]; then
  say "dry run: would move $TARGET to ${SHA:0:8} and record it"
  exit 0
fi
TAG="promoted/$TARGET/$(date -u +%Y%m%dT%H%M%SZ)-${SHA:0:8}"
MESSAGE="Promoted ${SHA} from $SOURCE to $TARGET

Gate: $GATE
${CI_NOTE:+$CI_NOTE
}${SIGNOFF:+Sign-Off: $SIGNOFF
}Previous $TARGET: ${TARGET_TIP:-none}"
git tag -a "$TAG" "$SHA" -m "$MESSAGE" || die "could not write the record of this promotion (tag $TAG)"
# One push for both: the branch moves and its record arrives together, or neither does.
if ! git push -q --atomic origin "$SHA:refs/heads/$TARGET" "refs/tags/$TAG" 2>/dev/null; then
  git tag -d "$TAG" >/dev/null 2>&1
  die "the push to '$TARGET' was refused. It moved while this ran, or you may not push to it; nothing was changed. Run it again."
fi
say "promoted: $TARGET is now at ${SHA:0:8} (was ${TARGET_TIP:0:8}); recorded as $TAG"
NEXT_INDEX=$((INDEX + 1))
if [[ "$NEXT_INDEX" -lt "${#CHAIN[@]}" ]]; then
  echo "    Next in the chain: bash $REL/promote.sh ${CHAIN[$NEXT_INDEX]}   [gate: $(gate_of "$NEXT_INDEX")]"
fi
