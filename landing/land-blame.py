#!/usr/bin/env python3
"""Which branch of a red landing train to run alone first: blame by the files each branch touches.

land.sh calls this when a train of several branches is red. Halving finds the red branch in about
log2(N) more full gate runs; when the failure points at one branch, running that branch alone first finds
it in one. This only ORDERS the search. It never refuses anything: land.sh refuses a branch only when it is
red alone, and lands one only when the gates were green with it included, whatever this says. A wrong
guess costs one run, which lands the branch it guessed (green alone is green).

    python3 land-blame.py --log <train log> --tree <the train's worktree> [--conf gates.conf] < riders.tsv

riders.tsv, oldest rider first, one line per file a rider's commits change:
    <queue entry>\t<branch>\t<path>

Prints one line:
    BLAME\t<queue entry>\t<branch>\t<why>     run this rider alone first
    NONE\t<why>                              no rider stands out: halve, as before

What it reads from the log (ANSI colour stripped, `[shard N] ` prefixes dropped):
  - the failed gates: `[gates] HH:MM:SS finished <job>: FAIL` and the summary's `  <job>  FAIL (Ns)`;
  - failing .NET tests: `Failed <Namespace>.<Class>.<Method>`, as `dotnet test` prints them;
  - failing vitest files: ` FAIL  src/<...>.test.tsx > ...` and `❯ src/<...>.test.tsx (N tests | M failed)`.

How a rider scores (deterministic; the same log and the same riders give the same answer):
  100  it changes the file of a failing test;
   10  it changes a source file whose name the failing test's file uses as a word (the type under test),
       or its migration touches a table the failing test's file names;
  1-3  per failed gate, it touches that gate's area: the path prefixes gates.conf gives the gate (a
       migration there scores 3).
A rider is blamed when it alone has the top score, or, when several share a top score of at least 10 (each
has evidence tying it to a failing test) and not every rider does, the oldest of them.
"""

import argparse
import os
import re
import subprocess
import sys

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SHARD = re.compile(r"^\[shard \d+\] ")
FINISHED = re.compile(r"^\[gates\] \d\d:\d\d:\d\d finished (\w+): FAIL")
SUMMARY = re.compile(r"^  (\w+) +FAIL \(")
BACKEND_TEST = re.compile(r"^\s*Failed ([A-Za-z_]\w*(?:\.[A-Za-z_][\w+`]*)+)(?=[\s(\[])")
VITEST_FAIL = re.compile(r"^\s*FAIL\s+(\S+\.(?:test|spec)\.[cm]?[jt]sx?)(?:\s|$)")
VITEST_FILE = re.compile(r"^\s*❯\s+(\S+\.(?:test|spec)\.[cm]?[jt]sx?)\s+\(\d+ tests? \| \d+ failed\)")
SOURCE_EXT = (".cs", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".py", ".sh", ".sql")
GENERIC_STEMS = {"README", "SKILL", "CLAUDE", "package", "Program", "Startup", "appsettings", "Dockerfile",
                 "constants", "helpers", "gates", "land", "index"}
SQL_TABLE = re.compile(
    r"\b(?:ON|TABLE|INTO|FROM|JOIN|UPDATE)\s+(?:ONLY\s+)?(?:IF\s+(?:NOT\s+)?EXISTS\s+)?"
    r"(?:\"?[A-Za-z_][A-Za-z0-9_]*\"?\.)?\"?([a-z][a-z0-9]*_[a-z0-9_]+)\"?", re.IGNORECASE)
SYSTEM_TABLES = re.compile(r"^(pg_|information_schema|system$|public$)")


def read_log(path):
    gates, tests, vitest = [], [], []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return gates, tests, vitest
    for raw in lines:
        line = SHARD.sub("", ANSI.sub("", raw))
        m = FINISHED.match(line) or SUMMARY.match(line)
        if m:
            if m.group(1) not in gates:
                gates.append(m.group(1))
            continue
        m = BACKEND_TEST.match(line)
        if m and m.group(1) not in tests:
            tests.append(m.group(1))
            continue
        m = VITEST_FAIL.match(line) or VITEST_FILE.match(line)
        if m:
            p = m.group(1).lstrip("./")
            if p not in vitest:
                vitest.append(p)
    return gates, tests, vitest


def test_class(name):
    parts = name.split(".")
    return parts[-2].split("+")[0] if len(parts) >= 2 else None


def class_files(tree, cls):
    try:
        out = subprocess.run(
            ["git", "-C", tree, "grep", "-l", "-E", rf"\b(class|record|struct)\s+{re.escape(cls)}\b", "--", "*.cs"],
            capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [p for p in out.splitlines() if p]


def read_text(tree, path):
    try:
        with open(os.path.join(tree, path), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


TEST_PATH = re.compile(r"(?:^|/)(?:tests?|testing|__tests__)/|\.tests?/|tests?\.cs$|\.(?:test|spec)\.[cm]?[jt]sx?$", re.IGNORECASE)


def is_test_path(p):
    return TEST_PATH.search(p) is not None


def tracked_path(tree, p):
    """A vitest path is relative to the frontend's own folder: the tracked file it names, or `p` unchanged."""
    if os.path.exists(os.path.join(tree, p)):
        return p
    try:
        out = subprocess.run(["git", "-C", tree, "ls-files", "--", f"*/{p}"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return p
    hits = [x for x in out.splitlines() if x]
    return hits[0] if len(hits) == 1 else p


def gate_areas(conf):
    """gate -> the path prefixes gates.conf gives it (`name | when | paths | command`)."""
    areas = {}
    try:
        with open(conf, encoding="utf-8") as f:
            for line in f:
                parts = [x.strip() for x in line.split("|", 3)]
                if len(parts) == 4 and parts[0] and not parts[0].startswith("#"):
                    areas[parts[0]] = tuple(x.strip() for x in parts[2].split(",") if x.strip())
    except OSError:
        pass
    return areas


def is_migration(p):
    return "/Migrations/" in "/" + p and not p.endswith("ModelSnapshot.cs")


def area_weight(prefixes, path):
    if not prefixes or not path.startswith(prefixes):
        return 0
    return 3 if is_migration(path) else 1


def word_in(word, text):
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text) is not None


def blame(log, tree, riders, areas=None):
    """riders: list of (entry, branch, [paths]), oldest first. Returns (entry, branch, why) or (None, None, why)."""
    areas = areas or {}
    gates, tests, vitest = read_log(log)
    vitest = [tracked_path(tree, p) for p in vitest]
    if not gates and not tests and not vitest:
        return None, None, "the log names no failed gate and no failing test"

    # failing test file -> the test (or vitest file) it stands for
    failing = {}
    for t in tests:
        cls = test_class(t)
        for p in class_files(tree, cls) if cls else []:
            failing.setdefault(p, t.rsplit(".", 1)[0])
    for p in vitest:
        failing.setdefault(p, p)
    contents = {p: read_text(tree, p) for p in failing}

    scored = []
    for order, (entry, branch, paths) in enumerate(riders):
        score, why = 0, []
        for f, test in failing.items():
            if f in paths:
                score += 100
                why.append(f"touches {f}, the file of the failing {test}")
                continue
            text = contents[f]
            hit = None
            for p in paths:
                if is_test_path(p) or not p.endswith(SOURCE_EXT):
                    continue
                stem = os.path.basename(p).split(".")[0]
                if len(stem) >= 6 and stem not in GENERIC_STEMS and word_in(stem, text):
                    hit = f"changes {p}, and the failing {test} ({f}) names {stem}"
                    break
                if is_migration(p):
                    for table in sorted(set(t.lower() for t in SQL_TABLE.findall(read_text(tree, p)))):
                        if not SYSTEM_TABLES.match(table) and word_in(table, text):
                            hit = f"its migration {p} touches table {table}, which the failing {test} ({f}) reads"
                            break
                    if hit:
                        break
            if hit:
                score += 10
                why.append(hit)
        for g in gates:
            w, wp = 0, None
            for p in paths:
                pw = area_weight(areas.get(g), p)
                if pw > w:
                    w, wp = pw, p
            if w:
                score += w
                why.append(f"the {g} gate failed and it changes {wp}")
        scored.append((score, order, entry, branch, why))

    summary = ", ".join(f"{b}={s}" for s, _, _, b, _ in scored)
    top = max(s for s, *_ in scored) if scored else 0
    tops = [r for r in scored if r[0] == top]
    if top == 0:
        return None, None, f"no branch touches what failed ({summary})"
    if len(tops) > 1 and (top < 10 or len(tops) == len(scored)):
        return None, None, f"no branch stands out ({summary})"
    s, _, entry, branch, why = tops[0]
    tie = f"; {len(tops)} tie, the oldest goes first" if len(tops) > 1 else ""
    return entry, branch, f"{branch} {why[0]} (scores: {summary}{tie})"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", required=True)
    ap.add_argument("--tree", required=True)
    ap.add_argument("--conf", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "gates.conf"))
    a = ap.parse_args()
    riders, index = [], {}
    for line in sys.stdin.read().splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        entry, branch = parts[0], parts[1]
        if entry not in index:
            index[entry] = len(riders)
            riders.append((entry, branch, []))
        if len(parts) > 2 and parts[2]:
            riders[index[entry]][2].append(parts[2])
    if len(riders) < 2:
        print("NONE\tfewer than two riders")
        return 0
    entry, branch, why = blame(a.log, a.tree, riders, gate_areas(a.conf))
    print(f"BLAME\t{entry}\t{branch}\t{why}" if entry else f"NONE\t{why}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):      # LF on every platform: bash reads this output
        _stream.reconfigure(newline="\n")
    sys.exit(main())
