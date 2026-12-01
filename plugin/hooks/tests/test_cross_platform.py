#!/usr/bin/env python3
"""
What the hooks must do the same way on Windows as on Linux, tested wherever these tests run.

    python3 -m unittest discover -s plugin/hooks/tests -v      (on Windows: python -m unittest ...)

Three things differ on Windows and each has let a guard go quiet:
  - the agent may run a command through the `PowerShell` tool, which a guard looking at `Bash` never sees;
  - an executable is named by a path with backslashes and `.exe`;
  - there may be no `python3`, or one that is only a shortcut printing "Python was not found".
"""
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HOOKS = pathlib.Path(__file__).resolve().parent.parent
BASH = shutil.which("bash")


def decide(hook, tool, command, extra_env=None):
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}, "cwd": os.getcwd()})
    env = dict(os.environ, DEV_KIT_CONFIG=os.devnull, **(extra_env or {}))
    out = subprocess.run([sys.executable, str(HOOKS / hook)], input=payload.encode("utf-8"), capture_output=True, env=env).stdout
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out.strip() else None


class PowerShellToolTests(unittest.TestCase):
    def test_each_guard_reads_a_powershell_command(self):
        self.assertEqual("deny", decide("git-shared-checkout-guard.py", "PowerShell", "git stash"))
        self.assertEqual("deny", decide("store-container-guard.py", "PowerShell", "docker compose down -v"))
        self.assertEqual("deny", decide("gh-provenance-guard.py", "PowerShell", "gh issue comment 5 --body lgtm"))
        # With nothing on PATH the CI state cannot be read, which asks: no network in a test, and never a pass.
        self.assertEqual("ask", decide("ci-green-guard.py", "PowerShell", "git push origin main", {"PATH": ""}))

    def test_powershell_spellings_are_read(self):
        git = "git-shared-checkout-guard.py"
        self.assertEqual("deny", decide(git, "PowerShell", "cd C:\\repo; git stash"))
        self.assertEqual("deny", decide(git, "PowerShell", "C:\\Tools\\Git\\cmd\\git.exe stash"))           # a backslash is a separator there
        self.assertEqual("deny", decide(git, "PowerShell", "& 'C:\\Program Files\\Git\\cmd\\git.exe' reset --hard"))
        self.assertEqual("deny", decide(git, "PowerShell", "git add `\n  -A"))                                 # a backtick continues the line
        self.assertEqual("deny", decide("store-container-guard.py", "PowerShell", "docker.exe volume rm app-postgres-data"))

    def test_harmless_powershell_commands_pass(self):
        self.assertIsNone(decide("git-shared-checkout-guard.py", "PowerShell", "git status; Get-ChildItem C:\\repo"))
        self.assertIsNone(decide("store-container-guard.py", "PowerShell", "docker ps"))
        self.assertIsNone(decide("gh-provenance-guard.py", "PowerShell", "gh issue list"))

    def test_another_tool_is_not_a_shell(self):
        self.assertIsNone(decide("git-shared-checkout-guard.py", "Read", "git stash"))


class WindowsExecutableTests(unittest.TestCase):
    def test_a_quoted_windows_path_to_the_executable_is_the_executable(self):
        self.assertEqual("deny", decide("git-shared-checkout-guard.py", "Bash", '"C:\\Program Files\\Git\\cmd\\git.exe" stash'))
        self.assertEqual("deny", decide("git-shared-checkout-guard.py", "Bash", "/c/Program\\ Files/Git/cmd/git.exe clean -fd"))
        self.assertEqual("deny", decide("store-container-guard.py", "Bash", "docker.exe compose down -v"))
        self.assertEqual("deny", decide("gh-provenance-guard.py", "Bash", "gh.exe pr comment 5 --body lgtm"))

    def test_input_is_utf8_whatever_the_console_says(self):
        # A Windows console code page would misread these bytes; a guard that then crashed would allow the command.
        env = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        self.assertEqual("deny", decide("gh-provenance-guard.py", "Bash", "gh issue comment 5 --body 'größer → fertig'", env))
        self.assertEqual("deny", decide("git-shared-checkout-guard.py", "Bash", "echo 'größer → fertig' && git stash", env))


@unittest.skipUnless(BASH, "the launcher is a bash script; Claude Code runs it in Git Bash on Windows")
class LauncherTests(unittest.TestCase):
    """run-python.sh with a PATH that holds only what each case puts there."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    # A stand-in program is a shell script. `/bin/sh` and forward slashes, so that it is the same file on
    # Windows, where Git Bash runs it and `C:\\...` in a script would lose its backslashes.
    PYTHON = sys.executable.replace("\\", "/")

    def script(self, name, body):
        path = self.bin / name
        path.write_bytes(("#!/bin/sh\n" + body + "\n").encode())
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def real_python_as(self, name):
        self.script(name, f'exec "{self.PYTHON}" "$@"')

    def launch(self, mode, command="docker compose down -v"):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        return subprocess.run([BASH, str(HOOKS / "run-python.sh"), mode, str(HOOKS / "store-container-guard.py")],
                              input=payload.encode(), capture_output=True, env={"PATH": str(self.bin), "DEV_KIT_CONFIG": os.devnull})

    def test_it_uses_python_when_there_is_no_python3(self):
        self.real_python_as("python")
        out = self.launch("closed")
        self.assertEqual("deny", json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"])

    def test_it_skips_a_python3_that_only_prints_that_python_was_not_found(self):
        self.script("python3", 'echo "Python was not found; run without arguments to install" >&2; exit 9009')
        self.real_python_as("python")
        out = self.launch("closed")
        self.assertEqual("deny", json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"])

    def test_it_uses_the_py_launcher_last(self):
        self.script("py", f'[ "$1" = "-3" ] && shift; exec "{self.PYTHON}" "$@"')
        out = self.launch("closed")
        self.assertEqual("deny", json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"])

    def test_a_guard_with_no_python_blocks_and_says_why(self):
        out = self.launch("closed", "ls")
        self.assertEqual(2, out.returncode)
        self.assertIn(b"no Python 3.9+ found", out.stderr)
        self.assertEqual(b"", out.stdout)

    def test_an_informing_hook_with_no_python_stays_out_of_the_way(self):
        out = self.launch("open")
        self.assertEqual((0, b"", b""), (out.returncode, out.stdout, out.stderr))

    def test_every_hook_command_in_the_plugin_goes_through_the_launcher(self):
        for manifest in (HOOKS / "hooks.json", HOOKS.parents[1] / "personal" / "quiet-output" / "hooks" / "hooks.json",
                         HOOKS.parents[1] / "personal" / "adhd-mode" / "hooks" / "hooks.json"):
            data = json.loads(manifest.read_text())
            for groups in data["hooks"].values():
                for group in groups:
                    for hook in group["hooks"]:
                        self.assertIn("run-python.sh", hook["command"], manifest)
                        script = hook["command"].rsplit("/", 1)[-1].rstrip('"')
                        self.assertTrue((manifest.parent / script).is_file(), f"{manifest}: {script} is not there")
            if manifest.parent == HOOKS:
                guards = [h for g in data["hooks"]["PreToolUse"] for h in g["hooks"] if "guard" in h["command"]]
                self.assertEqual(4, len(guards))
                self.assertTrue(all(" closed " in h["command"] for h in guards), "a guard must fail closed")
                self.assertTrue(all("PowerShell" in g["matcher"] for g in data["hooks"]["PreToolUse"]))


if __name__ == "__main__":
    unittest.main()
