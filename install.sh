#!/usr/bin/env bash
#
# Copy the kit's files into a repository of your own.
#
#   bash install.sh <path to your repository> [--landing] [--contracts] [--claude-md] [--skills] [--all] [--force]
#
#   --landing    scripts/landing/         the landing train and the gate runner
#   --contracts  docs/contracts/          the thirteen engineering contracts
#   --claude-md  CLAUDE.md                the entry point that routes a session to the contracts
#   --skills     skills-lock.json         the list of third-party skills (restore with `npx skills install`)
#   --all        all four (the default when no part is named)
#   --force      overwrite a file that already exists and differs
#
# It also writes .claude/dev-kit.json (the settings file) when there is none.
#
# What it never does: commit, push, install a Claude Code plugin, or touch a file outside the repository
# you name. A file that already exists with different content is left alone and listed, unless --force.
# The plugins are installed from inside Claude Code; the last lines printed say how.

set -uo pipefail

KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TARGET=""; FORCE=0; PARTS=()
for arg in "$@"; do
  case "$arg" in
    --landing|--contracts|--claude-md|--skills) PARTS+=("${arg#--}") ;;
    --all) PARTS=(landing contracts claude-md skills) ;;
    --force) FORCE=1 ;;
    -h|--help) sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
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
cat <<'EOF'

Next:
  1. Landing train: edit scripts/landing/gates.conf for your folders, then
       bash scripts/landing/gates.sh --list
     No hosted CI on main yet? Set "land_main_ci": false in .claude/dev-kit.json.
  2. Contracts: work through "How to adopt this contract" at the end of each file in docs/contracts/.
  3. Third-party skills: this copied only their list. To fetch the 14 skills themselves, run here:
       npx skills install
  4. In Claude Code, add the plugins:
       /plugin marketplace add ZPrins/spa-dev-kit
       /plugin install dev-guards@spa-dev-kit
     Optional: /plugin install land-train-panel@spa-dev-kit   (a live panel of the landing train)
               /plugin install quiet-output@spa-dev-kit   /plugin install adhd-mode@spa-dev-kit
               /plugin install keep-warm@spa-dev-kit   (costs tokens while a session idles)
  5. Review what was written (git status), then commit it.
EOF
