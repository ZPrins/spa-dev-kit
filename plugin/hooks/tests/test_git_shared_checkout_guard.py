#!/usr/bin/env python3
"""
Tests for git-shared-checkout-guard.py, driven the way Claude Code drives it: a PreToolUse payload on stdin,
the decision read back from stdout.

    python3 -m unittest discover -s plugin/hooks/tests -v

the hook refuses whole-tree destructive git in the shared checkout, and until now nothing pinned
its decisions, so a regex change that loosened a refusal would have gone unnoticed. Every case below is derived
from the hook's BLOCKED patterns, its segment parsing and its docstring's list of scoped forms. The forms it let
through although they were whole-tree were pinned in a KnownGapsTests class as expected failures.

A later fix closed the nine gaps that class held at first; they are ordinary cases in RefusalTests. A later fix closed the eight it
held after that; they are WholeTreeFormsTests and CommandSubstitutionTests, and the class is gone. There are no
expected failures left: a new gap is pinned the same way (one command per `expectedFailure` test) until it closes.
"""
import json
import pathlib
import subprocess
import sys
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "git-shared-checkout-guard.py"


def run_hook(stdin):
    return subprocess.run([sys.executable, "-B", str(HOOK)], input=stdin, capture_output=True, text=True)


def bash_payload(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


def hook_output(command):
    """The hook's parsed stdout for one Bash command, or None when it says nothing (allowed)."""
    result = run_hook(bash_payload(command))
    if result.returncode != 0:
        raise AssertionError(f"hook exited {result.returncode} for {command!r}: {result.stderr}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def decide(command):
    """'deny' or None (allowed) for one Bash command."""
    out = hook_output(command)
    return out["hookSpecificOutput"]["permissionDecision"] if out else None


class GuardTestCase(unittest.TestCase):
    def assertRefused(self, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual("deny", decide(command), f"no longer refused: {command!r}")

    def assertAllowed(self, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNone(decide(command), f"now refused: {command!r}")


class RefusalTests(GuardTestCase):
    def test_an_unscoped_stash_is_refused(self):
        self.assertRefused(
            "git stash",
            "git stash push",
            "git stash save",
            "git stash push -m msg",
            "git stash save 'wip'",
            "git stash push -u -m tag",  # no `--` pathspec: whole tree, plus untracked files
        )

    def test_a_bare_stash_carrying_options_is_still_a_whole_tree_push(self):
        # `git stash <option>` is `git stash push <option>`. The refusal is now the default for `stash`;
        # only the read/apply subcommands, `--help` and a `--` pathspec get through.
        self.assertRefused(
            "git stash -u",
            "git stash -m x",
            "git stash --keep-index",
            "git stash --all",
            "git stash -a",
            "git stash --include-untracked",
        )

    def test_checkout_dot_is_refused(self):
        self.assertRefused("git checkout .", "git checkout -- .", "git checkout . && git status")

    def test_a_tree_ish_in_front_of_the_dot_pathspec_does_not_hide_it(self):
        # the pattern anchored `.` directly after the subcommand or after `--`, so a tree-ish smuggled it past.
        self.assertRefused(
            "git checkout HEAD -- .",
            "git checkout HEAD .",
            "git checkout main -- .",
            "git checkout ./.",  # `.//` and `./.` are the same pathspec, and were a hole of their own
        )

    def test_reset_hard_and_restore_dot_are_refused(self):
        self.assertRefused(
            "git reset --hard",
            "git reset --hard HEAD~1",
            "git reset -q --hard origin/main",
            "git restore .",
            "git restore --staged .",
        )

    def test_restore_dot_is_refused_whatever_precedes_the_pathspec(self):
        # only `--staged` was allowed for between `restore` and `.`.
        self.assertRefused("git restore -- .", "git restore --worktree .", "git restore --source=HEAD .")

    def test_clean_with_force_is_refused(self):
        self.assertRefused("git clean -f", "git clean -fd", "git clean -xfd", "git clean -df", "git clean --force")

    def test_add_all_is_refused(self):
        self.assertRefused("git add -A", "git add --all", "git add .", "git add -Ap")

    def test_add_update_and_dot_slash_are_refused(self):
        # `-u` stages every tracked modification in the tree, and `./` is `.`.
        self.assertRefused("git add -u", "git add --update", "git add ./", "git add .//", "git add ./.")

    def test_add_dot_inside_shell_grouping_is_refused(self):
        # the leading `(` was stripped but the closing `)` stayed on the last token, so the tail read `add .)`
        # and every pattern anchored on end-of-string missed.
        self.assertRefused("(git add .)", "{ git add . ; }", "git add . ;")

    def test_commit_all_is_refused(self):
        self.assertRefused("git commit -a", "git commit -am msg", "git commit -m msg -a", "git commit -v -a")

    def test_commit_all_long_form_is_refused(self):
        # the pattern matched a short `-…a` cluster only.
        self.assertRefused("git commit --all", "git commit --all -m x")

    def test_false_positives_on_the_safe_side_are_refused_today(self):
        # Not whole-tree, but refused by the patterns as written. A review decided to KEEP all four rather than fix
        # them, because this hook trades a RETYPABLE REFUSAL against IRREVERSIBLE loss of another session's
        # uncommitted work. The costs are not symmetric, so a false positive is the side to err on.
        #
        #   - `git clean -fdn` (a dry run): reading `n` out of a short-option cluster means parsing clusters, and a
        #     parser that gets one case wrong deletes other sessions' untracked files. `git clean -n`, `--dry-run`,
        #     `-f -n` and `-fd --dry-run` all stay allowed (AllowanceTests), so the dry run is one retype away.
        #   - a commit whose quoted MESSAGE contains `-a` or `--all`: the hook searches the raw argv tail and
        #     deliberately does not shell-parse quoting. A quote-aware parser that mis-reads one case lets a real
        #     `-a` through. Rewording the message costs nothing.
        #   - `git add -u -- path` / `git add -A -- path`: genuinely scoped, and `-A -- path` was already refused
        #     at first, so refusing `-u -- path` makes the rule consistent rather than adding a new asymmetry.
        #     Allowing either would LOOSEN a gate, which README §2.3 says to propose rather than merge. `git add
        #     path` and `git add -- path` — the scoped forms the hook's docstring endorses — stay allowed.
        #
        # Pinned so that reversing any of these decisions is deliberate.
        self.assertRefused(
            "git clean -fdn",
            "git commit -m 'drop the -a flag'",
            'git commit -m "fix(hooks): refuse --all and -u"',
            "git add -u -- path",
            "git add -A -- path",
        )

    def test_the_reason_names_the_command_and_the_scoped_alternative(self):
        hook = hook_output("cd x && git add -A")["hookSpecificOutput"]
        self.assertEqual("PreToolUse", hook["hookEventName"])
        reason = hook["permissionDecisionReason"]
        self.assertIn("Refused: `git add -A`", reason)
        self.assertIn("SHARED CHECKOUT", reason)
        self.assertIn("git stash push -m 'msg' -- path/a path/b", reason)
        self.assertIn("cp X X.bak", reason)


class SegmentParsingTests(GuardTestCase):
    """Only a segment whose first token is git counts, after env assignments and global options are dropped."""

    def test_every_segment_of_a_compound_command_is_checked(self):
        self.assertRefused(
            "cd x && git add -A",
            "ls; git reset --hard",
            "git status || git stash",
            "true\ngit clean -f",
            "git log | git add .",
        )

    def test_env_assignments_a_subshell_and_a_path_to_git_do_not_hide_it(self):
        self.assertRefused("FOO=1 git add -A", "A=1 B=2 git reset --hard", "(git add -A)", "/usr/bin/git add -A")

    def test_global_options_before_the_subcommand_do_not_hide_it(self):
        self.assertRefused(
            "git -C /x stash",
            "git -c a=b add -A",
            "git --git-dir /x/.git stash",
            "git --work-tree /x add -A",
            "git --git-dir=/x/.git add -A",
            "git --no-pager reset --hard",
            "git -C x -c a=b clean -f",
        )

    def test_a_global_option_consumes_its_argument(self):
        # `-C stash` names a directory called stash; the subcommand is `status`.
        self.assertAllowed("git -C /x status", "git -C stash status", "git -c x=y status", "git --git-dir stash status")

    def test_text_that_merely_mentions_a_command_is_not_matched(self):
        self.assertAllowed(
            "echo git add -A",
            "grep -n 'git stash' CLAUDE.md",
            "cat <<'EOF'\ngit add -A\ngit reset --hard\nEOF",
            'cat <<"EOF" > notes.md\ngit stash\nEOF',
            "cat <<-EOF\ngit clean -f\nEOF",
        )

    def test_a_command_after_a_heredoc_is_still_checked(self):
        self.assertRefused("cat <<EOF\ngit status\nEOF\ngit add -A")

    def test_an_operator_inside_a_quoted_argument_is_not_a_separator(self):
        # The other direction of the same defect: splitting the raw string on `;` cut through
        # quoted arguments and refused commands nobody issued.
        self.assertAllowed('git commit -m "fix thing; git add . everywhere"')
        self.assertAllowed("git commit -m 'A&B: do not git stash here'")

    def test_a_fake_heredoc_in_a_string_hides_nothing(self):
        # `echo "see <<NOTE"` opens no heredoc in bash. A regex looking for `<<` read it as one and
        # swallowed every following line, so anything after it was never examined.
        self.assertRefused('echo "see <<NOTE"\ngit add .')


class AllowanceTests(GuardTestCase):
    """The scoped forms are the documented workaround; refusing them would leave no safe route."""

    def test_a_stash_scoped_to_paths_and_the_read_and_apply_forms_are_allowed(self):
        self.assertAllowed(
            "git stash push -m msg -- path/a path/b",
            "git stash push -u -m tag -- path/a",
            "git stash list",
            "git stash list --format='%H %gs'",
            "git stash show -p stash@{0}",
            "git stash apply 0123abcd",
            "git stash pop",
            "git stash drop stash@{1}",
            "git stash --help",  # A later fix widened the stash refusal to any option; documentation is not whole-tree
            "git stash -h",
            "git stash --version",
        )

    def test_a_scoped_checkout_and_a_branch_switch_are_allowed(self):
        self.assertAllowed(
            "git checkout -- path/to/file",
            "git checkout .gitignore",
            "git checkout my-branch",
            "git checkout -b new-branch",
            "git checkout v1.0",  # a dot inside a tag is not the `.` pathspec
            "git checkout origin/main -- Scripts/ci-local.sh",
        )

    def test_a_scoped_reset_and_restore_are_allowed(self):
        self.assertAllowed(
            "git reset HEAD path/f",
            "git reset --soft HEAD~1",
            "git restore path/f",
            "git restore .gitignore",
            "git restore --staged path/f",
            "git restore --source=main Frontend/src/a.ts",
        )

    def test_a_dry_run_clean_is_allowed(self):
        self.assertAllowed("git clean -n", "git clean --dry-run", "git clean -f -n", "git clean -fd --dry-run")

    def test_staging_and_committing_by_explicit_path_are_allowed(self):
        self.assertAllowed(
            "git add path/to/file",
            "git add -p",
            "git add .gitignore",
            "git commit -m msg",
            "git commit -m msg path/a",
            "git commit --amend --no-edit",  # `--amend` must not read as the `-…a` cluster
        )

    def test_read_only_git_is_allowed(self):
        self.assertAllowed("git status", "git log --oneline -5", "git diff --stat", "git worktree list")


class NonDecisionTests(unittest.TestCase):
    """The hook never blocks a tool call it cannot read: it exits 0 and says nothing."""

    def assertSilent(self, stdin):
        result = run_hook(stdin)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout)

    def test_invalid_json_exits_zero_without_deciding(self):
        for stdin in ("not json", "", "{", "[1, 2"):
            with self.subTest(stdin=stdin):
                self.assertSilent(stdin)

    def test_json_that_is_not_an_object_exits_zero_without_deciding(self):
        for stdin in ("[1, 2]", '"git add -A"', "null"):
            with self.subTest(stdin=stdin):
                self.assertSilent(stdin)

    def test_another_tool_or_an_empty_command_is_not_decided(self):
        for payload in (
            {"tool_name": "Read", "tool_input": {"command": "git add -A"}},
            {"tool_name": "Bash", "tool_input": {"command": ""}},
            {"tool_name": "Bash", "tool_input": {"command": None}},
            {"tool_name": "Bash", "tool_input": {}},
            {"tool_name": "Bash", "tool_input": None},
            {"tool_name": "Bash"},
        ):
            with self.subTest(payload=payload):
                self.assertSilent(json.dumps(payload))


class WholeTreeFormsTests(GuardTestCase):
    """
    The whole-tree forms a review found the hook allowing. At first each was an `expectedFailure` in KnownGapsTests,
    one command per test so a half-closed gap could not keep reporting "expected failure". They are refusals now,
    still one test per form, each beside the path-scoped form it must not catch.
    """

    def test_a_stash_whose_only_pathspec_is_dot_is_whole_tree(self):
        # A standalone `--` satisfied the "scoped" test without anyone looking at the pathspecs after it.
        self.assertRefused("git stash push -- .")

    def test_a_stash_with_untracked_whose_only_pathspec_is_dot_is_whole_tree(self):
        self.assertRefused("git stash push -u -- .")

    def test_a_stash_whose_pathspec_list_is_empty_is_whole_tree(self):
        # A trailing `--` with nothing after it scopes the stash to nothing, which stashes everything.
        self.assertRefused("git stash --")

    def test_a_bare_stash_with_untracked_and_an_empty_pathspec_list_is_whole_tree(self):
        self.assertRefused("git stash -u --")

    def test_a_stash_push_with_an_empty_pathspec_list_is_whole_tree(self):
        self.assertRefused("git stash push --")

    def test_a_stash_is_whole_tree_if_any_one_of_its_pathspecs_is(self):
        # `.` beside a real path still names the whole tree; so does the magic root pathspec.
        self.assertRefused(
            "git stash push -- path/a .",
            "git stash push -m msg -- ./",
            "git stash push -- :/",
            "git stash push -- ':(top)'",
            "git stash save -- .",
        )

    def test_a_stash_scoped_to_real_paths_is_still_allowed(self):
        self.assertAllowed(
            "git stash push -- some/file",
            "git stash push -m msg -- path/a path/b",
            "git stash push -u -m tag -- path/a",
            "git stash -- some/file",
            "git stash push -- .gitignore",  # a dotfile is not the `.` pathspec
            "git stash push -- ./some/file",  # `./x` is x, not the tree
            "git stash push -- :/some/file",  # `:/x` is x at the root: scoped
            "git stash push -- ':(top)some/file'",
        )

    def test_a_forced_branch_switch_discards_the_whole_tree(self):
        self.assertRefused("git checkout -f main")

    def test_a_forced_branch_switch_long_form_discards_the_whole_tree(self):
        self.assertRefused("git checkout --force main")

    def test_every_other_spelling_of_a_forced_checkout_is_refused(self):
        # A forced checkout of no branch at all is a forced checkout of HEAD: every change in the tree, gone.
        self.assertRefused(
            "git checkout -f",
            "git checkout -qf main",
            "git checkout -f -b new main",
            "git checkout main -f",
            "git checkout -f main -- .",
            "git checkout -f -- :/",
            "git checkout --force --",
            "git switch -f main",
            "git switch --force main",
            "git switch --discard-changes main",
        )

    def test_a_forced_checkout_scoped_to_paths_and_an_unforced_switch_are_still_allowed(self):
        self.assertAllowed(
            "git checkout -- some/file",
            "git checkout -f -- some/file",
            "git checkout --force main -- path/a path/b",
            "git checkout main",
            "git checkout -b feature/fix-f",
            "git checkout -B wip origin/main",
            "git switch main",
            "git switch -c new-branch",
        )

    def test_the_magic_root_pathspec_is_the_whole_repository(self):
        self.assertRefused("git add :/")

    def test_the_magic_top_pathspec_is_the_whole_repository(self):
        self.assertRefused("git add :(top)")

    def test_every_spelling_of_the_magic_root_is_refused_wherever_dot_is(self):
        # Closed in the shared TREE_ROOT_PATHSPEC, so checkout and restore close with add.
        self.assertRefused(
            "git add :/.",
            "git add -- :/",
            "git add ':(top)'",
            "git add ':(top,icase)'",
            "git add ':(top).'",
            "git checkout -- :/",
            "git checkout HEAD :/",
            "git restore :/",
            "git restore --staged ':(top)'",
        )

    def test_a_magic_pathspec_that_names_a_path_is_still_allowed(self):
        self.assertAllowed(
            "git add :/some/file",
            "git add ':(top)some/file'",
            "git add ':(glob)src/**/*.cs'",
            "git checkout -- :/some/file",
            "git restore ':(top)Frontend/src/a.ts'",
        )


class CommandSubstitutionTests(GuardTestCase):
    """
    Bash runs a `$(…)` or backtick substitution unless it is inside SINGLE quotes, and runs it before the command
    that holds it. The parser splits an unquoted `$(…)` into a segment; a substitution inside double quotes or a
    backtick one stays glued to a word. The guard now reads every such body as a command of its own, and
    refuses one it cannot read with certainty that mentions git.
    """

    def test_command_substitution_is_split_into_a_segment(self):
        # Was an expectedFailure at first: segments() split the RAW string on `;` `|` `&&` `||` and
        # newlines, so `$(...)` was never a segment of its own and the inner command was invisible.
        # shell_parse tokenizes first, and `(` is a token, so the inner command is seen.
        self.assertRefused("echo $(git add .)")

    def test_a_substitution_inside_double_quotes_is_read(self):
        # shlex keeps `"$(git add .)"` as one word, so the parser never split it; bash runs it all the same.
        self.assertRefused(
            'echo "$(git add .)"',
            'X="$(git stash)"',
            'git commit -m "wip $(git add -A)"',
            'gh pr comment 5 --body "done: $(git reset --hard)"',
        )

    def test_a_backtick_substitution_is_read(self):
        self.assertRefused(
            "echo `git add .`",
            "X=`git stash`",
            'echo "`git checkout -f main`"',
            "git commit -m \"refuses `git add -A` now\"",  # bash RUNS a backtick inside double quotes
        )

    def test_a_substitution_inside_a_substitution_is_read(self):
        self.assertRefused('echo "$(echo "$(git add .)")"', "echo $(echo `git clean -f`)")

    def test_a_substitution_that_cannot_be_read_with_certainty_and_mentions_git_is_refused(self):
        # Unterminated, or unbalanced quotes inside: the guard cannot say which command runs, so it refuses and
        # says why, rather than guessing in the direction that loses other sessions' work.
        for command in ('echo "$(git status', "echo `git stash", "echo $(git commit -m 'oops)"):
            with self.subTest(command=command):
                out = hook_output(command)
                self.assertIsNotNone(out, f"allowed: {command!r}")
                reason = out["hookSpecificOutput"]["permissionDecisionReason"]
                self.assertIn("cannot read", reason)
                self.assertIn("run the git command directly", reason)

    def test_the_repos_heredoc_commit_message_form_is_read_not_refused(self):
        # How nearly every commit and `gh` body here is written. The heredoc sits INSIDE a double-quoted
        # substitution, so `strip_heredocs` leaves it in place; an apostrophe in the prose must not open a quote,
        # and a quoted heredoc's body is literal text, so a `git stash` it mentions is not run. Replayed over
        # 55,151 distinct Bash commands from real session transcripts: not one newly refused.
        self.assertAllowed(
            "git commit -q -m \"$(cat <<'EOF'\nfix(hooks): it's scoped now\n\nNever `git stash` or `git add -A` here.\nEOF\n)\"",
            "gh pr create --title t --body \"$(cat <<'EOF'\nDon't run $(git add .) or `git reset --hard`.\nEOF\n)\"",
            "for f in $(git diff --name-only origin/main); do echo \"$f\"; done",
            'echo "$(git status --porcelain | wc -l) changed"',
        )
        self.assertRefused("git commit -q -m \"$(cat <<'EOF'\nmsg\nEOF\n)\" && echo \"$(git add .)\"")

    def test_a_refusal_names_the_rule_it_applied(self):
        cases = {
            "git stash push -- .": "`git stash push -- .`",
            "git checkout -f main": "forced `git checkout -f`",
            "git add :/": "`git add -A` / `git add -u` / `git add .`",
            'echo "$(git add .)"': "Refused: `git add .`",
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                reason = hook_output(command)["hookSpecificOutput"]["permissionDecisionReason"]
                self.assertIn(expected, reason)
                self.assertIn("SHARED CHECKOUT", reason)

    def test_a_safe_substitution_and_a_single_quoted_one_are_allowed(self):
        self.assertAllowed(
            'echo "$(git rev-parse HEAD)"',
            "SHA=$(git rev-parse --short HEAD)",
            "echo `git branch --show-current`",
            'git commit -m "bump to $(date +%F)"',
            "git commit -m 'refuses `git add -A` and $(git stash) now'",  # single quotes: literal, never run
            "git commit -m \"refuses \\`git add -A\\` now\"",  # an escaped backtick is a literal backtick
            'echo "$(( 1 + 2 ))"',
            'echo "$(cat .gitignore)"',
            'echo "$(ls',  # unreadable, but mentions no git
        )


class NestedShellTests(GuardTestCase):
    """
    The string handed to `bash -c`, `sh -c` or `eval` is a command too, and
    `shell_parse` now reads it -- together with the substitution scanner this guard had to itself now,
    which moved there so all four guards share it.
    """

    def test_a_string_run_by_bash_c_or_sh_c_is_read(self):
        self.assertRefused(
            "bash -c 'git stash'",
            'sh -c "git add -A"',
            "bash -lc 'git reset --hard'",
            "/bin/sh -c 'git clean -fd'",
            "sudo -u someone bash -c 'cd /srv && git checkout .'",
            "bash -c 'echo \"$(git add .)\"'",
            "bash -c -- 'git stash'",
        )

    def test_a_string_run_by_eval_is_read(self):
        self.assertRefused('eval "git checkout ."', "eval git stash", "X=1 eval 'git add .'")

    def test_a_nested_shell_string_that_cannot_be_read_and_mentions_git_is_refused(self):
        out = hook_output("bash -c \"git commit -m 'oops\"")
        self.assertIsNotNone(out)
        self.assertIn("run the git command directly", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_a_leading_comment_line_hides_nothing_after_it(self):
        self.assertRefused("# note\ngit stash", "git status # fine\ngit add -A", "# one\n# two\ngit reset --hard")
        self.assertAllowed("# git stash", "echo a#b", "git commit -m '# x' -- f.txt", "# note\ngit status")

    def test_a_single_quoted_string_inside_a_double_quoted_substitution_is_text(self):
        # Seen in a transcript: bash never runs the inner `$(git add .)`, it is single-quoted inside the
        # substitution. A character-level reading of the outer "…" ended it at the inner `"` and split it out.
        self.assertAllowed("printf '%s' \"$(probe hook.py '\"echo $(git add .)\"')\"")
        self.assertRefused("printf '%s' \"$(probe hook.py \"$(git add .)\")\"")

    def test_benign_nested_commands_stay_allowed(self):
        self.assertAllowed(
            "git log $(git merge-base a b)..b",
            'echo "$(date)"',
            "gh issue view 1",
            "bash -c 'git status && git log -1'",
            "sh -c 'echo git stash'",
            'eval "$(ssh-agent -s)"',
            "python3 -c 'import this'",
            "bash Scripts/x.sh -c 'git stash'",  # -c is the script's argument, not bash's
        )




if __name__ == "__main__":
    unittest.main()
