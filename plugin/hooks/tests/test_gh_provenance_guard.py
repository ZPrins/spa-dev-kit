#!/usr/bin/env python3
"""
Tests for gh-provenance-guard.py's command reading. Nothing here calls `gh` or executes a command.

    python3 -m unittest discover -s plugin/hooks/tests -v

The guard's rules (what counts as a covered write, a provenance line, the gated label) are pinned by its own
`--selftest`. This file pins WHERE it looks for a `gh` write. a write inside a double-quoted
`$(…)`, a backtick substitution, `bash -c`, `sh -c` or `eval` was never seen, because `shell_parse` did not
read inside any of them.
"""
import importlib.util
import pathlib
import tempfile
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "gh-provenance-guard.py"
_spec = importlib.util.spec_from_file_location("gh_provenance_guard", HOOK)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

LINE = "Written by Claude Code session app-de."


def decide(command):
    verdict = guard.verdict_for(command, cwd=tempfile.gettempdir())
    return verdict[0] if verdict else None


class NestedCommandTests(unittest.TestCase):
    def assertDecisions(self, expected, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(expected, decide(command), f"{command!r}")

    def test_the_top_level_form_is_refused_as_before(self):
        self.assertDecisions("deny", "gh pr comment 500 --body 'lgtm'")

    def test_a_substitution_inside_double_quotes_is_read(self):
        self.assertDecisions(
            "deny",
            "echo \"$(gh pr comment 500 --body 'lgtm')\"",
            "X=\"$(gh issue create --title T --body B)\"",
        )

    def test_a_backtick_substitution_is_read(self):
        self.assertDecisions("deny", "X=`gh issue comment 5 --body lgtm`", "echo \"`gh pr review 500 --approve`\"")

    def test_a_string_run_by_bash_c_sh_c_or_eval_is_read(self):
        self.assertDecisions(
            "deny",
            "bash -c \"gh pr comment 500 --body lgtm\"",
            "sh -c 'gh issue comment 5 --body lgtm'",
            "bash -lc 'gh pr review 500 --approve'",
            'eval "gh issue edit 498 --add-label ready-for-agent"',
            "eval gh issue comment 5 --body lgtm",
        )

    def test_a_nested_write_that_carries_its_line_is_allowed(self):
        self.assertDecisions(
            None,
            f"bash -c 'gh pr comment 500 --body \"ok. {LINE}\"'",
            f"echo \"$(gh pr comment 500 --body 'ok. {LINE}')\"",
        )

    def test_a_leading_comment_line_hides_nothing_after_it(self):
        self.assertDecisions("deny", "# post it\ngh pr comment 500 --body 'lgtm'")
        self.assertDecisions(None, "# gh pr comment 500 --body lgtm", f"# x\ngh pr comment 500 --body 'ok. {LINE}'")

    def test_a_quote_or_hash_in_a_heredoc_body_inside_the_body_substitution_changes_nothing(self):
        # The repo's standard form. The heredoc is literal text, so a `"` or `#` in it neither ends the outer
        # double quotes nor starts a comment. Before the fix, `#` truncated the body (a signed body refused) and
        # an unbalanced `"` / `'` made the whole command untokenizable (an unsigned body allowed).
        body = "gh pr comment 5 --body \"$(cat <<'EOF'\nHe said \"don't\" # not a comment\n{}\nEOF\n)\""
        self.assertDecisions(None, body.format(LINE))
        self.assertDecisions("deny", body.format("unsigned"),
                             "gh pr comment 5 --body \"$(cat <<'EOF'\nHe said \"don't\".\nEOF\n)\"")

    def test_benign_nested_commands_stay_allowed(self):
        self.assertDecisions(
            None,
            "gh issue view 1",
            'echo "$(date)"',
            "git log $(git merge-base a b)..b",
            'echo "$(gh issue view 1 --json body)"',
            "bash -c 'gh pr list --state open'",
            "sh -c 'echo gh pr comment 5 --body hi'",
            "echo 'not run: $(gh pr comment 5 --body hi)'",
        )


if __name__ == "__main__":
    unittest.main()
