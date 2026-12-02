#!/usr/bin/env python3
"""
Tests for kit_config.py and for what each guard does with a project's `.claude/dev-kit.json`.

    python3 -m unittest discover -s plugin/hooks/tests -v

Every other test file runs the guards on their defaults. These pin that a project's file changes the
rule, that an unreadable file falls back to the defaults instead of letting everything through, and
that a key of the wrong type is ignored.
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HOOKS = pathlib.Path(__file__).resolve().parent.parent


def decide(hook, command, config):
    """'ask', 'deny' or None for one Bash command, with `config` as the project's dev-kit.json text."""
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "dev-kit.json"
        path.write_text(config, encoding="utf-8")
        env = dict(os.environ, DEV_KIT_CONFIG=str(path))
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": tmp})
        out = subprocess.run([sys.executable, str(HOOKS / hook)], input=payload, capture_output=True,
                             text=True, check=True, env=env).stdout
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out.strip() else None


def load_module(name, config):
    """Import one hook in-process with `config` as its settings."""
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "dev-kit.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        old = os.environ.get("DEV_KIT_CONFIG")
        os.environ["DEV_KIT_CONFIG"] = str(path)
        try:
            spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HOOKS / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        finally:
            if old is None:
                del os.environ["DEV_KIT_CONFIG"]
            else:
                os.environ["DEV_KIT_CONFIG"] = old


class StoreGuardConfigTests(unittest.TestCase):
    HOOK = "store-container-guard.py"

    def test_a_project_names_its_own_stores(self):
        config = json.dumps({"store_services": ["redis"]})
        self.assertEqual("ask", decide(self.HOOK, "docker stop app-redis", config))
        self.assertEqual("deny", decide(self.HOOK, "docker volume rm app-redis-data", config))
        self.assertIsNone(decide(self.HOOK, "docker stop app-postgres", config))

    def test_a_project_names_its_own_deploy_script(self):
        config = json.dumps({"deploy_scripts": ["release.sh"]})
        self.assertEqual("ask", decide(self.HOOK, "ops/release.sh", config))
        self.assertIsNone(decide(self.HOOK, "ops/deploy.sh", config))

    def test_a_malformed_file_is_the_defaults_not_a_pass(self):
        self.assertEqual("deny", decide(self.HOOK, "docker rm -f app-postgres", "{not json"))
        self.assertEqual("deny", decide(self.HOOK, "docker rm -f app-postgres", "[1, 2]"))

    def test_a_key_of_the_wrong_type_is_ignored(self):
        config = json.dumps({"store_services": "nothing"})
        self.assertEqual("deny", decide(self.HOOK, "docker rm -f app-postgres", config))

    def test_an_empty_store_list_guards_no_container_but_still_refuses_down_v(self):
        config = json.dumps({"store_services": []})
        self.assertIsNone(decide(self.HOOK, "docker stop app-postgres", config))
        self.assertEqual("deny", decide(self.HOOK, "docker compose down -v", config))


class ProvenanceGuardConfigTests(unittest.TestCase):
    HOOK = "gh-provenance-guard.py"

    def test_a_project_names_its_own_go_ahead_label(self):
        config = json.dumps({"gated_label": "Go"})
        self.assertEqual("deny", decide(self.HOOK, "gh issue edit 5 --add-label go", config))
        self.assertIsNone(decide(self.HOOK, "gh issue edit 5 --add-label ready-for-agent", config))

    def test_an_empty_label_gates_no_label_and_still_requires_the_line(self):
        config = json.dumps({"gated_label": ""})
        self.assertIsNone(decide(self.HOOK, "gh issue edit 5 --add-label ready-for-agent", config))
        self.assertEqual("deny", decide(self.HOOK, "gh issue comment 5 --body lgtm", config))

    def test_the_owner_login_counts_as_the_owner(self):
        body = "gh issue comment 5 --body 'Approved. Typed by octo-owner.'"
        self.assertIsNone(decide(self.HOOK, body, json.dumps({"owner_login": "octo-owner"})))
        self.assertEqual("deny", decide(self.HOOK, body, json.dumps({})))


class CiGuardConfigTests(unittest.TestCase):
    def test_the_main_branch_is_the_projects(self):
        guard = load_module("ci-green-guard", {"main_branch": "trunk"})
        self.assertTrue(guard.push_targets_main(["origin", "trunk"], lambda: "feature"))
        self.assertTrue(guard.push_targets_main(["origin", "HEAD:refs/heads/trunk"], lambda: "feature"))
        self.assertFalse(guard.push_targets_main(["origin", "main"], lambda: "feature"))

    def test_only_ci_is_required_unless_a_pr_description_workflow_is_named(self):
        self.assertEqual(1, len(load_module("ci-green-guard", {}).PR_WORKFLOWS))
        guard = load_module("ci-green-guard", {"pr_body_workflow": ".github/workflows/pr-body.yml"})
        self.assertEqual([guard.WORKFLOW_PATH, ".github/workflows/pr-body.yml"], [w[0] for w in guard.PR_WORKFLOWS])

    def test_a_later_branch_of_the_chain_only_moves_through_promote_sh(self):
        guard = load_module("ci-green-guard", {"main_branch": "develop", "promotion_chain": ["develop", "staging", "live"]})

        class Any:
            cwd = "."

            def main_runs(self):
                return []

            def current_branch(self):
                return "staging"

        decide = lambda command: (guard.verdict_for(command, lambda: Any()) or (None,))[0]
        for command in ("git push origin staging", "git push origin HEAD:refs/heads/live", "git push -f origin +x:live",
                        "git push", "git push origin --delete live", "git push --all origin", 'bash -c "git push origin live"'):
            self.assertEqual("deny", decide(command), command)
        self.assertIn("promote.sh staging", guard.verdict_for("git push origin staging", lambda: Any())[1])
        self.assertEqual("ask", decide("git push origin develop"))                 # the landing branch: the old rule
        self.assertIsNone(decide("git push origin feature/x"))
        self.assertIsNone(decide("git push origin --tags"))

    def test_running_promote_sh_asks_and_looking_does_not(self):
        guard = load_module("ci-green-guard", {"main_branch": "develop", "promotion_chain": ["develop", "staging", "live"]})
        decide = lambda command: (guard.verdict_for(command, lambda: None) or (None,))[0]
        self.assertEqual("ask", decide("bash scripts/landing/promote.sh staging"))
        self.assertEqual("ask", decide("scripts/landing/promote.sh live --sign-off 'UAT passed, Sam, 3 March'"))
        self.assertEqual("ask", decide("cd repo && bash scripts/landing/promote.sh live --commit abc1234"))
        self.assertIsNone(decide("bash scripts/landing/promote.sh --status"))
        self.assertIsNone(decide("bash scripts/landing/promote.sh live --dry-run"))
        self.assertIsNone(decide("grep -n gate scripts/landing/promote.sh"))

    def test_without_a_chain_no_branch_but_main_is_special(self):
        guard = load_module("ci-green-guard", {})

        class Any:
            cwd = "."

            def main_runs(self):
                return []

            def current_branch(self):
                return "feature"

        self.assertIsNone(guard.verdict_for("git push origin test", lambda: Any()))
        self.assertIsNone(guard.verdict_for("git push origin prod", lambda: Any()))

    def test_the_ask_names_the_projects_landing_command(self):
        guard = load_module("ci-green-guard", {"land_command": "make land"})

        class Green:
            cwd = "."

            def main_runs(self):
                return []

            def current_branch(self):
                return "feature"

        decision, reason = guard.verdict_for("git push origin main", lambda: Green())
        self.assertEqual("ask", decision)
        self.assertIn("make land", reason)


if __name__ == "__main__":
    unittest.main()
