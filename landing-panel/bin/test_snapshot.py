#!/usr/bin/env python3
"""Tests for snapshot.py on a throwaway repository and a hand-built landing queue.

    python3 landing-panel/bin/test_snapshot.py        (on Windows: python landing-panel/bin/test_snapshot.py)

The queue here holds exactly the files land.sh and land-record.py write, in their documented shapes, and the
locks land.sh's helper holds, so these pin what the panel reads from each. Nothing touches a real queue,
GitHub or the network. It runs on Linux and on Windows.
"""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parent / "snapshot.py"
_spec = importlib.util.spec_from_file_location("snapshot", SCRIPT)
snap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snap)


def snapshot(*args, env=None):
    out = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, check=True,
                         env=dict(os.environ, **(env or {})))
    return json.loads(out.stdout.decode("utf-8"))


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
        self.queued = 0
        self.held = []          # the locks this test holds, as a running landing would

    def tearDown(self):
        for fd in self.held:
            snap.unlock(fd)
            os.close(fd)
        self.tmp.cleanup()

    def read(self):
        return snapshot("--repo", str(self.repo), "--queue", str(self.queue), "--no-ci", env=self.env)

    def hold(self, path):
        """Holds the lock on `path`, as land-lock.py does for a running landing. Returns a function that lets go."""
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        self.assertTrue(snap.try_lock(fd), f"could not lock {path}")
        self.held.append(fd)

        def release():
            self.held.remove(fd)
            snap.unlock(fd)
            os.close(fd)
        return release

    def entry(self, pid, branch, sha, alive=True, alone="0", result=None, age=60):
        """One queue entry; `alive` holds its .alive lock, as its landing would. Returns the release function."""
        self.queued += 1
        name = f"{int((self.now - age + self.queued) * 1e9)}-{pid}"
        (self.queue / f"{name}.entry").write_text(f"{pid}\t{branch}\t{sha}\t{alone}\t/some/worktree\n")
        if result:
            (self.queue / f"{name}.result").write_text(result + "\n")
        return self.hold(str(self.queue / f"{name}.alive")) if alive else None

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
        self.assertEqual(("shop", [], None, [], [], [], 0, 6, "main"),
                         (s["repo"], s["entries"], s["train"], s["prequeue"], s["needsFixing"], s["landings"], s["halving"], s["limit"], s["branch"]))
        self.assertIsNone(s["mainCi"])
        self.assertGreater(s["host"]["memTotalMb"], 0)
        self.assertGreater(s["host"]["cores"], 0)
        # Processor use is read on Linux and on Windows alike: the first time over a fifth of a second,
        # after that since the reading before.
        self.assertIsInstance(s["host"]["cpu"], float)
        self.assertTrue(0.0 <= s["host"]["cpu"] <= 1.0, s["host"]["cpu"])
        again = self.read()["host"]["cpu"]
        self.assertTrue(isinstance(again, float) and 0.0 <= again <= 1.0, again)

    def test_the_host_reports_its_disk_and_its_network(self):
        s = self.read()
        (self.repo / "noise.bin").write_bytes(os.urandom(4 * 2**20))           # something for the disk to do
        time.sleep(0.3)
        s = self.read()
        disk, net = s["host"]["disk"], s["host"]["net"]
        print("\nhost as this machine reports it:", json.dumps(s["host"]))
        self.assertGreater(disk["totalGb"], 0)
        self.assertTrue(0 <= disk["freeGb"] <= disk["totalGb"], disk)
        for key in ("readMbps", "writeMbps"):                                 # a rate, or None where the machine does not say
            self.assertTrue(disk[key] is None or (isinstance(disk[key], (int, float)) and 0 <= disk[key] < 100000), disk)
        if net is not None:
            for key in ("downMbps", "upMbps"):
                self.assertTrue(net[key] is None or (isinstance(net[key], (int, float)) and 0 <= net[key] < 100000), net)
        # Linux reports all of it. Windows reports all Windows has: the same figures, and no load average.
        self.assertEqual({"cpu", "load", "cores", "memTotalMb", "memAvailMb", "disk", "net"}, set(s["host"]))
        if os.name == "nt":
            self.assertIsNone(s["host"]["load"])
        else:
            self.assertEqual(3, len(s["host"]["load"]))
        self.assertEqual({"totalGb", "freeGb", "readMbps", "writeMbps"}, set(disk))
        self.assertIsNotNone(net, "this machine reports no network counters")
        self.assertEqual({"downMbps", "upMbps"}, set(net))
        self.assertIsNotNone(disk["writeMbps"], "this machine reports no disk counters")

    @unittest.skipUnless(shutil.which("cksum"), "needs the cksum program land.sh uses")
    def test_the_queue_it_reads_by_default_is_the_one_land_sh_writes(self):
        common = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, check=True).stdout          # the bytes land.sh pipes to cksum
        repo_id = subprocess.run(["cksum"], input=common, capture_output=True, check=True).stdout.split()[0].decode()
        s = snapshot("--repo", str(self.repo), "--no-ci", env=dict(self.env, LAND_QUEUE=""))
        self.assertEqual(f"land-queue-{repo_id}", os.path.basename(s["queue"]))

    def test_an_entry_is_alive_only_while_the_lock_on_its_alive_file_is_held(self):
        release = self.entry(11, "feat/live", "a" * 40)
        self.entry(12, "feat/never-marked", "b" * 40, alive=False)
        gone = self.entry(13, "feat/gone", "c" * 40)
        gone()                                                     # its landing ended: the file stays, unlocked
        alive = {e["branch"]: e["alive"] for e in self.read()["entries"]}
        self.assertEqual({"feat/live": True, "feat/never-marked": False, "feat/gone": False}, alive)
        release()
        self.assertFalse(self.read()["entries"][0]["alive"])

    def test_a_running_train_names_its_riders_and_suspects_from_the_record_and_its_gates_from_the_log(self):
        lead = 4242
        self.entry(lead, "feat/a", "a" * 40)                       # the lead's own landing is alive
        self.entry(77, "feat/b", "b" * 40)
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
        release = self.entry(4242, "feat/a", "a" * 40)
        self.attempt(4242, 1, riders=[("feat/a", "a" * 40)])
        self.assertTrue(self.read()["train"]["running"])
        release()                                                  # the lead died: its lock is gone, its record still open
        s = self.read()
        self.assertFalse(s["train"]["running"])
        self.assertIsNone(s["entries"][0]["inTrain"])
        self.entry(4243, "feat/b", "b" * 40)
        self.attempt(4243, 1, riders=[("feat/b", "b" * 40)], ended=self.now, outcome="green", started=self.now - 50)
        self.assertFalse(self.read()["train"]["running"])

    def test_a_gate_usual_time_is_the_median_of_what_was_measured(self):
        clock = time.strftime("%H:%M:%S", time.localtime(self.now - 5))
        for n, secs in enumerate((10, 30, 20), start=1):
            self.attempt(4242, n, riders=[], started=self.now - 100 + n,
                         log_text=f"[gates] gates: backend \n[gates] {clock} finished backend: pass ({secs}s)\n")
            self.read()
        self.assertEqual(20, self.read()["train"]["gates"][0]["typical"])

    def test_a_landing_in_its_checks_before_the_queue_is_listed_while_its_mark_is_locked(self):
        (self.queue / "pre-501.info").write_text(f"feat/checking\t{self.now - 40:.0f}\tquick gates\n")
        release = self.hold(str(self.queue / "pre-501.checking"))
        (self.queue / "pre-502.info").write_text(f"feat/died\t{self.now - 90:.0f}\tchecks\n")
        (self.queue / "pre-502.checking").write_text("")           # its landing was killed: nobody holds the lock
        release_blank = self.hold(str(self.queue / "pre-503.checking"))   # locked, but it has not said who it is yet
        s = self.read()
        self.assertEqual([(501, "feat/checking", "quick gates")], [(p["pid"], p["branch"], p["stage"]) for p in s["prequeue"]])
        self.assertAlmostEqual(self.now - 40, s["prequeue"][0]["since"], delta=1)
        release()
        release_blank()
        self.assertEqual([], self.read()["prequeue"])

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
        self.entry(99, "feat/red", "r" * 40)                       # its session landed it again, and is alive
        self.assertEqual("queued again", self.read()["needsFixing"][0]["status"])

    def test_keep_warm_is_summed_over_the_sessions_that_wrote_a_status(self):
        self.assertIsNone(self.read()["keepWarm"])                  # the plugin is not in use: no line at all
        folder = self.cache / "spa-dev-kit" / "keep-warm"
        folder.mkdir(parents=True)
        now = time.time()

        def session(name, checked_ago, last_sent_ago, forks=(), stopped=None):
            (folder / f"{name}.json").write_text(json.dumps({
                "v": 1, "checkedAt": now - checked_ago, "lastSentAt": now - last_sent_ago, "tickAnchor": now - 7200,
                "tickSecs": 300, "idleSecs": 3000, "stopped": stopped,
                "forks": [{"at": now - ago, "ok": ok} for ago, ok in forks]}))

        session("in-use", 20, 60)                                    # used a minute ago: 49 minutes to its limit
        session("idle", 30, 2700, forks=[(2700, True), (9000, True)])  # pinged 45 min ago (and once outside the hour)
        session("failed", 40, 600, forks=[(600, False)])
        session("stopped", 50, 2990, stopped="the cache was already cold")
        session("closed", 1200, 1300, forks=[(1300, True)])           # silent for 20 minutes: not open, its ping still counts
        session("ancient", 90000, 90000)
        (folder / "broken.json").write_text("{not json")
        k = self.read()["keepWarm"]
        self.assertEqual((4, 2, 3, 2), (k["sessions"], k["pinged"], k["sent"], k["replied"]))
        self.assertAlmostEqual(now - 600, k["lastAt"], delta=2)
        # The idle session is the nearest to its limit: 3000 - 2700 = 300 s away, on its next five-minute tick.
        self.assertTrue(now + 290 <= k["nextAt"] <= now + 610, k["nextAt"] - now)
        self.assertFalse((folder / "ancient.json").exists())         # a day old: removed

    def test_the_branch_changes_land_on_is_read_from_the_settings(self):
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "dev-kit.json").write_text('{ "main_branch": "develop", "land_train_cap": 4 }')
        s = self.read()
        self.assertEqual(("develop", 4), (s["branch"], s["limit"]))


if __name__ == "__main__":
    unittest.main()
