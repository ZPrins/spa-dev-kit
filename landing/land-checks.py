#!/usr/bin/env python3
"""Two questions land.sh asks before it waits -- does this branch's migration take a slot already taken, and is
main's red CI run red only because the network failed? -- and the settings it reads.

    land-checks.py migrations --base REV --head REV [--queue DIR]
    land-checks.py ci-transient < failed-job-log
    land-checks.py config KEY
    land-checks.py --selftest

config: one landing setting from `.claude/dev-kit.json` at the top of the worktree, or its default:
`ci_workflow` (a path), `land_train_cap` (a number), `land_main_ci` (`on` or `off`), `main_branch` (a name),
`promotion_chain` (one branch per line), `promotion_gates` (`branch=gate` per line). A missing or unreadable
file is the defaults.

migrations: every migration file the branch ADDS (merge-base(base, head)..head) in any `Migrations` folder,
named `<14 digits>_<Name>.cs` (the Entity Framework Core and FluentMigrator convention), against
  - every migration on REV `base` (origin/main),
  - every other migration the branch adds,
  - every migration added by another LIVE queue entry in DIR (`*.entry`, no `.result` beside it, its landing
    still running: the lock on its `.alive` file is held): that branch will be on main by the time this one lands.
Two different migrations with one timestamp are a clash: they apply in an order nobody chose, and two queued
branches that both take one slot turn a whole train red. The same file twice is not: a branch already carried by another is the same migration.
Prints one line per clash, `CLASH\\t<timestamp>\\t<this branch's file>\\t<the other file>\\t<where>`; exits 1 on a
clash, 0 on none, 2 when it could not decide (a git call failed).

ci-transient: whether one failed GitHub job's `gh run view --job <id> --log-failed` is a network failure and
nothing else. Exit 0 and `transient: <signature>` only when a signature below is present AND no sign of a
failing test or check is; otherwise exit 1 and `not transient: <why>`. The list is explicit and small on
purpose: a red run land.sh mistakes for a transient one is re-run once, never landed on.
"""

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

MIGRATION = re.compile(r"^(?:.*/)?Migrations/(\d{14})_([A-Za-z0-9_]+?)(?:\.Designer)?\.cs$")

SETTINGS = {"ci_workflow": ".github/workflows/ci.yml", "land_train_cap": 6, "land_main_ci": True, "main_branch": "main",
            "promotion_chain": [], "promotion_gates": {}}

TRANSIENT = [
    ("IncompleteRead", re.compile(r"\bIncompleteRead\b")),
    ("connection reset", re.compile(r"[Cc]onnection reset(?: by peer)?|ECONNRESET")),
    ("HTTP 502/503/504", re.compile(
        r"(?:HTTP(?:/\d(?:\.\d)?)?|HTTP Error|status(?: code)?:?|returned error:?|error:?)\s*50[234]\b"
        r"|\b50[234] (?:Bad Gateway|Service Unavailable|Gateway Time-?out)", re.IGNORECASE)),
    ("could not resolve host", re.compile(r"Could not resolve host|Temporary failure in name resolution", re.IGNORECASE)),
    ("TLS handshake timeout", re.compile(r"TLS handshake timeout", re.IGNORECASE)),
]
# Any of these and the job failed for a reason of its own, whatever else its log says.
REAL_FAILURE = [
    ("an xUnit failure", re.compile(r"\[FAIL\]|^\s*Failed [A-Za-z_][\w.]*\.\w+", re.M)),
    ("a lane verdict", re.compile(r"RED \(unexpected\)")),
    ("a vitest failure", re.compile(r"^\s*(?:FAIL\s+\S+\.(?:test|spec)\.|×\s)", re.M)),
    ("an assertion", re.compile(r"Assert\.\w+\(\) Failure")),
    ("a compiler error", re.compile(r"error (?:CS|TS)\d{4}")),
]
GH_PREFIX = re.compile(r"^[^\t\n]*\t[^\t\n]*\t(?:﻿)?\d{4}-\d\d-\d\dT[\d:.]+Z ?", re.M)


def git(*args):
    p = subprocess.run(["git", *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def migrations_in(paths):
    out = {}
    for p in paths:
        m = MIGRATION.match(p)
        key = m and (m.group(1), m.group(2))
        # A migration's .Designer.cs shares its stem: one migration, named by its own file when there is one.
        if m and (key not in out or out[key].endswith(".Designer.cs")):
            out[key] = p
    return out  # (timestamp, name) -> path


def added(base, head):
    mb = git("merge-base", base, head).strip()
    return migrations_in(git("diff", "--name-only", "--diff-filter=A", "--no-renames", mb, head).splitlines())


def land_lock():
    """land-lock.py, beside this file: the lock that works the same on Linux and on Windows."""
    spec = importlib.util.spec_from_file_location("land_lock", os.path.join(os.path.dirname(os.path.abspath(__file__)), "land-lock.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def live_entries(queue):
    """(branch, sha) of every other live entry: nothing settled it, and its landing still runs. A running landing
    holds the lock on `<entry>.alive`, which cannot be mistaken for an unrelated process with the same number."""
    lock = land_lock()
    out = []
    if not queue or not os.path.isdir(queue):
        return out
    for name in sorted(os.listdir(queue)):
        if not name.endswith(".entry"):
            continue
        path = os.path.join(queue, name)
        if os.path.exists(path[: -len(".entry")] + ".result"):
            continue
        try:
            _pid, branch, sha, _alone, _worktree = open(path, encoding="utf-8").readline().rstrip("\n").split("\t")[:5]
            if not lock.is_held(path[: -len(".entry")] + ".alive"):
                continue
        except (OSError, ValueError):
            continue
        out.append((branch, sha))
    return out


def cmd_migrations(args):
    opts = {"--base": "origin/main", "--head": "HEAD", "--queue": ""}
    for i in range(0, len(args), 2):
        opts[args[i]] = args[i + 1]
    try:
        mine = added(opts["--base"], opts["--head"])
        if not mine:
            return 0
        on_main = migrations_in(git("ls-tree", "-r", "--name-only", opts["--base"]).splitlines())
        others = []
        for branch, sha in live_entries(opts["--queue"]):
            if subprocess.run(["git", "cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode != 0:
                continue
            others.append((f"queued branch {branch} ({sha[:8]})", added(opts["--base"], sha)))
    except RuntimeError as e:
        print(f"[land-checks] cannot decide: {e}", file=sys.stderr)
        return 2
    clashes = []
    for (ts, name), path in sorted(mine.items()):
        for (ts2, name2), path2 in sorted(on_main.items()):
            if ts2 == ts and name2 != name:
                clashes.append((ts, path, path2, opts["--base"] if opts["--base"].startswith("origin/") else "origin/main"))
        for (ts2, name2), path2 in sorted(mine.items()):
            if ts2 == ts and name2 > name:
                clashes.append((ts, path, path2, "this branch"))
        for where, theirs in others:
            for (ts2, name2), path2 in sorted(theirs.items()):
                if ts2 == ts and name2 != name and (ts2, name2) not in on_main:
                    clashes.append((ts, path, path2, where))
    for c in clashes:
        print("CLASH\t" + "\t".join(c))
    return 1 if clashes else 0


def cmd_config(args):
    if len(args) != 1 or args[0] not in SETTINGS:
        print(f"[land-checks] config takes one of: {', '.join(SETTINGS)}", file=sys.stderr)
        return 2
    key, value = args[0], SETTINGS[args[0]]
    try:
        top = git("rev-parse", "--show-toplevel").strip()
        data = json.load(open(os.path.join(top, ".claude", "dev-kit.json"), encoding="utf-8"))
        if isinstance(data, dict) and type(data.get(key)) is type(value):
            value = data[key]
    except (RuntimeError, OSError, ValueError):
        pass
    if isinstance(value, bool):
        print("on" if value else "off")
    elif isinstance(value, list):                 # one item per line
        print("\n".join(str(x) for x in value if isinstance(x, str) and x.strip()))
    elif isinstance(value, dict):                 # name=value per line
        print("\n".join(f"{k}={v}" for k, v in value.items() if isinstance(v, str)))
    else:
        print(value)
    return 0


def classify(text):
    text = GH_PREFIX.sub("", re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text))
    for why, rx in REAL_FAILURE:
        if rx.search(text):
            return False, why
    for sig, rx in TRANSIENT:
        if rx.search(text):
            return True, sig
    return False, "no network signature in the failed steps' log"


def cmd_ci_transient(_args):
    ok, why = classify(sys.stdin.read())
    print(("transient: " if ok else "not transient: ") + why)
    return 0 if ok else 1


def selftest():
    fails = 0

    def check(name, got, want):
        nonlocal fails
        print(("ok    " if got == want else "FAIL  ") + name + ("" if got == want else f": expected {want!r}, got {got!r}"))
        fails += got != want

    P = "Engineering contract references\tCheck labels\t2026-11-11T07:50:07.5506623Z "
    check("IncompleteRead in a gh failed-step log", classify(P + "http.client.IncompleteRead: IncompleteRead(4096 bytes read, 1200 more expected)\n"),
          (True, "IncompleteRead"))
    check("connection reset", classify(P + "ConnectionResetError: [Errno 104] Connection reset by peer"), (True, "connection reset"))
    check("api.github.com 502", classify(P + "urllib.error.HTTPError: HTTP Error 502: Bad Gateway"), (True, "HTTP 502/503/504"))
    check("a download host 503", classify(P + "curl: (22) The requested URL returned error: 503"), (True, "HTTP 502/503/504"))
    check("could not resolve host", classify(P + "fatal: unable to access 'https://github.com/x/': Could not resolve host: github.com"),
          (True, "could not resolve host"))
    check("TLS handshake timeout", classify(P + 'Get "https://registry-1.docker.io/v2/": net/http: TLS handshake timeout'),
          (True, "TLS handshake timeout"))
    check("a 500 is not one of them", classify(P + "HTTP Error 500: Internal Server Error")[0], False)
    check("a number 503 elsewhere is not a status", classify(P + "Passed: 503, Failed: 1")[0], False)
    check("a failing test beside a network line is real",
          classify(P + "Connection reset by peer\n" + P + "  Failed Backend.Tests.X.Y [3 ms]\n"), (False, "an xUnit failure"))
    check("an unlabelled contract rule is real", classify(P + "UNLABELLED: no label\n" + P + "Error: Process completed with exit code 1.")[0], False)
    check("a lane verdict is real", classify(P + "[lane-verdict]   RED (unexpected)  Backend.Tests.A.B\n" + P + "HTTP Error 504"),
          (False, "a lane verdict"))

    def entry(q, name, pid, branch, sha, wt):
        with open(os.path.join(q, name), "w") as f:
            f.write(f"{pid}\t{branch}\t{sha}\t0\t{wt}\n")

    with tempfile.TemporaryDirectory() as d:
        env_git = lambda *a: subprocess.run(["git", "-C", d, *a], check=True, capture_output=True, text=True).stdout.strip()
        env_git("init", "-q", "-b", "main")
        env_git("config", "user.email", "t@example.invalid")
        env_git("config", "user.name", "t")
        os.makedirs(f"{d}/Backend/Migrations")
        os.makedirs(f"{d}/Backend/Modules/Mod/Infrastructure/Migrations")

        def commit(paths, msg):
            for p in paths:
                open(os.path.join(d, p), "w").write(p)
            env_git("add", "-A")
            env_git("commit", "-q", "-m", msg)
            return env_git("rev-parse", "HEAD")

        base = commit(["Backend/Migrations/20260101000000_Base.cs", "Backend/Migrations/20260101000000_Base.Designer.cs"], "base")
        env_git("checkout", "-q", "-b", "a")
        a = commit(["Backend/Migrations/20260101000000_Other.cs"], "a")
        env_git("checkout", "-q", "-b", "b", base)
        b = commit(["Backend/Modules/Mod/Infrastructure/Migrations/20260202000000_B.cs",
                    "Backend/Modules/Mod/Infrastructure/Migrations/20260202000000_B.Designer.cs"], "b")
        env_git("checkout", "-q", "-b", "c", base)
        c = commit(["Backend/Migrations/20260202000000_C.cs"], "c")
        env_git("checkout", "-q", "-b", "two", base)
        two = commit(["Backend/Migrations/20260303000000_X.cs", "Backend/Migrations/20260303000000_Y.cs"], "two")
        cwd = os.getcwd()
        os.chdir(d)
        try:
            def run(head, queue=""):
                import contextlib
                import io
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cmd_migrations(["--base", base, "--head", head, "--queue", queue])
                return rc, [line.split("\t")[1:] for line in buf.getvalue().splitlines()]

            check("a clash with main names both files", run(a),
                  (1, [["20260101000000", "Backend/Migrations/20260101000000_Other.cs", "Backend/Migrations/20260101000000_Base.cs", "origin/main"]]))
            check("a migration and its own Designer file are one", run(b), (0, []))
            check("two in one branch clash", run(two)[1][0][3], "this branch")
            q = os.path.join(d, ".q")
            os.makedirs(q)
            entry(q, "1-1.entry", os.getpid(), "b", b, os.path.realpath(d))
            lock = land_lock()
            alive = lock.open_lock_file(os.path.join(q, "1-1.alive"))      # this process is the landing: it holds the lock
            check("the stand-in landing holds its lock", lock.try_lock(alive), True)
            check("a clash with a live queued branch names it", run(c, q),
                  (1, [["20260202000000", "Backend/Migrations/20260202000000_C.cs",
                        "Backend/Modules/Mod/Infrastructure/Migrations/20260202000000_B.cs", f"queued branch b ({b[:8]})"]]))
            open(os.path.join(q, "1-1.result"), "w").write("red x\n")
            check("a settled entry is not waiting", run(c, q), (0, []))
            os.unlink(os.path.join(q, "1-1.result"))
            lock.unlock(alive)
            os.close(alive)
            check("a dead session's entry is not waiting, though its process number is in use", run(c, q), (0, []))
            check("the same migration twice is not a clash", run(b, "")[0], 0)
        finally:
            os.chdir(cwd)
    print("[land-checks] all passed" if not fails else f"[land-checks] {fails} failed")
    return 1 if fails else 0


def main(argv):
    if argv[1:] == ["--selftest"]:
        return selftest()
    commands = {"migrations": cmd_migrations, "ci-transient": cmd_ci_transient, "config": cmd_config}
    if len(argv) < 2 or argv[1] not in commands:
        print(__doc__, file=sys.stderr)
        return 2
    return commands[argv[1]](argv[2:])


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):      # LF on every platform: bash reads this output
        _stream.reconfigure(newline="\n")
    sys.exit(main(sys.argv))
