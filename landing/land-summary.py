#!/usr/bin/env python3
"""The refusal summary land.sh prints as its last lines, for the session that owns the refused branch.

A refused land.sh used to end on one REFUSED line and, for a red train, the last 40 lines of a log of thousands:
the agent that owned the branch had to find the failing test itself, and often read a neighbour's failure or a
flake as its own. This reads the log and says, in a fixed block, what
failed, whether this branch is known to be the cause, and what to do next.

    land-summary.py parse LOG                    the failed gates, failing tests and flakes of a log, as JSON
    land-summary.py render --reason CODE --branch B --sha SHA [--lead L --attempt N | --where TEXT]
                           [--culprit TEXT] [--log PATH] [--flakes FILE] [--gate G]... [--detail TEXT]...
                           [--next TEXT] [--json-out PATH]
    land-summary.py --selftest

render prints the block below and, with --json-out, writes the same facts as one JSON object (land-record.py
puts it into the branch's history.jsonl line as "summary"):

    [land] REFUSED <reason>: <branch> <short sha> (attempt N of lead L)
    [land]   culprit: yes (red alone) | no (rode with: <branches>) | n/a
    [land]   failed gates: backend, db
    [land]   failing tests (first error line each):
    [land]     Backend.Tests.X.Y — Assert.Contains() Failure: ...
    [land]     +N more
    [land]   known flaky (seen in <flakes.jsonl>): Backend.Tests.Z
    [land]   <detail>
    [land]   log: <path>
    [land]   next: <the next step for this reason>

What it reads from a log (ANSI colour and `[shard N] ` prefixes dropped). A gate is a name gates.conf, beside
this file, declares; with no gates.conf, any name is:
  gates   `[gates] HH:MM:SS finished <job>: FAIL`, the summary's `  <job>  FAIL (Ns)`, `[gates] contracts
          FAILED`, and the landing-reverts refusal (`the stack undoes work`, `[landing-reverts] REFUSED`);
  tests   xUnit `Failed <name> [time]` with the first line after its `Error Message:`; `<name> [FAIL]` and the
          lane verdict's `RED (unexpected)  <name>` when no `Failed` line named it; vitest ` FAIL  <file> > <test>`
          with the line after it, or its `×` lines when there is no FAIL block; `Test host process crashed`;
  flakes  `[gates] flake: <gate> <fully.qualified.TestName>` (a test that failed, then passed on one rerun);
  undone  the landing-reverts refusal's paths and the commits each undoes.
"""

import json
import os
import re
import sys
import tempfile

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SHARD = re.compile(r"^\[shard (\d+)\] ")


def conf_gates():
    """The gate names gates.conf declares (`name | when | paths | command`), in its order."""
    names = []
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "gates.conf"), encoding="utf-8") as f:
            for line in f:
                parts = [x.strip() for x in line.split("|", 3)]
                if len(parts) == 4 and parts[0] and not parts[0].startswith("#") and parts[0] not in names:
                    names.append(parts[0])
    except OSError:
        pass
    return tuple(names)


GATES = conf_gates()
FINISHED = re.compile(r"^\[gates\] \d\d:\d\d:\d\d finished (\w+): FAIL")
SUMMARY = re.compile(r"^  (\w+) +FAIL \(")
CONTRACTS_FAILED = re.compile(r"^\[gates\] (\w+) FAILED")
XUNIT_FAILED = re.compile(r"^\s*Failed ([A-Za-z_]\w*\.[^\[]*?)\s+\[[^\]]*\]\s*$")
XUNIT_FAIL_TAG = re.compile(r"^\[xUnit\.net [\d:.]+\]\s+(\S.*?)\s+\[FAIL\]\s*$")
LANE_RED = re.compile(r"RED \(unexpected\)\s+(\S+)")
VITEST_FAIL = re.compile(r"^\s*FAIL\s+(\S+\.(?:test|spec)\.[cm]?[jt]sx?)\s+>\s+(.*\S)\s*$")
VITEST_CROSS = re.compile(r"^\s*×\s+(.*?)(?:\s+\d+ms)?\s*$")
CRASH = "Test host process crashed"
FLAKE = re.compile(r"^\[gates\] flake: (\S+) (\S.*?)\s*$")
REVERTS = ("the stack undoes work", "[landing-reverts] REFUSED")
MAX_TESTS = 10


def clean_lines(text):
    out = []
    for raw in text.splitlines():
        line = ANSI.sub("", raw)
        m = SHARD.match(line)
        out.append((line[m.end():] if m else line, m.group(1) if m else None))
    return out


def first_error(lines, i, shard):
    """The first line of the message after line i: xUnit's `Error Message:` block, else the next non-empty line."""
    for j in range(i + 1, min(i + 6, len(lines))):
        text, s = lines[j]
        if s != shard and shard is not None:
            continue
        if text.strip() == "Error Message:":
            for k in range(j + 1, min(j + 6, len(lines))):
                t, s2 = lines[k]
                if (shard is None or s2 == shard) and t.strip():
                    return t.strip()
            return ""
    return ""


def base_name(name):
    return name.split("(", 1)[0].strip()


def parse(text):
    lines = clean_lines(text)
    gates, tests, crosses, flakes, undone = [], [], [], [], []
    seen = set()

    def add_gate(g):
        if g not in gates:
            gates.append(g)

    def add_test(name, error):
        if name in seen:
            return
        seen.add(name)
        tests.append({"name": name, "error": error[:200]})

    in_reverts = False
    for i, (line, shard) in enumerate(lines):
        m = FINISHED.match(line) or SUMMARY.match(line) or CONTRACTS_FAILED.match(line)
        if m and (not GATES or m.group(1) in GATES):
            add_gate(m.group(1))
            continue
        if any(r in line for r in REVERTS):
            add_gate("landing-reverts")
            in_reverts = "[landing-reverts] REFUSED" in line
            continue
        if in_reverts:
            if line.startswith("  ") and not line.startswith("   ") and line.strip():
                undone.append({"path": line.strip(), "commits": []})
            elif undone and re.match(r"^ {8}([0-9a-f]{7,40}) ", line):
                undone[-1]["commits"].append(line.split()[0])
            elif line.startswith("The usual cause"):
                in_reverts = False
            continue
        m = FLAKE.match(line)
        if m:
            f = {"gate": m.group(1), "test": m.group(2)}
            if f not in flakes:
                flakes.append(f)
            continue
        m = XUNIT_FAILED.match(line)
        if m:
            add_test(m.group(1).strip(), first_error(lines, i, shard))
            continue
        m = XUNIT_FAIL_TAG.match(line)
        if m:
            # The `Failed` line follows; when the run died before it, this is all there is.
            nxt = [t for t, _ in lines[i + 1:i + 3]]
            if not any(XUNIT_FAILED.match(t) for t in nxt):
                add_test(m.group(1).strip(), "")
            continue
        m = LANE_RED.search(line)
        if m:
            if not any(base_name(t["name"]) == m.group(1) for t in tests):
                add_test(m.group(1), "red in the lane verdict (its own failure is above it in the log)")
            continue
        m = VITEST_FAIL.match(line)
        if m:
            nxt = next((t.strip() for t, _ in lines[i + 1:i + 4] if t.strip()), "")
            add_test(f"{m.group(1)} > {m.group(2)}", nxt)
            continue
        m = VITEST_CROSS.match(line)
        if m and m.group(1):
            crosses.append(m.group(1))
            continue
        if CRASH in line:
            where = f"db shard {shard}" if shard else ""
            for t, _ in lines[i + 1:i + 3]:
                r = re.search(r"Results File: \S*/(db/shard-\d+|ch|backend)/", t)
                if r:
                    where = r.group(1).replace("/shard-", " shard ")
            add_test(f"(test host process crashed{' in ' + where if where else ''})",
                     "the test host died; the tests it had not reported are not known")
    if crosses and not any(" > " in t["name"] for t in tests):
        for c in crosses:
            add_test(c, "vitest ×")
    return {"gates": gates, "tests": tests, "flakes": flakes, "undone": undone}


def known_flaky(tests, flakes_file):
    names = set()
    try:
        with open(flakes_file, encoding="utf-8") as f:
            for line in f:
                try:
                    names.add(base_name(json.loads(line)["test"]))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        return []
    return [t["name"] for t in tests if base_name(t["name"]) in names]


def opts_of(args):
    single = {"reason", "branch", "sha", "lead", "attempt", "where", "culprit", "log", "flakes", "next", "json-out"}
    multi = {"gate", "detail"}
    o = {m: [] for m in multi}
    i = 0
    while i < len(args):
        k = args[i][2:]
        if k in single:
            o[k] = args[i + 1]
        elif k in multi:
            o[k].append(args[i + 1])
        else:
            raise SystemExit(f"land-summary.py: unknown argument {args[i]}")
        i += 2
    return o


def summarise(o):
    log = o.get("log") or None
    parsed = {"gates": [], "tests": [], "flakes": [], "undone": []}
    if log and os.path.isfile(log):
        with open(log, encoding="utf-8", errors="replace") as f:
            parsed = parse(f.read())
    gates = list(o["gate"])
    order = ("landing-reverts",) + GATES
    for g in sorted(parsed["gates"], key=lambda g: order.index(g) if g in order else len(order)):
        if g not in gates:
            gates.append(g)
    details = [f"undoes: {u['path']} ({', '.join(c[:9] for c in u['commits']) or 'see the log'})" for u in parsed["undone"]]
    details += o["detail"]
    lead, attempt = o.get("lead"), o.get("attempt")
    where = o.get("where") or (f"attempt {attempt} of lead {lead}" if lead and attempt else "")
    culprit = o.get("culprit") or "n/a"
    return {
        "v": 1, "reason": o.get("reason") or "error", "branch": o.get("branch") or "", "sha": o.get("sha") or "",
        "lead": int(lead) if lead and lead.isdigit() else None,
        "attempt": int(attempt) if attempt and attempt.isdigit() else None,
        "where": where, "culprit": culprit,
        "rodeWith": culprit[len("no (rode with: "):-1].split(", ") if culprit.startswith("no (rode with: ") else [],
        "gates": gates, "tests": parsed["tests"][:MAX_TESTS], "moreTests": max(0, len(parsed["tests"]) - MAX_TESTS),
        "knownFlaky": known_flaky(parsed["tests"], o["flakes"]) if o.get("flakes") else [],
        "details": details, "log": log, "next": o.get("next") or "",
    }


def render(s):
    out = [f"[land] REFUSED {s['reason']}: {s['branch']} {s['sha'][:8]}" + (f" ({s['where']})" if s["where"] else "")]
    out.append(f"[land]   culprit: {s['culprit']}")
    out.append(f"[land]   failed gates: {', '.join(s['gates']) if s['gates'] else 'none named'}")
    if s["tests"]:
        out.append("[land]   failing tests (first error line each):")
        for t in s["tests"]:
            out.append(f"[land]     {t['name']}" + (f" — {t['error']}" if t["error"] else ""))
        if s["moreTests"]:
            out.append(f"[land]     +{s['moreTests']} more")
    if s["knownFlaky"]:
        out.append(f"[land]   known flaky (seen in flakes.jsonl): {', '.join(s['knownFlaky'])}")
    for d in s["details"]:
        out.append(f"[land]   {d}")
    if s["log"]:
        out.append(f"[land]   log: {s['log']}")
    if s["next"]:
        out.append(f"[land]   next: {s['next']}")
    return "\n".join(out)


def cmd_render(args):
    o = opts_of(args)
    s = summarise(o)
    print(render(s))
    if o.get("json-out"):
        with open(o["json-out"], "w", encoding="utf-8") as f:
            json.dump(s, f, separators=(",", ":"))
    return 0


SAMPLE = """\x1b[1m[gates] 18:21:03 finished backend: FAIL (746s)\x1b[0m
[xUnit.net 00:00:14.01]     Backend.Tests.TenantGuardTests.CountMatches [FAIL]
  Failed Backend.Tests.TenantGuardTests.CountMatches [666 ms]
  Error Message:
   Assert.Equal() Failure: Values differ
Expected: 125
[shard 2] [xUnit.net 00:11:57.75]     Backend.Tests.ProbeTests.Scoped(key: "A.B") [FAIL]
[shard 3]   Failed Backend.Tests.OtherShard.Unrelated [1 s]
[shard 2]   Failed Backend.Tests.ProbeTests.Scoped(key: "A.B") [2 s]
[shard 3]   Error Message:
[shard 2]   Error Message:
[shard 3]    shard three's message
[shard 2]    A.B: the probe cannot see this endpoint
[shard 3] The active test run was aborted. Reason: Test host process crashed
[shard 3] Results File: /tmp/gates.x/db/shard-3/lane.trx
[lane-verdict]   RED (unexpected)  Backend.Tests.ProbeTests.Scoped   [1 failed of 229 case(s)]
[lane-verdict]   RED (unexpected)  Backend.Tests.OnlyInVerdict.It
   × previews the plan 7375ms
 FAIL  tests-unit/planning.test.tsx > Apply > previews the plan
TestingLibraryElementError: Unable to find an element
[gates] flake: backend Backend.Tests.Flaky.Once
[gates] summary
  contracts  pass (105s)
  backend    FAIL (746s)
  db         FAIL (673s)
"""


def selftest():
    global GATES
    GATES = ("contracts", "backend", "frontend", "api", "deploy", "db")
    fails = 0

    def check(name, got, want):
        nonlocal fails
        print(("ok    " if got == want else "FAIL  ") + name + ("" if got == want else f": expected {want!r}, got {got!r}"))
        fails += got != want

    p = parse(SAMPLE)
    check("gates from finished + summary", p["gates"], ["backend", "db"])

    names = [t["name"] for t in p["tests"]]
    check("tests, each once, in order", names, [
        "Backend.Tests.TenantGuardTests.CountMatches", "Backend.Tests.OtherShard.Unrelated",
        'Backend.Tests.ProbeTests.Scoped(key: "A.B")', "(test host process crashed in db shard 3)",
        "Backend.Tests.OnlyInVerdict.It", "tests-unit/planning.test.tsx > Apply > previews the plan"])
    errs = {t["name"]: t["error"] for t in p["tests"]}
    check("xUnit: the first line of the error message", errs["Backend.Tests.TenantGuardTests.CountMatches"],
          "Assert.Equal() Failure: Values differ")
    check("interleaved shards: each test keeps its own shard's message", errs['Backend.Tests.ProbeTests.Scoped(key: "A.B")'],
          "A.B: the probe cannot see this endpoint")
    check("vitest: the line after FAIL", errs["tests-unit/planning.test.tsx > Apply > previews the plan"],
          "TestingLibraryElementError: Unable to find an element")
    check("flake lines", p["flakes"], [{"gate": "backend", "test": "Backend.Tests.Flaky.Once"}])
    p2 = parse(" ×  a cross only 12ms\n\x1b[1m[gates] 01:02:03 finished frontend: FAIL (9s)\x1b[0m\n")
    check("vitest × lines when there is no FAIL block", [t["name"] for t in p2["tests"]], ["a cross only"])
    rv = parse("[landing-reverts] REFUSED: this landing undoes changes that are already on main.\n\n"
               "  Docs/bench.md\n      modified back to before:\n        abc1234def (2026-11-11 10:00) bench\n\n"
               "The usual cause is a stale tree\n")
    check("reverts: the gate and the undone path", (rv["gates"], rv["undone"]),
          (["landing-reverts"], [{"path": "Docs/bench.md", "commits": ["abc1234def"]}]))
    check("contracts FAILED line", parse("[gates] contracts FAILED (output above) -- x\n")["gates"], ["contracts"])

    with tempfile.TemporaryDirectory() as d:
        log = os.path.join(d, "train-7-3.log")
        open(log, "w").write(SAMPLE + "".join(f"  Failed Backend.Tests.Many.T{i} [1 ms]\n" for i in range(12)))
        flakes = os.path.join(d, "flakes.jsonl")
        open(flakes, "w").write(json.dumps({"v": 1, "test": "Backend.Tests.OtherShard.Unrelated"}) + "\nnot json\n")
        s = summarise(opts_of(["--reason", "red", "--branch", "br", "--sha", "0123456789abcdef", "--lead", "7",
                               "--attempt", "3", "--culprit", "yes (red alone)", "--log", log, "--flakes", flakes,
                               "--next", "fix it"]))
        text = render(s).splitlines()
        check("render: the head line", text[0], "[land] REFUSED red: br 01234567 (attempt 3 of lead 7)")
        check("render: at most ten tests, then +N more", (len(s["tests"]), s["moreTests"], "[land]     +8 more" in text), (10, 8, True))
        check("render: known flaky", s["knownFlaky"], ["Backend.Tests.OtherShard.Unrelated"])
        check("render: log and next are the last lines", text[-2:], [f"[land]   log: {log}", "[land]   next: fix it"])
        open(log, "w").write("[gates] 01:00:00 finished db: FAIL (1s)\n[gates] 01:00:01 finished backend: FAIL (2s)\n")
        check("gates in gates.conf order, not the order they finished",
              summarise(opts_of(["--log", log, "--gate", "landing-reverts"]))["gates"], ["landing-reverts", "backend", "db"])
        r = summarise(opts_of(["--reason", "gave-up", "--branch", "b", "--sha", "f" * 40, "--culprit", "no (rode with: x, y)"]))
        check("rodeWith from the culprit line", (r["rodeWith"], r["log"], r["where"]), (["x", "y"], None, ""))
        check("no log: no failing-tests line", any("failing tests" in x for x in render(r).splitlines()), False)
    print("[land-summary] all passed" if not fails else f"[land-summary] {fails} failed")
    return 1 if fails else 0


def main(argv):
    if argv[1:] == ["--selftest"]:
        return selftest()
    if len(argv) >= 3 and argv[1] == "parse":
        with open(argv[2], encoding="utf-8", errors="replace") as f:
            print(json.dumps(parse(f.read()), indent=1))
        return 0
    if len(argv) >= 2 and argv[1] == "render":
        return cmd_render(argv[2:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):      # LF on every platform: bash reads this output
        _stream.reconfigure(newline="\n")
    sys.exit(main(sys.argv))
