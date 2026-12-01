#!/usr/bin/env bash
# SessionStart hook: prints the i-have-adhd skill (without its front matter) so the session follows it
# from the first reply. Prints nothing, and never fails the session, when the skill file is missing.
f="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/SKILL.md"
[ -f "$f" ] || exit 0
echo "ADHD mode is ON for this session (set by a SessionStart hook). Follow these rules from the first reply:"
sed '1,/^---$/{/^---$/!d;};1,/^---$/d' "$f"
exit 0
