---
name: landing
commands: \bland\.sh\b|\bgit\s+(-C\s+\S+\s+)?(commit|push)\b|\bgh\s+pr\s+merge\b
---
Contract 03 — how a change lands:
- A change reaches `main` through `bash scripts/landing/land.sh` from a worktree branch. A push to
  `main` typed by hand skips every gate.
- Every commit carries `Change-Class: TEXT|GATE|BUILD|REFACTOR|VISIBLE`. The class decides what you
  measured BEFORE the first edit and what the commit message must prove. "Tests are green" is not
  the proof; a before-and-after comparison of the behaviour is.
- A VISIBLE change carries `Owner-Sign-Off: <what, where, when>`, given by the owner in the session.
  Never write that line yourself, and never write a placeholder for it.
- "Green on main" means the CI run's conclusion, not the per-job view. While main is red, only a
  revert lands: revert first, fix after.
- The commit message is the record: what was measured, what was NOT verified, `Closes #N`.
- Stage by explicit path. In a shared checkout `git add -A`, `git stash` and `git checkout .` take
  other sessions' work with them.
- Squash against `git merge-base origin/main HEAD`, never `git reset --soft origin/main`: that
  silently reverts whatever landed since you branched.
Full contract: docs/contracts/03-implementation-workflow.md
