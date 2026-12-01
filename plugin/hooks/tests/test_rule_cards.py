#!/usr/bin/env python3
"""
Tests for rule-cards.py, the PreToolUse hook that hands the agent a rule card when a tool call touches
the area the card governs.

    python3 -m unittest discover -s plugin/hooks/tests -v

The hook is fail-open by design: a card whose pattern misses its territory delivers nothing and nobody
sees it. "The pattern matches something" proves nothing, so the kit's own cards are pinned here against
the paths and commands each must fire on, and against ones it must not.
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
import uuid

sys.dont_write_bytecode = True

HOOK = pathlib.Path(__file__).resolve().parent.parent / "rule-cards.py"
_spec = importlib.util.spec_from_file_location("rule_cards", HOOK)
rule_cards = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rule_cards)

KIT = {c["name"]: c for c in rule_cards.cards_in(rule_cards.KIT_CARDS, "kit")}

# card -> (absolute paths that must fire it, absolute paths that must not)
PATHS = {
    "ui-page": (["/repo/frontend/src/pages/Orders.tsx", "/repo/web/src/pages/orders/OrdersPage.css",
                 "/repo/.claude/worktrees/x/frontend/src/pages/Orders.jsx"],
                ["/repo/frontend/src/components/Button.tsx", "/repo/frontend/src/pages/Orders.test.tsx",
                 "/repo/backend/Pages/Index.cshtml"]),
    "api-endpoint": (["/repo/backend/Orders/OrdersController.cs", "/repo/backend/Modules/Orders/Api/OrderEndpoints.cs",
                      "/repo/backend/Contracts/OrderDto.cs", "/repo/frontend/src/api/client.ts"],
                     ["/repo/backend/Orders/OrderService.cs", "/repo/frontend/src/pages/Orders.tsx"]),
    "migration": (["/repo/backend/Migrations/20260101120000_AddOrders.cs",
                   "/repo/backend/Modules/Orders/Infrastructure/Migrations/20260101120000_AddOrders.Designer.cs"],
                  ["/repo/backend/Orders/Order.cs", "/repo/docs/Migrations/notes.md"]),
    "database-query": (["/repo/backend/Orders/OrderRepository.cs", "/repo/backend/Reporting/SalesReadModel.cs",
                        "/repo/backend/Data/OrderQueries.cs", "/repo/db/reports/top_customers.sql"],
                       ["/repo/backend/Orders/OrdersController.cs", "/repo/frontend/src/pages/Orders.tsx"]),
    "writing-tests": (["/repo/tests/Orders/OrderServiceTests.cs", "/repo/frontend/src/pages/Orders.test.tsx",
                       "/repo/frontend/e2e/orders.spec.ts"],
                      ["/repo/backend/Orders/OrderService.cs", "/repo/frontend/src/pages/Orders.tsx"]),
    "security": (["/repo/backend/Identity/AuthController.cs", "/repo/backend/Program.cs",
                  "/repo/backend/Security/TokenService.cs", "/repo/backend/appsettings.Production.json",
                  "/repo/backend/Uploads/UploadController.cs"],
                 ["/repo/backend/Orders/OrderService.cs", "/repo/frontend/src/pages/Orders.tsx"]),
    "tenancy-scope": (["/repo/backend/Tenancy/TenantContext.cs", "/repo/backend/Orders/OrderTenantFilter.cs",
                       "/repo/backend/Shared/CompanyScope.cs"],
                      ["/repo/backend/Orders/OrderService.cs"]),
    "background-work": (["/repo/backend/Jobs/NightlyExportJob.cs", "/repo/backend/Workers/EmailWorker.cs",
                         "/repo/backend/Orders/OrderExpiryBackgroundService.cs"],
                        ["/repo/backend/Orders/OrderService.cs"]),
    "gateway": (["/repo/deploy/nginx/gateway.conf", "/repo/Deploy/live/nginx.conf", "/repo/ops/docker-compose.yml",
                 "/repo/deploy/Dockerfile"],
                ["/repo/backend/Orders/OrderService.cs", "/repo/frontend/vite.config.ts"]),
    "observability": (["/repo/backend/Observability/Metrics.cs", "/repo/backend/Health/HealthEndpoints.cs",
                       "/repo/backend/Logging/RequestLogMiddleware.cs"],
                      ["/repo/backend/Orders/OrderService.cs"]),
}
# card -> (commands that must fire it, commands that must not)
COMMANDS = {
    "verification": (["dotnet test", "dotnet test --no-build --filter Category=Database", "npm test -- --run",
                      "npm --prefix frontend run test", "npx vitest run", "npx playwright test",
                      "bash scripts/landing/gates.sh --quick"],
                     ["dotnet build", "git status", "npm run lint"]),
    "landing": (["bash scripts/landing/land.sh", "git push origin main", "git commit -m x", "gh pr merge 5 --squash"],
                ["git status", "git log -1", "dotnet test"]),
}


def run_hook(payload, env=None):
    out = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True,
                         env=dict(os.environ, **(env or {})))
    return out.returncode, out.stdout


def context_of(stdout):
    return json.loads(stdout)["hookSpecificOutput"]["additionalContext"] if stdout.strip() else ""


class KitCardTests(unittest.TestCase):
    def test_every_kit_card_parses_and_is_short(self):
        files = sorted(rule_cards.KIT_CARDS.glob("*.md"))
        self.assertTrue(files, "the kit ships no cards")
        self.assertEqual(len(files), len(KIT), "a card file did not parse, or two share a name")
        for name, card in KIT.items():
            self.assertTrue(card["paths"] or card["commands"], f"{name} can never fire")
            self.assertTrue(card["body"], f"{name} says nothing")
            self.assertLessEqual(len(card["body"].split("\n")), 22, f"{name} is too long to be a card")

    def test_every_kit_card_is_pinned_here(self):
        self.assertEqual(set(KIT), set(PATHS) | set(COMMANDS))

    def test_every_card_names_a_contract_that_exists(self):
        contracts = pathlib.Path(__file__).resolve().parents[3] / "contracts"
        for name, card in KIT.items():
            cited = [w.strip("`.,()") for w in card["body"].split() if "docs/contracts/" in w]
            self.assertTrue(cited, f"{name} points at no contract")
            for path in cited:
                self.assertTrue((contracts / pathlib.Path(path).name).is_file(), f"{name} cites {path}, which is not in contracts/")

    def test_each_path_card_fires_on_its_territory_and_nowhere_else_listed(self):
        for name, (fire, quiet) in PATHS.items():
            for path in fire:
                self.assertIn(name, [c["name"] for c in rule_cards.matching(list(KIT.values()), path, "")], f"{name} missed {path}")
            for path in quiet:
                self.assertNotIn(name, [c["name"] for c in rule_cards.matching(list(KIT.values()), path, "")], f"{name} fired on {path}")

    def test_each_command_card_fires_on_its_commands_and_no_others_listed(self):
        for name, (fire, quiet) in COMMANDS.items():
            for command in fire:
                self.assertIn(name, [c["name"] for c in rule_cards.matching(list(KIT.values()), "", command)], f"{name} missed {command!r}")
            for command in quiet:
                self.assertNotIn(name, [c["name"] for c in rule_cards.matching(list(KIT.values()), "", command)], f"{name} fired on {command!r}")


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)
        self.cards = self.project / ".claude" / "rule-cards"
        self.cards.mkdir(parents=True)
        self.env = {"CLAUDE_PROJECT_DIR": str(self.project)}

    def tearDown(self):
        self.tmp.cleanup()

    def card(self, filename, text):
        (self.cards / filename).write_text(text, encoding="utf-8")

    def edit(self, path, session=None):
        return run_hook({"tool_name": "Edit", "session_id": session or uuid.uuid4().hex,
                         "tool_input": {"file_path": path}, "cwd": str(self.project)}, self.env)

    def test_a_project_card_fires_on_its_paths(self):
        self.card("billing.md", "---\nname: billing\npaths: /Billing/\n---\nMoney is decimal, never double.\n")
        rc, out = self.edit("/repo/backend/Billing/Invoice.cs")
        self.assertEqual(0, rc)
        self.assertIn("Money is decimal", context_of(out))

    def test_a_windows_path_fires_the_same_cards(self):
        self.card("billing.md", "---\nname: billing\npaths: /Billing/\n---\nMoney is decimal, never double.\n")
        self.assertIn("Money is decimal", context_of(self.edit("C:\\repo\\backend\\Billing\\Invoice.cs")[1]))
        self.assertIn("Contract 08", context_of(self.edit("C:\\repo\\frontend\\src\\pages\\Orders.tsx")[1]))
        self.assertIn("Contract 07", context_of(self.edit("D:\\work\\app\\backend\\Migrations\\20260101120000_AddOrders.cs")[1]))

    def test_a_card_is_delivered_once_per_session(self):
        self.card("billing.md", "---\nname: billing\npaths: /Billing/\n---\nMoney is decimal, never double.\n")
        session = uuid.uuid4().hex
        self.assertIn("Money is decimal", context_of(self.edit("/repo/backend/Billing/Invoice.cs", session)[1]))
        self.assertEqual("", self.edit("/repo/backend/Billing/Invoice.cs", session)[1].strip())
        self.assertIn("Money is decimal", context_of(self.edit("/repo/backend/Billing/Invoice.cs")[1]))

    def test_a_project_card_replaces_the_kit_card_of_the_same_name(self):
        self.card("ui-page.md", "---\nname: ui-page\npaths: /screens/\n---\nOur pages live in screens.\n")
        self.assertIn("Our pages live in screens", context_of(self.edit("/repo/app/screens/Home.tsx")[1]))
        self.assertNotIn("ui-page", [c["name"] for c in rule_cards.matching(
            rule_cards.load_cards(str(self.project)), "/repo/frontend/src/pages/Orders.tsx", "") if c["source"].startswith("kit")])

    def test_an_empty_project_card_switches_the_kit_card_off(self):
        self.card("ui-page.md", "---\nname: ui-page\n---\n")
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.project)
        try:
            names = [c["name"] for c in rule_cards.load_cards(str(self.project))]
        finally:
            del os.environ["CLAUDE_PROJECT_DIR"]
        self.assertNotIn("ui-page", names)
        self.assertIn("migration", names)

    def test_a_command_card_fires_on_a_bash_call(self):
        self.card("seed.md", "---\nname: seed\ncommands: \\bseed-db\\b\n---\nSeeding wipes the dev database.\n")
        rc, out = run_hook({"tool_name": "Bash", "session_id": uuid.uuid4().hex,
                            "tool_input": {"command": "make seed-db"}, "cwd": str(self.project)}, self.env)
        self.assertIn("Seeding wipes", context_of(out))

    def test_a_broken_card_is_skipped_and_the_rest_still_work(self):
        self.card("broken.md", "---\nname: broken\npaths: ([unclosed\n---\nNever shown.\n")
        self.card("notacard.md", "No header here.\n")
        self.card("billing.md", "---\nname: billing\npaths: /Billing/\n---\nMoney is decimal, never double.\n")
        rc, out = self.edit("/repo/backend/Billing/Invoice.cs")
        self.assertEqual(0, rc)
        self.assertIn("Money is decimal", context_of(out))
        self.assertNotIn("Never shown", out)

    def test_invalid_json_exits_zero_with_no_output(self):
        out = subprocess.run([sys.executable, str(HOOK)], input="{not json", capture_output=True, text=True)
        self.assertEqual((0, ""), (out.returncode, out.stdout))

    def test_an_unrelated_edit_delivers_nothing(self):
        self.assertEqual("", self.edit("/repo/README.md")[1].strip())

    def test_it_never_returns_a_permission_decision(self):
        self.card("billing.md", "---\nname: billing\npaths: /Billing/\n---\nMoney is decimal, never double.\n")
        out = json.loads(self.edit("/repo/backend/Billing/Invoice.cs")[1])
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])


if __name__ == "__main__":
    unittest.main()
