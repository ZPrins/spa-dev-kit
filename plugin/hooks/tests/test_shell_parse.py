"""
Unit tests for `plugin/hooks/shell_parse.py`, the command parsing all four PreToolUse guards share.

WHY THIS FILE MATTERS MORE THAN ITS SIZE SUGGESTS
-------------------------------------------------
Every guard in this directory applies its rules to whatever this module says the command is. A defect
here is a defect in all four at once, in whichever direction is worse: a missed segment is a guard
that never fires, and a phantom segment is a guard that refuses work nobody asked for. The four
guards' own tests cover their rules; this covers the thing underneath them.

The cases below are written as *what a shell would do*, because that is the specification. Where this
module deliberately falls short of a shell, the case says so and asserts the shortfall, so that the
gap is a decision on the record rather than a surprise later.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import shell_parse  # noqa: E402


def segs(cmd, target="git", override=None):
    """The token lists of each `target` command a shell would run in `cmd`."""
    code, _ = shell_parse.strip_heredocs(cmd)
    return [toks for toks, _ in shell_parse.segments(code, lambda exe: exe == target, override)]


class SeparatorsAreOperators(unittest.TestCase):
    """A separator character only separates when the shell would treat it as one."""

    def test_a_single_command(self):
        self.assertEqual(segs("git status"), [["git", "status"]])

    def test_each_operator_ends_a_command(self):
        for op in (";", "&&", "||", "|", "&"):
            with self.subTest(op=op):
                self.assertEqual(segs(f"git status {op} git log"), [["git", "status"], ["git", "log"]])

    def test_a_semicolon_inside_a_quoted_argument_is_not_an_operator(self):
        # The false positive this module was written to remove: the old raw-string split cut here and
        # refused a `git push origin main` nobody had issued.
        self.assertEqual(segs('git commit -m "fix thing; git push origin main"'),
                         [["git", "commit", "-m", "fix thing; git push origin main"]])

    def test_an_ampersand_inside_a_quoted_argument_is_not_an_operator(self):
        self.assertEqual(segs("git commit -m 'A&B fix'"), [["git", "commit", "-m", "A&B fix"]])

    def test_a_backtick_inside_a_quoted_argument_is_not_an_operator(self):
        # Session names are written `app-de` here, so this shape is in almost every provenance line.
        self.assertEqual(segs("git commit -m 'by session `app-de`'"),
                         [["git", "commit", "-m", "by session `app-de`"]])

    def test_a_pipe_inside_a_quoted_argument_is_not_an_operator(self):
        self.assertEqual(segs("git commit -m 'a|b'"), [["git", "commit", "-m", "a|b"]])


class CommandSubstitution(unittest.TestCase):
    def test_a_substituted_command_is_a_command(self):
        # Carried as an expectedFailure in the git guard's tests at first.
        self.assertEqual(segs("echo $(git add .)"), [["git", "add", "."]])

    def test_an_assignment_from_a_substitution_is_a_command(self):
        self.assertEqual(segs("X=$(git add .)"), [["git", "add", "."]])

    def test_a_substitution_beside_a_real_command(self):
        self.assertEqual(segs("echo $(git log) && git status"), [["git", "log"], ["git", "status"]])

    def test_a_backtick_substitution_is_a_command(self):
        # Was a stated gap at first: `shlex` keeps the backtick attached to the word, so the executable
        # read as "`git". The substitution scanner reads the body instead.
        self.assertEqual(segs("`git add .`"), [["git", "add", "."]])
        # Top-level commands come first, then the ones nested in them (see `segments`).
        self.assertEqual(segs("echo `git log` && git status"), [["git", "status"], ["git", "log"]])

    def test_a_substitution_inside_double_quotes_is_a_command(self):
        # shlex keeps `"$(git add .)"` as one word; bash runs it all the same.
        self.assertEqual(segs('echo "$(git add .)"'), [["git", "add", "."]])
        self.assertEqual(segs('echo "`git add .`"'), [["git", "add", "."]])

    def test_a_substitution_inside_a_substitution_is_a_command(self):
        self.assertEqual(segs('echo "$(echo "$(git add .)")"'), [["git", "add", "."]])

    def test_a_single_quoted_substitution_is_text(self):
        self.assertEqual(segs("echo '$(git add .)' '`git stash`'"), [])

    def test_an_unquoted_substitution_is_reported_once(self):
        # The tokenizer already splits an unquoted `$(…)`, and the scanner finds it again; one command runs.
        self.assertEqual(segs("echo $(git add .)"), [["git", "add", "."]])

    def test_a_heredoc_inside_a_substitution_is_text(self):
        # The way this repository writes every commit message: the heredoc body is prose, not commands.
        self.assertEqual(segs("git commit -m \"$(cat <<'EOF'\nit's `git stash` here\nEOF\n)\""),
                         [["git", "commit", "-m", "$(cat <<'EOF'\nit's `git stash` here\nEOF\n)"]])

    def test_an_unreadable_substitution_is_reported_not_guessed(self):
        self.assertEqual(list(shell_parse.unreadable(shell_parse.strip_heredocs('echo "$(git add .')[0])),
                         ["git add ."])
        self.assertEqual(list(shell_parse.unreadable('echo "$(git status)"')), [])


class Newlines(unittest.TestCase):
    def test_a_second_line_is_a_second_command(self):
        self.assertEqual(segs("git status\ngit log"), [["git", "status"], ["git", "log"]])

    def test_a_line_continuation_is_not_a_command_boundary(self):
        self.assertEqual(segs("git log \\\n  --oneline"), [["git", "log", "--oneline"]])

    def test_a_newline_inside_quotes_is_not_a_command_boundary(self):
        self.assertEqual(segs("git commit -m 'one\ntwo'"), [["git", "commit", "-m", "one\ntwo"]])


class Comments(unittest.TestCase):
    """A `#` comment ends at the end of its LINE. Until the fix, newlines were rewritten to ` ; ` before
    tokenizing, so shlex's comment ran to the end of the whole command and hid every line after it."""

    def test_a_comment_line_hides_only_itself(self):
        self.assertEqual(segs("# note\ngit stash"), [["git", "stash"]])
        self.assertEqual(segs("git status # trailing\ngit stash"), [["git", "status"], ["git", "stash"]])
        self.assertEqual(segs("  # indented\n\n# two\ngit stash"), [["git", "stash"]])

    def test_a_comment_inside_a_nested_shell_string_hides_only_its_line(self):
        self.assertEqual(segs("bash -c '# note\ngit stash'"), [["git", "stash"]])

    def test_a_hash_inside_a_word_or_quotes_is_not_a_comment(self):
        self.assertEqual(segs("git commit -m a#b && git log"),
                         [["git", "commit", "-m", "a#b"], ["git", "log"]])
        self.assertEqual(segs("git commit -m '# not a comment' && git log"),
                         [["git", "commit", "-m", "# not a comment"], ["git", "log"]])
        self.assertEqual(segs('git commit -m "# not\none" && git log'),
                         [["git", "commit", "-m", "# not\none"], ["git", "log"]])

    def test_a_quote_or_a_heredoc_operator_in_a_comment_opens_nothing(self):
        self.assertEqual(segs("# don't\ngit stash"), [["git", "stash"]])
        self.assertEqual(segs("# see <<EOF\ngit stash\nEOF"), [["git", "stash"]])

    def test_a_comment_still_comments(self):
        self.assertEqual(segs("# git stash"), [])
        self.assertEqual(segs("echo hi # git stash"), [])


class Heredocs(unittest.TestCase):
    def test_a_heredoc_body_is_not_a_command(self):
        # This repository writes documentation with heredocs constantly; the commands quoted inside
        # them are text, not acts.
        self.assertEqual(segs("cat > doc.md <<'EOF'\ngit add .\nEOF"), [])

    def test_the_body_comes_back_with_its_tag(self):
        _, heredocs = shell_parse.strip_heredocs("gh pr comment 5 --body-file - <<'EOF'\nhello\nthere\nEOF")
        self.assertEqual(heredocs, [("EOF", "hello\nthere")])

    def test_two_heredocs_keep_their_own_bodies(self):
        _, heredocs = shell_parse.strip_heredocs("a <<ONE\nfirst\nONE\nb <<TWO\nsecond\nTWO")
        self.assertEqual(heredocs, [("ONE", "first"), ("TWO", "second")])

    def test_a_heredoc_operator_inside_a_string_opens_nothing(self):
        # `echo "see <<NOTE"` opens no heredoc in bash. Reading it as one swallowed every line after
        # it, which hid whatever came next from every guard.
        self.assertEqual(segs('echo "see <<NOTE"\ngit add .'), [["git", "add", "."]])

    def test_an_unterminated_heredoc_hides_nothing(self):
        self.assertEqual(segs("cat <<EOF\ngit add ."), [["git", "add", "."]])

    def test_a_command_before_its_own_heredoc_is_still_seen(self):
        self.assertEqual(segs("git commit -F - <<'EOF'\nmessage\nEOF"),
                         [["git", "commit", "-F", "-", "<<", "EOF"]])


class Wrappers(unittest.TestCase):
    def test_a_bare_wrapper_is_looked_through(self):
        self.assertEqual(segs("sudo git status"), [["git", "status"]])

    def test_a_boolean_wrapper_flag_is_skipped(self):
        self.assertEqual(segs("bash -x git status"), [["git", "status"]])

    def test_a_wrapper_flag_that_takes_a_value_takes_it(self):
        # At first every guard skipped the flag but left the VALUE as the executable, so the
        # command was never seen -- despite one guard carrying `sudo -u x` as a comment on that loop.
        self.assertEqual(segs("sudo -u someone git status"), [["git", "status"]])

    def test_env_unset_before_a_command(self):
        self.assertEqual(segs("env -u JWT_SECRET git status"), [["git", "status"]])

    def test_env_assignments_are_stripped(self):
        self.assertEqual(segs("FOO=bar BAZ=qux git status"), [["git", "status"]])

    def test_an_absolute_path_to_the_executable_still_matches(self):
        self.assertEqual(segs("/usr/bin/git status"), [["/usr/bin/git", "status"]])

    def test_a_string_run_by_a_shell_is_a_command(self):
        # Was a stated gap at first: `bash -c` / `sh -c` strings are re-parsed.
        self.assertEqual(segs('bash -c "git stash"'), [["git", "stash"]])
        self.assertEqual(segs("sh -c 'git status && git log'"), [["git", "status"], ["git", "log"]])
        self.assertEqual(segs("bash -lc 'git stash'"), [["git", "stash"]])
        self.assertEqual(segs("/bin/sh -ec 'git stash'"), [["git", "stash"]])
        self.assertEqual(segs("bash -o pipefail -c 'git stash'"), [["git", "stash"]])
        self.assertEqual(segs("bash -c -- 'git stash'"), [["git", "stash"]])
        self.assertEqual(segs("sudo -u x env bash -c 'git stash'"), [["git", "stash"]])
        self.assertEqual(segs("bash -c 'bash -c \"git stash\"'"), [["git", "stash"]])

    def test_a_string_run_by_eval_is_a_command(self):
        self.assertEqual(segs('eval "git stash"'), [["git", "stash"]])
        self.assertEqual(segs("eval git stash"), [["git", "stash"]])

    def test_a_shell_running_a_script_is_not_re_parsed(self):
        # `-c` after the script name is the script's argument; bash runs the script, not the string.
        self.assertEqual(segs("bash Scripts/x.sh -c 'git stash'"), [])
        self.assertEqual(segs("python3 -c 'git stash'"), [])

    def test_a_shell_string_is_text_to_echo(self):
        self.assertEqual(segs("sh -c 'echo git stash'"), [])


class Grouping(unittest.TestCase):
    def test_a_subshell(self):
        self.assertEqual(segs("( git status )"), [["git", "status"]])

    def test_a_brace_group(self):
        self.assertEqual(segs("{ git status ; }"), [["git", "status"]])


class Override(unittest.TestCase):
    """The one-shot env prefix is REPORTED here; whether it authorises anything is each guard's rule."""

    def test_the_prefix_is_reported(self):
        code, _ = shell_parse.strip_heredocs("OK=1 git status")
        self.assertEqual(list(shell_parse.segments(code, lambda e: e == "git", "OK=1")),
                         [(["git", "status"], True)])

    def test_a_different_assignment_is_not_the_override(self):
        code, _ = shell_parse.strip_heredocs("OK=2 git status")
        self.assertEqual(list(shell_parse.segments(code, lambda e: e == "git", "OK=1")),
                         [(["git", "status"], False)])

    def test_the_override_reaches_the_string_a_prefixed_shell_runs(self):
        # `bash -c` inherits the prefix's environment: it runs the command the user prefixed.
        code, _ = shell_parse.strip_heredocs("OK=1 bash -c 'git status'")
        self.assertEqual(list(shell_parse.segments(code, lambda e: e == "git", "OK=1")),
                         [(["git", "status"], True)])

    def test_the_override_does_not_reach_a_substitution(self):
        # A substitution runs BEFORE the prefixed command; it is not the command the user named.
        code, _ = shell_parse.strip_heredocs('OK=1 echo "$(git status)"')
        self.assertEqual(list(shell_parse.segments(code, lambda e: e == "git", "OK=1")),
                         [(["git", "status"], False)])

    def test_the_override_applies_only_to_the_command_it_prefixes(self):
        code, _ = shell_parse.strip_heredocs("OK=1 git status && git log")
        self.assertEqual(list(shell_parse.segments(code, lambda e: e == "git", "OK=1")),
                         [(["git", "status"], True), (["git", "log"], False)])


class Unparseable(unittest.TestCase):
    def test_unbalanced_quotes_yield_no_commands(self):
        # bash could not run this either, so there is no command in it to guard. Crucially it must
        # not fall back to a naive split: that is what resurrected `git commit -m "fix; …"` as a real
        # command in the old copies.
        self.assertIsNone(shell_parse.tokenize("git commit -m 'oops"))
        self.assertEqual(segs("git commit -m 'oops"), [])

    def test_an_empty_command(self):
        self.assertEqual(segs(""), [])


class Flags(unittest.TestCase):
    def test_a_separated_value(self):
        self.assertEqual(shell_parse.flag_value(["gh", "--body", "x"], {"--body"}), "x")

    def test_an_equals_value(self):
        self.assertEqual(shell_parse.flag_value(["gh", "--body=x"], {"--body"}), "x")

    def test_a_missing_flag(self):
        self.assertIsNone(shell_parse.flag_value(["gh", "pr"], {"--body"}))

    def test_a_flag_at_the_end_with_no_value(self):
        self.assertIsNone(shell_parse.flag_value(["gh", "--body"], {"--body"}))

    def test_has_flag(self):
        self.assertTrue(shell_parse.has_flag(["gh", "--web"], {"--web"}))
        self.assertTrue(shell_parse.has_flag(["gh", "--body=x"], {"--body"}))
        self.assertFalse(shell_parse.has_flag(["gh", "pr"], {"--web"}))


class HeredocTags(unittest.TestCase):
    def test_the_tags_a_command_names(self):
        self.assertEqual(shell_parse.heredoc_tags(["gh", "--body-file", "-", "<<", "EOF"]), {"EOF"})

    def test_no_tags(self):
        self.assertEqual(shell_parse.heredoc_tags(["gh", "pr", "list"]), set())


if __name__ == "__main__":
    unittest.main()
