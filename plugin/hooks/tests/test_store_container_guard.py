#!/usr/bin/env python3
"""
Tests for store-container-guard.py, driven the way Claude Code drives it: a PreToolUse payload on stdin,
the decision read back from stdout.

    python3 -m unittest discover -s plugin/hooks/tests -v

The hook asks before a restore script and before a deploy script. The other decisions are pinned
beside them, so a change to one branch cannot quietly loosen another.
"""
import json
import pathlib
import subprocess
import sys
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "store-container-guard.py"


def decide(command):
    """'ask', 'deny' or None (allowed) for one Bash command."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    result = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, check=True)
    if not result.stdout.strip():
        return None
    return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"]


class RestoreScriptTests(unittest.TestCase):
    def test_asks_before_the_restore_script(self):
        self.assertEqual("ask", decide("Deploy/live/restore.sh app_backup_app_20260916_093300.zip --confirm-database app"))
        self.assertEqual("ask", decide("./Deploy/live/restore.sh x.zip --confirm-database app --no-safety-backup --force"))
        self.assertEqual("ask", decide("bash /srv/app/Deploy/live/restore.sh x.zip --confirm-database app"))
        self.assertEqual("ask", decide("cd /srv/app && Deploy/live/restore.sh x.zip --confirm-database app"))

    def test_asks_even_for_a_dry_run_and_with_stop_services(self):
        self.assertEqual("ask", decide("Deploy/live/restore.sh x.zip --confirm-database app --dry-run"))
        self.assertEqual("ask", decide("Deploy/live/restore.sh x.zip --confirm-database app --stop-services"))

    def test_the_reason_says_what_a_restore_costs(self):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "Deploy/live/restore.sh x.zip --confirm-database app"}})
        out = json.loads(subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, check=True).stdout)
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("restore.sh", reason)
        self.assertIn("every user is cut off", reason)
        self.assertIn("the live data changes", reason)
        self.assertIn("safety backup", reason)

    def test_help_and_quoting_it_in_text_are_not_matched(self):
        self.assertIsNone(decide("Deploy/live/restore.sh --help"))
        self.assertIsNone(decide("grep -n restore.sh Deploy/live/README.md"))
        self.assertIsNone(decide("cat <<'EOF'\nDeploy/live/restore.sh x.zip --confirm-database app\nEOF"))


class ExistingDecisionsTests(unittest.TestCase):
    def test_deploy_still_asks(self):
        self.assertEqual("ask", decide("Deploy/live/deploy.sh"))

    def test_destructive_store_operations_are_still_refused(self):
        self.assertEqual("deny", decide("docker compose -f Deploy/live/docker-compose.yml down -v"))
        self.assertEqual("deny", decide("docker volume rm app-postgres-data"))
        self.assertEqual("deny", decide("docker rm -f app-clickhouse"))

    def test_restartable_store_operations_still_ask(self):
        self.assertEqual("ask", decide("docker compose -f Deploy/live/docker-compose.yml restart postgres"))
        self.assertEqual("ask", decide("docker stop app-postgres"))

    def test_the_app_services_and_read_only_forms_are_still_allowed(self):
        self.assertIsNone(decide("docker compose -f Deploy/live/docker-compose.yml stop backend worker"))
        self.assertIsNone(decide("docker compose -p app-restore-proof rm -sfv pgproof chproof"))
        self.assertIsNone(decide("docker compose -p app-restart-proof rm -sf pgproof chproof apiproof workerproof"))
        self.assertIsNone(decide("docker ps"))
        self.assertIsNone(decide("docker logs app-postgres"))

    def test_the_user_authorised_prefix_still_lifts_a_refusal(self):
        self.assertIsNone(decide("KIT_STORE_OPS_APPROVED=1 docker volume rm app-postgres-data"))


class NestedCommandTests(unittest.TestCase):
    """
    bash runs a `$(…)` or backtick substitution anywhere but inside single quotes, and runs the string
    handed to `bash -c`, `sh -c` or `eval` as a command. At first this guard saw none of them, so wrapping a
    store-destroying command in one of those spellings walked straight past it. Every case is fed as JSON on
    stdin; nothing here is ever executed.
    """

    def assertDecisions(self, expected, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(expected, decide(command), f"{command!r}")

    def test_a_substitution_inside_double_quotes_is_read(self):
        self.assertDecisions(
            "deny",
            'echo "$(docker volume rm app-postgres-data)"',
            'X="$(docker rm -f app-clickhouse)"',
            'echo "done: $(docker compose -f Deploy/live/docker-compose.yml down -v)"',
        )
        self.assertDecisions("ask", 'echo "$(docker stop app-postgres)"')

    def test_a_backtick_substitution_is_read(self):
        self.assertDecisions(
            "deny",
            "echo `docker volume rm app-postgres-data`",
            'echo "`docker volume prune -f`"',
        )

    def test_a_string_run_by_bash_c_or_sh_c_is_read(self):
        self.assertDecisions(
            "deny",
            "bash -c 'docker volume rm app-postgres-data'",
            'sh -c "docker rm -f app-clickhouse"',
            "bash -lc 'docker volume rm app-clickhouse-data'",
            "/bin/sh -c 'docker compose down -v'",
            "sudo -u root bash -c 'cd /srv && docker volume rm app-postgres-data'",
            "bash -c 'echo \"$(docker volume rm app-postgres-data)\"'",
        )
        self.assertDecisions("ask", "bash -c 'Deploy/live/deploy.sh'", "sh -c 'docker restart app-postgres'")

    def test_process_wrappers_are_looked_through(self):
        # 2026-10-25: `setsid nohup Deploy/live/deploy.sh <sha> > log &` read as a `setsid` command, so three
        # deploys ran without the ask. Every process-control wrapper, with its own flags, is looked through.
        self.assertDecisions(
            "ask",
            "setsid nohup Deploy/live/deploy.sh 75f29f40 > /tmp/deploy.log 2>&1 < /dev/null &",
            "cd /srv && setsid nohup Deploy/live/deploy.sh abc &",
            "nice -n 10 Deploy/live/deploy.sh",
            "ionice -c 3 Deploy/live/deploy.sh",
            "stdbuf -oL Deploy/live/deploy.sh",
            "timeout 600 Deploy/live/deploy.sh",
            "timeout -k 5 600 docker restart app-postgres",
            "setsid -f nice -n 5 nohup Deploy/live/restore.sh",
        )
        self.assertDecisions("deny", "setsid nohup docker volume rm app-postgres-data", "timeout 30 docker rm -f app-postgres")

    def test_a_string_run_by_eval_is_read(self):
        self.assertDecisions(
            "deny",
            'eval "docker volume rm app-postgres-data"',
            "eval docker rm -f app-postgres",
        )

    def test_the_user_prefix_on_a_nested_shell_authorises_what_it_runs_but_not_a_substitution(self):
        # `bash -c` inherits the prefix's environment: it is the command the user prefixed. A substitution runs
        # before the prefixed command and is not the one the user named.
        self.assertIsNone(decide("KIT_STORE_OPS_APPROVED=1 bash -c 'docker volume rm app-postgres-data'"))
        self.assertEqual("deny", decide('KIT_STORE_OPS_APPROVED=1 echo "$(docker volume rm app-postgres-data)"'))

    def test_a_leading_comment_line_hides_nothing_after_it(self):
        self.assertDecisions("deny", "# x\ndocker volume rm app-postgres-data",
                             "docker ps # list\ndocker rm -f app-clickhouse")
        self.assertDecisions("ask", "# restart\ndocker stop app-postgres")
        self.assertDecisions(None, "# docker volume rm app-postgres-data", "echo a#b", "# x\ndocker ps")

    def test_benign_nested_commands_stay_allowed(self):
        self.assertDecisions(
            None,
            'echo "$(date)"',
            'echo "$(docker ps -q)"',
            "docker logs `docker ps -q --filter name=app-backend`",
            "bash -c 'docker ps'",
            "sh -c 'echo docker volume rm app-postgres-data'",
            "echo 'nothing runs in $(docker volume rm app-postgres-data) single quotes'",
            "git log $(git merge-base a b)..b",
            "gh issue view 1",
            "python3 -c 'print(1)'",
            "bash Scripts/some-script.sh -c 'docker volume rm app-postgres-data'",  # -c is the script's argument
        )


if __name__ == "__main__":
    unittest.main()
