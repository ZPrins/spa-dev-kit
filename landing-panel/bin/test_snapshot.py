#!/usr/bin/env python3
"""Tests for snapshot.py on a throwaway repository and a hand-built landing queue.

    python3 landing-panel/bin/test_snapshot.py

The queue here holds exactly the files land.sh and land-record.py write, in their documented shapes, so
these pin what the panel reads from each. Nothing touches a real queue, GitHub or the network.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parent / "snapshot.py"


def snapshot(*args, env=None):
    out = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=True,
                         env=dict(os.environ, **(env or {})))
    return json.loads(out.stdout)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.repo, self.queue, self.cache = root / "shop", root / "queue", root / "cache"
        self.repo.mkdir()
        (self.queue / "attempts").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        (self.repo / "scripts" / "landing").mkdir(parents=True)
        (self.repo / "scripts" / "landing" / "land.sh").write_text("#!/usr/bin/env bash\n")
        self.env = {"XDG_CACHE_HOME": str(self.cache)}
        self.now = time.time()

    def tearDown(self):
        self.tmp.cleanup()

    def read(self):
        return snapshot("--repo", str(self.repo), "--queue", str(self.queue), "--no-ci", env=self.env)

    def entry(self, pid, branch, sha, worktree, alone="0", result=None, age=60):
        self.queued = getattr(self, "queued", 0) + 1          # each entry its own place in the queue
        name = f"{int((self.now - age + self.queued) * 1e9)}-{pid}"
        (self.queue / f"{name}.entry").write_text(f"{pid}\t{branch}\t{sha}\t{alone}\t{worktree}\n")
        if result:
            (self.queue / f"{name}.result").write_text(result + "\n")

    def attempt(self, lead, attempt, riders, suspects=(), ended=None, outcome=None, kind="full", blame=None, log_text="", started=None):
        log = self.queue / f"train-{lead}-{attempt}.log"
        log.write_text(log_text)
        rider = lambda b, s: {"pid": 1, "branch": b, "sha": s, "entry": "x.entry"}
        (self.queue / "attempts" / f"{lead}-{attempt}.json").write_text(json.dumps({
            "v": 1, "lead": lead, "attempt": attempt, "log": str(log), "startedAt": started or self.now - 100, "kind": kind,
            "limit": 6, "suspectsBefore": 0, "riders": [rider(*r) for r in riders], "suspects": [rider(*s) for s in suspects],
            "blame": blame, "skipped": [], "endedAt": ended, "outcome": outcome, "reason": None, "landed": [],
            "refused": [], "suspectsAfter": None, "mainSha": None}))

    def test_a_repository_without_a_landing_train_reads_nothing(self):
        with tempfile.TemporaryDirectory() as other:
            subprocess.run(["git", "init", "-q", other], check=True)
            s = snapshot("--repo", other, "--no-ci", env=self.env)
            self.assertFalse(s["installed"])
            self.assertNotIn("entries", s)
        with tempfile.TemporaryDirectory() as nowhere:
            self.assertEqual("not inside a git repository", snapshot("--repo", nowhere, "--no-ci", env=self.env)["why"])

    def test_an_empty_queue_is_idle(self):
        s = self.read()
        self.assertTrue(s["installed"])
        self.assertEqual(("shop", [], None, [], [], 0, 6), (s["repo"], s["entries"], s["train"], s["needsFixing"], s["landings"], s["halving"], s["limit"]))
        self.assertIsNone(s["mainCi"])

    def test_an_entry_is_alive_only_while_its_process_runs_in_its_worktree(self):
        here = os.getcwd()
        self.entry(os.getpid(), "feat/live", "a" * 40, here)
        self.entry(os.getpid(), "feat/elsewhere", "b" * 40, "/somewhere/else")   # the pid is someone else's now
        self.entry(2 ** 22 - 3, "feat/gone", "c" * 40, here)
        alive = {e["branch"]: e["alive"] for e in self.read()["entries"]}
        self.assertEqual({"feat/live": True, "feat/elsewhere": False, "feat/gone": False}, alive)

    def test_a_running_train_names_its_riders_and_suspects_from_the_record_and_its_gates_from_the_log(self):
        lead = os.getpid()                       # a process that exists: the train is running
        self.entry(lead, "feat/a", "a" * 40, os.getcwd())
        self.entry(lead, "feat/b", "b" * 40, os.getcwd())
        clock = time.strftime("%H:%M:%S", time.localtime(self.now - 30))
        self.attempt(lead, 2, riders=[("feat/a", "a" * 40)], suspects=[("feat/a", "a" * 40), ("feat/b", "b" * 40)], kind="blame",
                     blame={"branch": "feat/a", "why": "it changes the failing test"},
                     log_text="[landing-reverts] ok: nothing undone\n[gates] change vs origin/main: code (x)\n"
                              "[gates] gates: format backend frontend \n"
                              f"[gates] {clock} started format: dotnet format\n"
                              f"\x1b[1m[gates] {clock} finished format: pass (7s)\x1b[0m\n"
                              f"[gates] {clock} started backend: dotnet test\n")
        (self.queue / "halving").write_text("2\n")
        s = self.read()
        t = s["train"]
        self.assertEqual((True, 2, "blame", "feat/a", True), (t["running"], t["attempt"], t["kind"], t["blameRun"], t["revertsOk"]))
        self.assertEqual([("format", "pass", 7), ("backend", "run", None), ("frontend", "wait", None)],
                         [(g["name"], g["state"], g["secs"]) for g in t["gates"]])
        self.assertAlmostEqual(self.now - 30, t["gates"][1]["startedAt"], delta=2)
        self.assertEqual({"feat/a": (True, True), "feat/b": (False, True)}, {e["branch"]: (e["inTrain"], e["suspect"]) for e in s["entries"]})
        self.assertEqual((2, 1), (s["halving"], s["limit"]))

    def test_a_train_whose_lead_died_or_whose_record_ended_is_not_running_and_nobody_rides(self):
        self.entry(os.getpid(), "feat/a", "a" * 40, os.getcwd())
        self.attempt(2 ** 22 - 3, 1, riders=[("feat/a", "a" * 40)])                       # the lead is gone
        s = self.read()
        self.assertFalse(s["train"]["running"])
        self.assertIsNone(s["entries"][0]["inTrain"])
        self.attempt(os.getpid(), 1, riders=[("feat/a", "a" * 40)], ended=self.now, outcome="green")
        self.assertFalse(self.read()["train"]["running"])

    def test_a_gate_usual_time_is_the_median_of_what_was_measured(self):
        clock = time.strftime("%H:%M:%S", time.localtime(self.now - 5))
        for n, secs in enumerate((10, 30, 20), start=1):
            self.attempt(os.getpid(), n, riders=[], started=self.now - 100 + n,
                         log_text=f"[gates] gates: backend \n[gates] {clock} finished backend: pass ({secs}s)\n")
            self.read()
        self.assertEqual(20, self.read()["train"]["gates"][0]["typical"])

    def test_history_gives_the_landings_and_what_needs_fixing(self):
        lines = [
            {"v": 1, "at": self.now - 300, "pid": 1, "branch": "feat/red", "sha": "r" * 40, "outcome": "red", "lead": 5, "attempt": 1,
             "log": "/q/train-5-1.log", "mainSha": None, "queuedAt": self.now - 900,
             "summary": {"reason": "red", "culprit": "yes (red alone)", "gates": ["backend"], "moreTests": 3, "log": "/q/train-5-1.log",
                         "tests": [{"name": f"Shop.Tests.T{i}", "error": "x"} for i in range(6)], "next": "fix it and land again"}},
            {"v": 1, "at": self.now - 200, "pid": 2, "branch": "feat/ok", "sha": "o" * 40, "outcome": "landed", "lead": 5, "attempt": 2,
             "log": None, "mainSha": "m" * 40, "queuedAt": self.now - 800},
            {"v": 1, "at": self.now - 100, "pid": 3, "branch": "feat/later", "sha": "l" * 40, "outcome": "red", "lead": 6, "attempt": 1,
             "log": None, "mainSha": None, "queuedAt": self.now - 500, "summary": {"reason": "red", "gates": [], "tests": []}},
            {"v": 1, "at": self.now - 50, "pid": 4, "branch": "feat/later", "sha": "l" * 40, "outcome": "landed", "lead": 7, "attempt": 1,
             "log": None, "mainSha": "n" * 40, "queuedAt": self.now - 90},
            {"v": 1, "at": self.now - 20, "pid": 5, "branch": "feat/blocked", "sha": "b" * 40, "outcome": "main-red", "lead": 8, "attempt": 1,
             "log": None, "mainSha": None, "queuedAt": self.now - 60},
        ]
        (self.queue / "history.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
        s = self.read()
        self.assertEqual(["feat/red · refused: gates red", "feat/ok", "feat/later · refused: gates red", "feat/later",
                          "feat/blocked · refused: main CI was red"], [x["label"] for x in s["landings"]])
        self.assertEqual([1, 1, 1, 2, 1], [x["tries"] for x in s["landings"]])
        # Only what a branch must fix: not the one that landed afterwards, and not main's own red.
        self.assertEqual(["feat/red"], [n["branch"] for n in s["needsFixing"]])
        need = s["needsFixing"][0]
        self.assertEqual((["backend"], 4, 5, "fix it and land again", "not re-queued"),
                         (need["gates"], len(need["tests"]), need["moreTests"], need["next"], need["status"]))
        self.entry(os.getpid(), "feat/red", "r" * 40, os.getcwd())
        self.assertEqual("queued again", self.read()["needsFixing"][0]["status"])


if __name__ == "__main__":
    unittest.main()
