#!/usr/bin/env bash
#
# Copy the kit's files into a repository of your own.
#
#   bash install.sh <path to your repository> [--landing] [--contracts] [--claude-md] [--skills] [--all]
#                                             [--force] [--no-fetch]
#
#   --landing    scripts/landing/         the landing train and the gate runner
#   --contracts  docs/contracts/          the thirteen engineering contracts
#   --claude-md  CLAUDE.md                the entry point that routes a session to the contracts
#   --skills     skills-lock.json         the list of third-party skills, and the skills themselves:
#                .agents/skills/          fetched with `npx skills install` (needs Node.js and the network)
#                .claude/skills/
#   --all        all four (the default when no part is named)
#   --force      overwrite a file that already exists and differs
#   --no-fetch   copy the list of skills only; download nothing
#
# It also writes .claude/dev-kit.json (the settings file) when there is none.
#
# The skills are the one thing it downloads: fourteen skills from the two public repositories the list
# names, at the commits the list pins. Without Node.js, or with no network, the rest is still installed and
# the last lines say how to fetch the skills later.
#
# What it never does: commit, push, install a Claude Code plugin, or touch a file outside the repository
# you name. A file that already exists with different content is left alone and listed, unless --force.
# The plugins are installed from inside Claude Code; the last lines printed say how.

set -uo pipefail

KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TARGET=""; FORCE=0; FETCH=1; PARTS=()
for arg in "$@"; do
  case "$arg" in
    --landing|--contracts|--claude-md|--skills) PARTS+=("${arg#--}") ;;
    --all) PARTS=(landing contracts claude-md skills) ;;
    --force) FORCE=1 ;;
    --no-fetch) FETCH=0 ;;
    -h|--help) sed -n '2,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "[install] unknown option '$arg' (see --help)" >&2; exit 2 ;;
    *) [[ -z "$TARGET" ]] || { echo "[install] more than one repository named: '$TARGET' and '$arg'" >&2; exit 2; }
       TARGET="$arg" ;;
  esac
done
[[ -n "$TARGET" ]] || { echo "[install] name the repository to install into: bash install.sh <path> (see --help)" >&2; exit 2; }
[[ "${#PARTS[@]}" -gt 0 ]] || PARTS=(landing contracts claude-md skills)
TARGET="$(cd "$TARGET" 2>/dev/null && git rev-parse --show-toplevel 2>/dev/null)" ||
  { echo "[install] that path is not inside a git repository" >&2; exit 2; }
[[ "$TARGET" != "$KIT" ]] || { echo "[install] that is the kit itself; name your own repository" >&2; exit 2; }

COPIED=0; SAME=0; KEPT=()
# put SOURCE DEST-RELATIVE: copies one file, keeping an existing different one unless --force.
put() {
  local src="$1" rel="$2" dest="$TARGET/$2"
  if [[ -f "$dest" ]]; then
    if cmp -s "$src" "$dest"; then SAME=$((SAME + 1)); return 0; fi
    if [[ "$FORCE" != 1 ]]; then KEPT+=("$rel"); return 0; fi
  fi
  mkdir -p "$(dirname "$dest")" && cp -p "$src" "$dest" || { echo "[install] could not write $rel" >&2; exit 1; }
  COPIED=$((COPIED + 1))
}

for part in "${PARTS[@]}"; do
  case "$part" in
    landing)
      for f in "$KIT"/landing/* "$KIT"/landing/.gitattributes; do     # the dot file keeps the scripts LF on Windows
        [[ -f "$f" ]] || continue
        put "$f" "scripts/landing/$(basename "$f")"
      done ;;
    contracts)
      for f in "$KIT"/contracts/*.md; do put "$f" "docs/contracts/$(basename "$f")"; done ;;
    claude-md) put "$KIT/templates/CLAUDE.md" "CLAUDE.md" ;;
    skills) put "$KIT/skills-lock.json" "skills-lock.json" ;;
  esac
done
[[ -f "$TARGET/.claude/dev-kit.json" ]] || put "$KIT/plugin/dev-kit.example.json" ".claude/dev-kit.json"

echo "[install] $TARGET: $COPIED file(s) written, $SAME already up to date"
if [[ "${#KEPT[@]}" -gt 0 ]]; then
  echo "[install] kept as they are (they differ from the kit's; --force overwrites):"
  printf '    %s\n' "${KEPT[@]}"
fi

# ---- the third-party skills: the list names them, this fetches them -----------------------------------
# SKILLS_NOTE is what the last lines say about them: fetched, or how to fetch them later and why not now.
SKILLS_NOTE=""
fetch_skills() {
  local lock="$TARGET/skills-lock.json" log count=0 d
  [[ -f "$lock" ]] || { SKILLS_NOTE="there is no skills-lock.json in the repository, so there are no skills to fetch"; return 0; }
  if [[ "$FETCH" != 1 ]]; then
    SKILLS_NOTE="not fetched (--no-fetch). To fetch them, run in the repository:  npx skills install"
    return 0
  fi
  if ! command -v npx >/dev/null 2>&1; then
    SKILLS_NOTE="NOT fetched: Node.js (npx) was not found. Install Node.js, then run in the repository:  npx skills install"
    return 0
  fi
  echo "[install] fetching the third-party skills the list names (npx skills install); this takes a minute"
  log="$(mktemp "${TMPDIR:-/tmp}/install-skills.XXXXXX")"
  # --frozen-lockfile: restore exactly what the list pins, and never rewrite the list.
  # Its own prompts are answered (-y, no terminal), and it is given five minutes: a network that hangs
  # must not hang the install.
  if ( cd "$TARGET" && { command -v timeout >/dev/null 2>&1 && set -- timeout 300 || set --; } &&
       "$@" npx --yes skills experimental_install --agent claude-code --frozen-lockfile -y ) > "$log" 2>&1 < /dev/null; then
    for d in "$TARGET"/.claude/skills/*/; do [[ -f "$d/SKILL.md" ]] && count=$((count + 1)); done
    if [[ "$count" -gt 0 ]]; then
      SKILLS_NOTE="fetched: $count skills under .agents/skills/ and .claude/skills/ (try /grill-me in a new chat)"
      rm -f "$log"
      return 0
    fi
  fi
  SKILLS_NOTE="NOT fetched: \`npx skills install\` did not finish (its output: $log). Run it yourself in the repository to see why:  npx skills install"
}
WANT_SKILLS=0
for part in "${PARTS[@]}"; do [[ "$part" == skills ]] && WANT_SKILLS=1; done
[[ "$WANT_SKILLS" == 1 ]] && fetch_skills

cat <<EOF

Next:
  1. Landing train: edit scripts/landing/gates.conf for your folders, then
       bash scripts/landing/gates.sh --list
     No hosted CI on main yet? Set "land_main_ci": false in .claude/dev-kit.json.
  2. Contracts: work through "How to adopt this contract" at the end of each file in docs/contracts/.
  3. Third-party skills: ${SKILLS_NOTE:-not part of this install (add --skills)}
  4. In Claude Code, add the plugins:
       /plugin marketplace add ZPrins/spa-dev-kit
       /plugin install dev-guards@spa-dev-kit
     Optional: /plugin install land-train-panel@spa-dev-kit   (a live panel of the landing train)
               /plugin install quiet-output@spa-dev-kit   /plugin install adhd-mode@spa-dev-kit
               /plugin install keep-warm@spa-dev-kit   (costs tokens while a session idles)
  5. Review what was written (git status), then commit it.
EOF
