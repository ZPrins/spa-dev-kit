#!/usr/bin/env python3
"""
PreToolUse hook (Bash): refuse whole-tree destructive git operations in this shared checkout.

WHY THIS EXISTS
---------------
The rule: "Never run an unscoped `git stash` in this tree. This is a shared checkout -- several
sessions edit it at once and none can see the others' uncommitted work. `git stash` is whole-tree, so
a bare `git stash push` silently yanks every other session's in-flight edits out from under them,
mid-edit, WITH NO WARNING ON EITHER SIDE. It looks like it worked, because it does work -- for you."

That is silent data loss affecting people who are not in this conversation and cannot consent. A
prose rule and a rule card both only *warn*. This refuses.

It is deliberately narrow. Scoped forms stay allowed, because they are the documented workaround:
    git stash push -m msg -- path/a path/b        OK
    git checkout -- path/to/file                  OK
    git checkout -f -- path/to/file               OK   (forced, but scoped)
    git checkout my-branch / -b new-branch        OK
    git clean -n / --dry-run                      OK
    git stash list / show / apply / pop           OK
    git add path/to/file                          OK
    git add -p                                    OK
    git stash --help                              OK

FALSE-POSITIVE SAFETY
---------------------
Only a segment whose FIRST token is `git` is considered, and heredoc bodies are stripped first.
Without that, writing documentation that merely mentions `git stash` -- which happens constantly in
this repo -- would be blocked. That exact case was observed while building this.

Parsing moved to `shell_parse.py`, shared with the other three guards. It is quote-aware, so
`git commit -m "fix; git push origin main"` is no longer read as a push (the old raw-string split
refused it), and `echo $(git add .)` IS now seen -- a hole this file's own tests carried as an
`expectedFailure` from the day they were written.

Forms a first version missed, and now refuses:
  * a stash whose `--` pathspec list is empty or names the root (`git stash push -- .`, `git stash --`);
  * a forced branch switch (`git checkout -f main`, `git switch --discard-changes main`), which discards
    every uncommitted change -- a forced checkout scoped by `-- path` is still allowed;
  * git's magic spellings of the root pathspec (`:/`, `:(top)`, `:`), wherever `.` is refused;
  * a `$(…)` or backtick substitution that `shell_parse` leaves glued to a word -- inside double quotes,
    or any backtick. Every substitution body bash would run is read as a command of its own, and one the
    guard cannot read with certainty that mentions git is refused, naming why (fail closed; the way
    through is to run the git command directly).

The substitution scanner lives in `shell_parse.py`, so the other guards read substitutions too, and
it reads the strings `bash -c` / `sh -c` / `eval` run. This file carries no parser of its own; it asks `shell_parse.unreadable` for the strings it must fail closed on.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shell_parse import segments as shell_segments, strip_heredocs, unreadable  # noqa: E402

# A pathspec that resolves to the root of the tree, as a standalone token: `.` `./` `.//` `./.`.
# Written once and shared, so closing a hole closes it for checkout, restore and add together.
# `..` deliberately does not match: it names a directory outside the checkout, not this tree.
#
# git's magic pathspecs name the root too. `:` (no magic, no path), `:/` and `:/.` (the short `top`
# magic), and `:(top)` / `:(top,icase)` / `:(top).` (the long form -- any long magic with no path after it
# matches everything). `:/some/file` and `:(top)some/file` name a path and do not match.
ROOT_WORD = r"(?:\.|:/*:?\.?|:\([^)\s]*\)\.?)(?:/+\.?)*"
ROOT_PATHSPEC = re.compile(ROOT_WORD)
TREE_ROOT_PATHSPEC = r"(?:.*\s)?" + ROOT_WORD + r"(?:\s|$)"

# (pattern on the argv tail, human reason)
#
# Where a whole-tree pathspec is the thing being caught -- checkout, restore, add -- the pattern
# matches TREE_ROOT_PATHSPEC anywhere in the tail rather than directly after the subcommand, so a
# tree-ish (`HEAD`, `main`) or a `--` separator in front of it cannot smuggle it past. The
# stash, reset and clean patterns catch an option instead, and are anchored on the subcommand.
BLOCKED = [
    (
        re.compile(r"^checkout\s+" + TREE_ROOT_PATHSPEC),
        "`git checkout .` discards every uncommitted change in the tree, including other sessions'",
    ),
    (
        re.compile(r"^reset\s+.*--hard|^restore\s+" + TREE_ROOT_PATHSPEC),
        "`git reset --hard` / `git restore .` discards the whole working tree",
    ),
    (
        re.compile(r"^clean\s+(?!.*(-n|--dry-run))(-[a-zA-Z]*f|--force)"),
        "`git clean -f` deletes untracked files across the tree, including other sessions' new files",
    ),
    (
        re.compile(r"^add\s+(?:(?:.*\s)?(?:-[a-zA-Z]*[Au]|--all(?:\s|$)|--update(?:\s|$))|" + TREE_ROOT_PATHSPEC + r")"),
        "`git add -A` / `git add -u` / `git add .` stages other sessions' in-flight edits; stage by explicit path",
    ),
    (
        re.compile(r"^commit\s+(?:.*\s)?(?:--all(?:\s|$)|-[a-zA-Z]*a)"),
        "`git commit -a` commits other sessions' in-flight edits; commit by explicit path",
    ),
]


STASH_READ_FORMS = {"list", "show", "drop", "pop", "apply", "branch", "clear", "create", "store"}
HELP_FLAGS = {"-h", "--help", "--version"}


def scoped_pathspecs(args):
    """The pathspecs after `--`, if there is at least one and none of them names the whole tree; else None."""
    if "--" not in args:
        return None
    paths = args[args.index("--") + 1:]
    if not paths or any(ROOT_PATHSPEC.fullmatch(p) for p in paths):
        return None
    return paths


def stash_is_whole_tree(args):
    # A bare `git stash` with ANY options is `stash push` over the whole tree, so the refusal is the
    # default: only the read/apply subcommands, `--help`, and a `--` list of real paths get through.
    # a `--` used to be proof of scoping on its own; `-- .` and a bare trailing `--` are the tree.
    if args[0] != "stash":
        return False
    if len(args) > 1 and args[1] in STASH_READ_FORMS:
        return False
    if any(a in HELP_FLAGS for a in args[1:]):
        return False
    return scoped_pathspecs(args) is None


FORCE_CLUSTER = re.compile(r"-[a-zA-Z]*f[a-zA-Z]*")


def forced_switch_discards_the_tree(args):
    # `git checkout -f <branch>` (or no branch: HEAD) throws away every uncommitted change in the
    # tree to make the switch. `git checkout -f -- path` is scoped and stays allowed. `git switch` takes
    # no pathspecs, so a forced switch is always whole-tree.
    if args[0] not in ("checkout", "switch"):
        return False
    options = args[1:args.index("--")] if "--" in args else args[1:]
    forced = any(a in ("--force", "--discard-changes") or FORCE_CLUSTER.fullmatch(a) for a in options)
    if not forced:
        return False
    return args[0] == "switch" or scoped_pathspecs(args) is None


# (predicate on the argv tail as tokens, human reason) -- the rules a regex over the joined tail cannot
# state: they look at WHICH pathspecs follow `--`, not just whether one does.
BLOCKED_ARGV = [
    (
        stash_is_whole_tree,
        "an unscoped `git stash` is whole-tree and will yank other sessions' uncommitted work "
        "(a `--` scopes it only when real paths follow; `-- .` and a bare `--` are the whole tree)",
    ),
    (
        forced_switch_discards_the_tree,
        "a forced `git checkout -f` / `git switch -f` / `--discard-changes` discards every uncommitted "
        "change in the tree, including other sessions'",
    ),
]

UNREADABLE_SUBSTITUTION = (
    "a `$(…)` or backtick substitution, or a `bash -c` / `eval` string, that mentions git could not be "
    "read with certainty (it is unterminated, nested too deep, or its quotes do not balance), so the guard "
    "cannot read which git command it would run and refuses rather than guess. To proceed, run the git "
    "command directly, not inside a substitution or a nested shell"
)

ALTERNATIVE = (
    "To prove a test fails without your fix (which is worth doing), copy the file aside instead:\n"
    "    cp X X.bak  ->  revert your hunk  ->  run  ->  restore from the copy\n"
    "To stash safely, scope it to explicit pathspecs:\n"
    "    git stash push -m 'msg' -- path/a path/b\n"
    "then check `git stash list` is empty afterwards. Stage and commit by explicit path."
)


GIT_GLOBAL_VALUE_FLAGS = ("-C", "-c", "--git-dir", "--work-tree")


def segments(cmd: str):
    """The argv tail of each `git` command in `cmd`, with git's global options dropped.

    Parsing -- quoting, heredocs, separators, substitutions, `bash -c` / `eval` strings -- is
    `shell_parse`, shared with the other three guards. Only the git-specific part is here:
    `git -C dir push` is a push.

    Each is the UNQUOTED argv as a list; joined by spaces it is what the BLOCKED patterns match
    against, and BLOCKED_ARGV reads the list itself.
    """
    code, _ = strip_heredocs(cmd)
    for toks, _approved in shell_segments(code, lambda exe: exe == "git"):
        rest = toks[1:]
        while rest and rest[0].startswith("-"):
            if rest[0] in GIT_GLOBAL_VALUE_FLAGS and len(rest) > 1:
                rest = rest[2:]
            else:
                rest = rest[1:]
        if rest:
            yield rest


GIT_WORD = re.compile(r"(?<![\w.-])git(?![\w.-])")


def refusal(code):
    """(what was refused, reason) for the first whole-tree git command in `code`, or None.

    `segments` reads every git command bash would run, substitutions and `bash -c` / `eval` strings
    included (`shell_parse`). One that cannot be read with certainty and mentions git is refused.
    """
    code, _ = strip_heredocs(code)
    for args in segments(code):
        tail = " ".join(args)
        for pattern, reason in BLOCKED:
            if pattern.search(tail):
                return f"`git {tail}`", reason
        for is_blocked, reason in BLOCKED_ARGV:
            if is_blocked(args):
                return f"`git {tail}`", reason
    for body in unreadable(code):
        if GIT_WORD.search(body):
            return "a substitution that mentions git", UNREADABLE_SUBSTITUTION
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    cmd = str((payload.get("tool_input") or {}).get("command") or "")
    if not cmd:
        return 0

    found = refusal(cmd)
    if found:
        what, reason = found
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        f"Refused: {what} — {reason}.\n\n"
                        "This is a SHARED CHECKOUT: several sessions edit this tree at once "
                        "and none can see the others' uncommitted work. This operation is "
                        "whole-tree, so it takes their work with no warning on either side.\n\n"
                        f"{ALTERNATIVE}"
                    ),
                }
            },
            sys.stdout,
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
