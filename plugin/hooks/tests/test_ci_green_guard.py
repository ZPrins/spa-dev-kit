#!/usr/bin/env python3
"""
Tests for ci-green-guard.py's command reading, with GitHub stubbed -- nothing here calls `gh` or executes a
command.

    python3 -m unittest discover -s plugin/hooks/tests -v

The guard's rules (which CI states refuse a merge or a push) are pinned by its own `--selftest`. This file pins
WHERE it looks for a merge or a push. a `gh pr merge` or a `git push origin main` inside a
double-quoted `$(…)`, a backtick substitution, `bash -c`, `sh -c` or `eval` was never seen, because
`shell_parse` did not read inside any of them.

WHICH runs decide a push to `main` is pinned too: `push` runs of the CI workflow, and no others. The guard and a
red-main reporter once counted different events; both must count push only, because a dispatched run can skip
push-only checks. Those tests stub `gh api` itself, with a fake that filters the way GitHub does, because
part of the rule is in the query string and a stubbed `main_runs()` cannot see it.
"""
import importlib.util
import pathlib
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "ci-green-guard.py"
_spec = importlib.util.spec_from_file_location("ci_green_guard", HOOK)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


def run(conclusion, path=guard.WORKFLOW_PATH):
    return {"id": 1, "head_sha": "a" * 40, "status": "completed", "conclusion": conclusion,
            "created_at": "2026-09-24T10:00:00Z", "path": path, "html_url": ""}


class RedStub:
    """A PR whose CI run is red, and a `main` whose latest run is red."""
    cwd, repo = ".", guard.DEFAULT_REPO

    def pr_head(self, number):
        return 72, "a" * 40

    def runs_for_sha(self, sha):
        return [run("failure"), run("success", path=guard.CHANGE_CLASS_PATH)]

    def main_runs(self):
        return [run("failure")]

    def current_branch(self):
        return "feature"


def decide(command):
    verdict = guard.verdict_for(command, RedStub)
    return verdict[0] if verdict else None


class NestedCommandTests(unittest.TestCase):
    def assertDecisions(self, expected, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(expected, decide(command), f"{command!r}")

    def test_the_top_level_forms_are_refused_as_before(self):
        self.assertDecisions("deny", "gh pr merge 72 --squash", "git push origin main")

    def test_a_substitution_inside_double_quotes_is_read(self):
        self.assertDecisions("deny", 'echo "$(gh pr merge 72 --squash)"', 'X="$(git push origin HEAD:main)"')

    def test_a_backtick_substitution_is_read(self):
        self.assertDecisions("deny", "echo `gh pr merge 72 --squash`", 'echo "`git push origin main`"')

    def test_a_string_run_by_bash_c_sh_c_or_eval_is_read(self):
        self.assertDecisions(
            "deny",
            "bash -c 'gh pr merge 72 --squash'",
            'sh -c "git push origin main"',
            "bash -lc 'cd /srv && git push origin main'",
            "/bin/sh -c 'gh pr merge 72'",
            'eval "gh pr merge 72 --squash"',
            "eval git push origin main",
        )

    def test_the_user_prefix_on_a_nested_shell_authorises_what_it_runs(self):
        self.assertIsNone(decide("KIT_CI_RED_APPROVED=1 bash -c 'gh pr merge 72 --squash'"))
        self.assertEqual("deny", decide('KIT_CI_RED_APPROVED=1 echo "$(gh pr merge 72)"'))

    def test_a_leading_comment_line_hides_nothing_after_it(self):
        self.assertDecisions("deny", "# land it\ngh pr merge 72 --squash", "# x\ngit push origin main")
        self.assertDecisions(None, "# gh pr merge 72", "# x\ngit status")

    def test_benign_nested_commands_stay_allowed(self):
        self.assertDecisions(
            None,
            "git log $(git merge-base a b)..b",
            'echo "$(date)"',
            "gh issue view 1",
            'echo "$(gh pr view 72 --json state)"',
            "bash -c 'git push -u origin feature'",
            "sh -c 'echo gh pr merge 72'",
            "echo 'not run: $(gh pr merge 72)'",
        )


def main_run(event, conclusion, created, path=guard.WORKFLOW_PATH, status="completed"):
    return {"id": 1, "head_sha": "a" * 40, "status": status, "conclusion": conclusion, "event": event,
            "created_at": created, "path": path, "html_url": "", "head_branch": "main"}


def fake_gh_api(runs):
    """`gh api <path>` over `runs`, honouring what GitHub honours: the workflow in the path, `event=`, `per_page=`."""
    def gh_json(path):
        route, _, query = path.partition("?")
        params = dict(kv.split("=", 1) for kv in query.split("&") if "=" in kv)
        found = sorted(runs, key=lambda r: r["created_at"], reverse=True)
        if "/actions/workflows/" in route:
            workflow = route.split("/actions/workflows/", 1)[1].split("/", 1)[0]
            found = [r for r in found if r["path"].endswith("/" + workflow)]
        if "event" in params:
            found = [r for r in found if r["event"] == params["event"]]
        return {"workflow_runs": found[:int(params.get("per_page", 30))]}
    return gh_json


class OtherRepositoryTests(unittest.TestCase):
    """`git -C <dir> push` is judged on the repository in <dir>, not on the one the session started in."""

    def test_a_push_from_another_checkout_asks_about_that_repository(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as other:
            subprocess.run(["git", "init", "-q", other], check=True)
            subprocess.run(["git", "-C", other, "remote", "add", "origin", "https://github.com/someone/other-repo.git"], check=True)
            asked = []

            class Session:
                cwd, repo = ".", "acme/app"

                def main_runs(self):
                    asked.append(self.repo)
                    return [run("failure")]

                def current_branch(self):
                    return "feature"

            # Forward slashes: a Windows path typed into bash with backslashes is not the path any more.
            where = other.replace("\\", "/")
            verdict = guard.verdict_for(f"git -C {where} push origin main", lambda: Session())
        self.assertEqual(["someone/other-repo"], asked)
        self.assertEqual("deny", verdict[0])


class MainRunPopulationTests(unittest.TestCase):
    """A push to `main` is judged on push runs of the CI workflow, and no others."""

    def decide_push(self, runs):
        gh = guard.GitHub.__new__(guard.GitHub)
        gh.cwd, gh.repo = ".", guard.DEFAULT_REPO
        real, guard.gh_json = guard.gh_json, fake_gh_api(runs)
        try:
            verdict = guard.verdict_for("git push origin main", lambda: gh)
        finally:
            guard.gh_json = real
        return verdict[0] if verdict else None

    def test_a_green_manual_dispatch_newer_than_a_red_push_still_refuses_the_push(self):
        # The loosening this population exists to prevent: a dispatched run skips ci.yml's push-only checks.
        self.assertEqual("deny", self.decide_push([
            main_run("workflow_dispatch", "success", "2026-10-12T11:00:00Z"),
            main_run("push", "failure", "2026-10-12T10:00:00Z")]))

    def test_a_red_manual_dispatch_newer_than_a_green_push_still_only_asks(self):
        self.assertEqual("ask", self.decide_push([
            main_run("workflow_dispatch", "failure", "2026-10-12T11:00:00Z"),
            main_run("push", "success", "2026-10-12T10:00:00Z")]))

    def test_a_red_push_still_refuses_and_a_green_one_still_asks(self):
        self.assertEqual("deny", self.decide_push([main_run("push", "failure", "2026-10-12T10:00:00Z")]))
        self.assertEqual("ask", self.decide_push([main_run("push", "success", "2026-10-12T10:00:00Z")]))

    def test_a_run_of_any_other_event_never_decides(self):
        # A fork's pull request from its own `main` reports head_branch `main`; a scheduled run could too.
        for event in ("pull_request", "schedule", "workflow_run"):
            with self.subTest(event=event):
                self.assertEqual("ask", self.decide_push([
                    main_run(event, "failure", "2026-10-12T11:00:00Z"),
                    main_run("push", "success", "2026-10-12T10:00:00Z")]))
                self.assertEqual("deny", self.decide_push([
                    main_run(event, "success", "2026-10-12T11:00:00Z"),
                    main_run("push", "failure", "2026-10-12T10:00:00Z")]))

    def test_the_other_workflows_that_run_on_main_do_not_push_the_ci_runs_off_the_page(self):
        # Measured 2026-10-12: of the 20 newest runs on `main` across all workflows and events, 4 were CI; the rest
        # were the two reporters (one each per CI run, pull requests included) and dependabot.
        noise = [main_run("workflow_run", "success", f"2026-10-12T11:{m:02d}:00Z",
                          path=".github/workflows/report-main-ci-conclusion.yml") for m in range(40)]
        self.assertEqual("deny", self.decide_push(noise + [main_run("push", "failure", "2026-10-12T10:00:00Z")]))

    def test_another_workflow_that_runs_on_a_push_to_main_does_not_either(self):
        # The first query listed every workflow's push runs and kept CI's; a second push workflow on `main`
        # would have halved the page.
        noise = [main_run("push", "success", f"2026-10-12T11:{m:02d}:00Z", path=".github/workflows/other.yml")
                 for m in range(40)]
        self.assertEqual("deny", self.decide_push(noise + [main_run("push", "failure", "2026-10-12T10:00:00Z")]))


if __name__ == "__main__":
    unittest.main()
