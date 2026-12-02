#!/usr/bin/env python3
"""What land.sh did, written down: one record per train attempt, and one history line per settled entry.

land.sh decides who rides a train, who is suspected, who is blamed, who landed and who was refused, and until
this kept those facts in its terminal and in its variables. A status panel reads them from here, so
it shows what land.sh did, never what a reader infers from logs. land.sh calls this; nothing here decides
anything, and land.sh treats every failure here as a warning, never as a reason to change a landing.

    land-record.py start   QUEUE LEAD ATTEMPT LOG KIND LIMIT SUSPECTS_BEFORE [--blame BRANCH WHY]
                           [--rider ENTRY]... [--suspect ENTRY]... [--skip REASON=ENTRY]...
    land-record.py end     QUEUE LEAD ATTEMPT OUTCOME [--reason R] [--main-sha SHA] [--log PATH]
                           [--landed ENTRY]... [--refused REASON=ENTRY]... [--suspect-after ENTRY]...
    land-record.py abort-open QUEUE LEAD      every open record of another lead: that lead died under the lock
    land-record.py history QUEUE ENTRY OUTCOME [--lead L] [--attempt N] [--log PATH] [--main-sha SHA]
                           [--summary-file PATH]
    land-record.py flakes  QUEUE LOG LEAD ATTEMPT   one flakes.jsonl line per `[gates] flake:` line in LOG

QUEUE/attempts/<lead>-<attempt>.json, written whole each time (a temporary file renamed over it):
    {"v":1,"lead","attempt","log","startedAt","kind","limit","suspectsBefore","riders","suspects","blame",
     "skipped","endedAt","outcome","reason","landed","refused","suspectsAfter","mainSha"}
    an entry is {"pid","branch","sha","entry"}; a skipped one adds "reason"; a landed one "mainSha"; a
    refused one "reason" and "log".
QUEUE/history.jsonl, one line appended per settled entry, one writer at a time (land-lock.py, on `history.jsonl.lock`):
    {"v":1,"at","pid","branch","sha","outcome","lead","attempt","log","mainSha","queuedAt"[,"summary"]}
    "summary" (optional, a refusal only) is the object scripts/landing/land-summary.py wrote with --json-out: the same
    facts land.sh printed to the refused session (reason, culprit, failed gates, failing tests, next step).
QUEUE/flakes.jsonl, one line per test gates reported as a flake (failed, then passed on one rerun), appended
under the same lock: {"v":1,"at","gate","test","lead","attempt","log"}

An ENTRY is a queue entry file: `<pid>\\t<branch>\\t<head sha>\\t<alone>\\t<worktree>`, named
`<queued at, ns since the epoch>-<pid>.entry`.

    python3 scripts/landing/land-record.py --selftest
"""

import importlib.util
import json
import os
import re
import sys
import tempfile
import time


def read_entry(path):
    """The entry as land.sh wrote it, or what its name alone says when the file is already gone."""
    base = os.path.basename(path)
    pid = branch = sha = None
    try:
        with open(path, encoding="utf-8") as f:
            parts = f.readline().rstrip("\n").split("\t")
        pid = int(parts[0]) if parts and parts[0].isdigit() else None
        branch = parts[1] if len(parts) > 1 else None
        sha = parts[2] if len(parts) > 2 else None
    except OSError:
        tail = base[: -len(".entry")] if base.endswith(".entry") else base
        if "-" in tail and tail.rsplit("-", 1)[1].isdigit():
            pid = int(tail.rsplit("-", 1)[1])
    return {"pid": pid, "branch": branch, "sha": sha, "entry": base}


def queued_at(path):
    stem = os.path.basename(path).split("-", 1)[0]
    return int(stem) / 1e9 if stem.isdigit() else None


def attempt_path(queue, lead, attempt):
    return os.path.join(queue, "attempts", f"{lead}-{attempt}.json")


def write_json(path, record):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, separators=(",", ":"))
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def split_pairs(values):
    out = []
    for v in values:
        reason, _, entry = v.partition("=")
        out.append((reason, entry))
    return out


def parse(args, flags, multi):
    """flags: names taking one value; multi: names that repeat. --blame takes two."""
    positional, opts = [], {m: [] for m in multi}
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--blame":
            opts["blame"] = (args[i + 1], args[i + 2])
            i += 3
        elif a.startswith("--") and a[2:] in multi:
            opts[a[2:]].append(args[i + 1])
            i += 2
        elif a.startswith("--") and a[2:] in flags:
            opts[a[2:]] = args[i + 1]
            i += 2
        else:
            positional.append(a)
            i += 1
    return positional, opts


def cmd_start(args):
    (queue, lead, attempt, log, kind, limit, before), o = parse(args, (), ("rider", "suspect", "skip"))
    record = {
        "v": 1, "lead": int(lead), "attempt": int(attempt), "log": log, "startedAt": time.time(),
        "kind": kind, "limit": int(limit), "suspectsBefore": int(before),
        "riders": [read_entry(e) for e in o["rider"]],
        "suspects": [read_entry(e) for e in o["suspect"]],
        "blame": {"branch": o["blame"][0], "why": o["blame"][1]} if "blame" in o else None,
        "skipped": [dict(read_entry(e), reason=r) for r, e in split_pairs(o["skip"])],
        "endedAt": None, "outcome": None, "reason": None, "landed": [], "refused": [],
        "suspectsAfter": None, "mainSha": None,
    }
    write_json(attempt_path(queue, lead, attempt), record)


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def cmd_end(args):
    (queue, lead, attempt, outcome), o = parse(
        args, ("reason", "main-sha", "log"), ("landed", "refused", "suspect-after"))
    path = attempt_path(queue, lead, attempt)
    record = load(path)
    riders = {r["entry"]: r for r in record["riders"]}

    def rider(entry):  # as it was when the train was fixed: the entry file may be gone by now
        return dict(riders.get(os.path.basename(entry)) or read_entry(entry))

    main_sha = o.get("main-sha") or None
    record.update({
        "endedAt": time.time(), "outcome": outcome, "reason": o.get("reason") or None,
        "landed": [dict(rider(e), mainSha=main_sha) for e in o["landed"]],
        "refused": [dict(rider(e), reason=r, log=o.get("log") or record["log"])
                    for r, e in split_pairs(o["refused"])],
        "suspectsAfter": [read_entry(e) for e in o["suspect-after"]],
        "mainSha": main_sha,
    })
    write_json(path, record)


def cmd_abort_open(args):
    queue, lead = args
    directory = os.path.join(queue, "attempts")
    if not os.path.isdir(directory):
        return
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json") or name.startswith("."):
            continue
        path = os.path.join(directory, name)
        try:
            record = load(path)
        except (OSError, ValueError):
            continue
        if record.get("outcome") is None and str(record.get("lead")) != str(lead):
            # Under the landing lock nobody else runs a train: this one's lead exited without closing it.
            # What it settled after this is not known, so suspectsAfter stays null.
            record.update({"endedAt": time.time(), "outcome": "aborted", "reason": "lead-gone"})
            write_json(path, record)


def land_lock():
    """land-lock.py, beside this file: the lock that works the same on Linux and on Windows."""
    spec = importlib.util.spec_from_file_location("land_lock", os.path.join(os.path.dirname(os.path.abspath(__file__)), "land-lock.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def append_line(queue, name, line):
    data = (json.dumps(line, separators=(",", ":")) + "\n").encode("utf-8")
    os.makedirs(queue, exist_ok=True)
    path = os.path.join(queue, name)
    with land_lock().locked(path + ".lock"):     # one writer at a time, on a lock file of its own
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, data)  # one write of one line: a reader never sees half of it
            os.fsync(fd)
        finally:
            os.close(fd)


FLAKE = re.compile(r"^(?:\[shard \d+\] )?\[gates\] flake: (\S+) (\S.*?)\s*$")


def cmd_flakes(args):
    queue, log, lead, attempt = args
    seen = set()
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for raw in f:
                m = FLAKE.match(re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw))
                if m and m.groups() not in seen:
                    seen.add(m.groups())
                    append_line(queue, "flakes.jsonl", {"v": 1, "at": time.time(), "gate": m.group(1), "test": m.group(2),
                                                        "lead": int(lead), "attempt": int(attempt), "log": log})
    except FileNotFoundError:
        return


def cmd_history(args):
    (queue, entry, outcome), o = parse(args, ("lead", "attempt", "log", "main-sha", "summary-file"), ())
    e = read_entry(entry)
    line = {
        "v": 1, "at": time.time(), "pid": e["pid"], "branch": e["branch"], "sha": e["sha"],
        "outcome": outcome,
        "lead": int(o["lead"]) if o.get("lead") else None,
        "attempt": int(o["attempt"]) if o.get("attempt") else None,
        "log": o.get("log") or None, "mainSha": o.get("main-sha") or None,
        "queuedAt": queued_at(entry),
    }
    if o.get("summary-file"):
        try:
            line["summary"] = load(o["summary-file"])
        except (OSError, ValueError):
            pass  # best effort, as everything here: the line without its summary
    append_line(queue, "history.jsonl", line)


def selftest():
    fails = 0

    def check(name, got, want):
        nonlocal fails
        if got == want:
            print(f"ok    {name}")
        else:
            print(f"FAIL  {name}: expected {want!r}, got {got!r}")
            fails += 1

    with tempfile.TemporaryDirectory() as q:
        a = os.path.join(q, "1700000000000000000-11.entry")
        b = os.path.join(q, "1700000001000000000-22.entry")
        with open(a, "w") as f:
            f.write("11\tbr-a\t" + "a" * 40 + "\t0\t/wt/a\n")
        with open(b, "w") as f:
            f.write("22\tbr-b\t" + "b" * 40 + "\t0\t/wt/b\n")
        cmd_start([q, "5", "1", q + "/train-5-1.log", "full", "6", "0", "--rider", a, "--rider", b,
                   "--skip", "alone=" + b])
        r = load(attempt_path(q, 5, 1))
        check("start: riders", [x["branch"] for x in r["riders"]], ["br-a", "br-b"])
        check("start: open", (r["outcome"], r["endedAt"], r["blame"]), (None, None, None))
        check("start: skipped", r["skipped"][0]["reason"], "alone")
        os.unlink(b)  # b's land.sh has exited: its rider record still knows its sha
        cmd_end([q, "5", "1", "green", "--main-sha", "c" * 40, "--landed", a, "--landed", b])
        r = load(attempt_path(q, 5, 1))
        check("end: landed keeps the sha of a vanished entry", r["landed"][1]["sha"], "b" * 40)
        check("end: landed mainSha", r["landed"][0]["mainSha"], "c" * 40)
        check("end: suspectsAfter is an empty list, not unknown", r["suspectsAfter"], [])
        cmd_start([q, "6", "1", q + "/train-6-1.log", "solo", "6", "0", "--rider", a])
        cmd_abort_open([q, "7"])
        check("abort-open: another lead's open record", load(attempt_path(q, 6, 1))["outcome"], "aborted")
        check("abort-open: a closed record is left", load(attempt_path(q, 5, 1))["outcome"], "green")
        cmd_history([q, a, "landed", "--lead", "5", "--attempt", "1", "--main-sha", "c" * 40])
        cmd_history([q, b, "withdrawn"])
        lines = [json.loads(x) for x in open(os.path.join(q, "history.jsonl"))]
        check("history: two lines", len(lines), 2)
        check("history: queuedAt from the entry name", lines[0]["queuedAt"], 1700000000.0)
        check("history: a vanished entry keeps its pid", (lines[1]["pid"], lines[1]["branch"]), (22, None))
        check("history: no summary unless given", "summary" in lines[0], False)
        sf = os.path.join(q, "s.json")
        with open(sf, "w") as f:
            json.dump({"reason": "red", "tests": [{"name": "Backend.Tests.A.B", "error": "x"}]}, f)
        cmd_history([q, a, "red", "--lead", "5", "--attempt", "2", "--summary-file", sf])
        cmd_history([q, a, "red", "--summary-file", os.path.join(q, "missing.json")])
        lines = [json.loads(x) for x in open(os.path.join(q, "history.jsonl"))]
        check("history: the summary object", lines[2]["summary"]["tests"][0]["name"], "Backend.Tests.A.B")
        check("history: an unreadable summary file still writes the line", ("summary" in lines[3], lines[3]["outcome"]), (False, "red"))
        log = os.path.join(q, "train-5-2.log")
        with open(log, "w") as f:
            f.write("[gates] flake: backend Backend.Tests.F.One\n\x1b[1m[shard 2] [gates] flake: db Backend.Tests.F.Two(x: 1)\x1b[0m\n"
                    "[gates] flake: backend Backend.Tests.F.One\n  [gates] flake: not at the start\n")
        cmd_flakes([q, log, "5", "2"])
        cmd_flakes([q, os.path.join(q, "gone.log"), "5", "3"])
        fl = [json.loads(x) for x in open(os.path.join(q, "flakes.jsonl"))]
        check("flakes: one line per flake, each once", [(x["gate"], x["test"]) for x in fl],
              [("backend", "Backend.Tests.F.One"), ("db", "Backend.Tests.F.Two(x: 1)")])
        check("flakes: lead, attempt and log", (fl[0]["v"], fl[0]["lead"], fl[0]["attempt"], fl[0]["log"]), (1, 5, 2, log))
    print("[land-record] all passed" if not fails else f"[land-record] {fails} failed")
    return 1 if fails else 0


def main(argv):
    if argv[1:] == ["--selftest"]:
        return selftest()
    commands = {"start": cmd_start, "end": cmd_end, "abort-open": cmd_abort_open, "history": cmd_history,
                "flakes": cmd_flakes}
    if len(argv) < 2 or argv[1] not in commands:
        print(__doc__, file=sys.stderr)
        return 2
    commands[argv[1]](argv[2:])
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):      # LF on every platform: bash reads this output
        _stream.reconfigure(newline="\n")
    sys.exit(main(sys.argv))
