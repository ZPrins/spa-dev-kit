#!/usr/bin/env python3
"""The state of one repository's landing train, as one JSON object on stdout. Read-only.

    snapshot.py [--repo DIR] [--queue DIR] [--no-ci]

--repo is any directory inside the repository (default: the working directory). The queue is the one
land.sh uses for that repository, /tmp/land-queue-<id of the repository>, unless --queue or LAND_QUEUE
names another.

FACTS ONLY. Everything here is read from what land.sh wrote down, never inferred from a log or from an
entry disappearing:
  $QUEUE/*.entry, *.result        who is queued and how each ended
  $QUEUE/attempts/*.json          each train: its riders, suspects, blame, outcome (land-record.py)
  $QUEUE/history.jsonl            one line per settled entry, a refusal with its summary
  $QUEUE/train-<lead>-<n>.log     the running train's gates: the `[gates]` lines gates.sh prints
  $QUEUE/halving                  how many branches a red train left under suspicion
plus /proc for which land.sh processes are alive, `git` for the repository, and (unless --no-ci or
"land_main_ci": false) `gh` for the main branch's hosted CI runs.

It writes two small caches of its own, outside the queue and the repository
(~/.cache/land-train-panel/<id>/): the last CI answer (60 s) and how long each gate usually takes.
A repository with no landing train answers {"installed": false} and reads nothing else.
"""
import fcntl
import glob
import json
import os
import re
import subprocess
import sys
import time

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
NOW = time.time()


def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return None


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def run(argv, cwd=None, timeout=10, stdin=None):
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, input=stdin)
        return p.stdout if p.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def repository(start):
    """(top of this worktree, the main checkout, the id land.sh keys its queue on), or None outside a repository."""
    top = run(["git", "-C", start, "rev-parse", "--show-toplevel"])
    common = run(["git", "-C", start, "rev-parse", "--path-format=absolute", "--git-common-dir"])
    if not top or not common:
        return None
    # land.sh: `git rev-parse --path-format=absolute --git-common-dir | cksum | cut -d' ' -f1`
    crc = run(["cksum"], stdin=common)
    if not crc:
        return None
    common = common.strip()
    main = os.path.dirname(common) if os.path.basename(common) == ".git" else common
    return top.strip(), main, crc.split()[0]


def setting(top, key, default):
    data = read_json(os.path.join(top, ".claude", "dev-kit.json"))
    value = data.get(key) if isinstance(data, dict) else None
    return value if type(value) is type(default) else default


def proc_cwd(pid):
    """The process's working directory; "" when it is gone; None when it exists but is another user's."""
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except PermissionError:
        return None
    except OSError:
        return ""


def read_entries(queue):
    entries = []
    for path in sorted(glob.glob(os.path.join(queue, "*.entry"))):
        parts = (read(path) or "").rstrip("\n").split("\t")
        if len(parts) < 5 or not parts[0].isdigit():
            continue
        pid, branch, sha, alone, worktree = parts[:5]
        cwd = proc_cwd(pid)
        result = (read(path[:-6] + ".result") or "").split()
        try:
            since = int(os.path.basename(path).split("-", 1)[0]) / 1e9
        except ValueError:
            since = os.path.getmtime(path)
        entries.append({
            "pid": int(pid), "branch": branch, "sha": sha[:8], "fullSha": sha, "alone": alone == "1",
            "alive": os.path.exists(f"/proc/{pid}") if cwd is None else cwd == worktree,
            "since": since, "result": result[0] if result else None,
            "resultDetail": result[1] if len(result) > 1 else None, "inTrain": None, "suspect": None,
        })
    return entries


def typical_times(cache_dir, train_key, finished):
    """Median of the last five measured times of each gate; records this train's finished gates once."""
    path = os.path.join(cache_dir, "typical.json")
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(path + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = read_json(path) or {"seen": [], "gates": {}}
            changed = False
            for gate, secs in finished.items():
                key = f"{train_key}:{gate}"
                if key not in state["seen"]:
                    state["seen"] = (state["seen"] + [key])[-400:]
                    state["gates"][gate] = (state["gates"].get(gate, []) + [secs])[-5:]
                    changed = True
            if changed:
                with open(path + ".tmp", "w") as f:
                    json.dump(state, f)
                os.replace(path + ".tmp", path)
    except OSError:
        state = read_json(path) or {"gates": {}}
    return {gate: sorted(xs)[len(xs) // 2] for gate, xs in state.get("gates", {}).items() if xs}


def read_train(queue, cache_dir):
    """The newest attempt record and its log: the running train, or the last one."""
    records = []
    for path in glob.glob(os.path.join(queue, "attempts", "*.json")):
        record = read_json(path)
        if isinstance(record, dict) and record.get("startedAt"):
            records.append(record)
    if not records:
        return None, None
    record = max(records, key=lambda r: r["startedAt"])
    lead, attempt = record.get("lead"), record.get("attempt")
    running = record.get("endedAt") is None and os.path.exists(f"/proc/{lead}")
    log = record.get("log") or os.path.join(queue, f"train-{lead}-{attempt}.log")
    text = ANSI.sub("", read(log) or "")
    try:
        mtime = os.path.getmtime(log)
    except OSError:
        mtime = record.get("endedAt") or record["startedAt"]

    day0 = time.mktime(time.localtime(mtime)[:3] + (0, 0, 0, 0, 0, -1))

    def at(hms):
        hh, mm, ss = (int(x) for x in hms.split(":"))
        t = day0 + hh * 3600 + mm * 60 + ss
        return t - 86400 if t > mtime + 60 else t   # a gate that started before midnight

    names = []
    listed = re.findall(r"^\[gates\] gates: (.*)$", text, re.M)
    if listed:
        names = listed[-1].split()
    started = {name: at(t) for t, name in re.findall(r"^\[gates\] (\d\d:\d\d:\d\d) started (\w+)", text, re.M)}
    finished = {name: (verdict, int(secs)) for name, verdict, secs in
                re.findall(r"^\[gates\] \d\d:\d\d:\d\d finished (\w+): (pass|FAIL) \((\d+)s\)", text, re.M)}
    for name in list(started) + list(finished):
        if name not in names:
            names.append(name)
    typical = typical_times(cache_dir, f"{lead}-{attempt}", {n: s for n, (_, s) in finished.items()})
    gates = []
    for name in names:
        if name in finished:
            state, secs = ("pass" if finished[name][0] == "pass" else "fail"), finished[name][1]
        elif name in started:
            state, secs = ("run" if running else "stopped"), None
        else:
            state, secs = "wait", None
        gates.append({"name": name, "state": state, "secs": secs, "typical": typical.get(name),
                      "startedAt": started.get(name)})

    history = []
    for r in sorted((r for r in records if r.get("lead") == lead), key=lambda r: r.get("attempt") or 0):
        history.append({"attempt": r.get("attempt"), "kind": r.get("kind"), "outcome": r.get("outcome"),
                        "riders": [x.get("branch") for x in r.get("riders") or []],
                        "landed": [x.get("branch") for x in r.get("landed") or []],
                        "refused": [x.get("branch") for x in r.get("refused") or []]})
    blame = record.get("blame") or {}
    train = {"lead": lead, "attempt": attempt, "running": running, "kind": record.get("kind"),
             "startedAt": record["startedAt"], "endedAt": record.get("endedAt"), "outcome": record.get("outcome"),
             "blameRun": blame.get("branch"), "blameWhy": blame.get("why"),
             "revertsOk": "[landing-reverts] ok" in text, "gates": gates, "attempts": history[-8:]}
    return train, record


def prequeue(entries, main, top):
    """land.sh runs for this repository that have not joined the queue yet: still in their checks."""
    queued = {e["pid"] for e in entries}
    worktrees = set()
    for line in (run(["git", "-C", top, "worktree", "list", "--porcelain"]) or "").splitlines():
        if line.startswith("worktree "):
            worktrees.add(line[len("worktree "):])
    try:
        boot = float(next(line.split()[1] for line in open("/proc/stat") if line.startswith("btime")))
    except (OSError, StopIteration, ValueError):
        boot = 0.0
    ticks = os.sysconf("SC_CLK_TCK")
    children = {}
    stats = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            st = read(f"/proc/{d}/stat") or ""
            try:
                fields = st.rsplit(")", 1)[1].split()
                stats[int(d)] = fields
                children.setdefault(int(fields[1]), []).append(int(d))
            except (IndexError, ValueError):
                pass
    found = []
    for pid, fields in stats.items():
        if pid in queued:
            continue
        argv = (read(f"/proc/{pid}/cmdline") or "").split("\0")
        if len(argv) < 2 or os.path.basename(argv[0]) != "bash" or os.path.basename(argv[1]) != "land.sh":
            continue
        cwd = proc_cwd(pid)
        # Only a landing started from one of this repository's worktrees; never the train's own (land-train.*,
        # land-pre.*) and never land.sh's self-test, which runs in throwaway repositories.
        if not cwd or cwd not in worktrees or os.path.basename(cwd).startswith(("land-train.", "land-pre.")):
            continue
        branch = (run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"]) or "").strip() or os.path.basename(cwd)
        try:
            since = boot + int(fields[19]) / ticks
        except (IndexError, ValueError):
            since = NOW
        stage = "checking"
        stack = list(children.get(pid, []))
        while stack:
            child = stack.pop()
            if "gates.sh" in (read(f"/proc/{child}/cmdline") or ""):
                stage = "quick gates"
                break
            stack.extend(children.get(child, []))
        found.append({"pid": pid, "branch": branch, "since": since, "stage": stage})
    return sorted(found, key=lambda x: x["since"])


OUTCOME_WORDS = {"main-red": "refused: main CI was red", "withdrawn": "withdrawn", "amended": "refused: amended while waiting",
                 "conflict": "refused: conflicts", "aborted": "attempt aborted", "error": "land.sh error",
                 "gave-up": "gave up", "dry-run": "dry run", "red": "refused: gates red"}
NEEDS_FIXING = ("red", "conflict", "amended", "reverts", "migration-clash", "quick", "checks")


def read_history(queue, entries, waiting_before_queue):
    lines = []
    for raw in (read(os.path.join(queue, "history.jsonl")) or "").splitlines():
        try:
            lines.append(json.loads(raw))
        except ValueError:
            pass
    rides = {}
    for path in glob.glob(os.path.join(queue, "attempts", "*.json")):
        for rider in (read_json(path) or {}).get("riders") or []:
            rides[rider.get("sha")] = rides.get(rider.get("sha"), 0) + 1
    landings, tries, latest = [], {}, {}
    for h in lines:
        branch = h.get("branch") or "?"
        tries[branch] = tries.get(branch, 0) + 1
        outcome = h.get("outcome") or "?"
        summary = h.get("summary") or {}
        why = OUTCOME_WORDS.get(outcome, "" if outcome == "landed" else f"refused: {outcome}")
        landings.append({"label": branch + (f" · {why}" if why else ""), "branch": branch, "sha": (h.get("sha") or "")[:8],
                         "outcome": outcome, "endedAt": h.get("at"), "queuedAt": h.get("queuedAt"),
                         "trains": rides.get(h.get("sha")), "tries": tries[branch]})
        if outcome == "landed":
            tries[branch] = 0
        latest[branch] = (h, summary)
    live = {e["branch"] for e in entries if e["alive"] and not e["result"]} | {x["branch"] for x in waiting_before_queue}
    needs = []
    for branch, (h, summary) in latest.items():
        reason = summary.get("reason") or h.get("outcome")
        # Only what the BRANCH must fix. Not landed, not main-red (main's CI, not the branch), not withdrawn.
        if reason not in NEEDS_FIXING:
            continue
        needs.append({"branch": branch, "sha": (h.get("sha") or "")[:8], "outcome": reason, "at": h.get("at") or NOW,
                      "gates": summary.get("gates") or [], "log": summary.get("log") or h.get("log"),
                      "tests": [t.get("name", "") for t in (summary.get("tests") or [])][:4],
                      "moreTests": max(0, len(summary.get("tests") or []) - 4) + (summary.get("moreTests") or 0),
                      "next": summary.get("next") or "", "culprit": summary.get("culprit") or "",
                      "status": "queued again" if branch in live else "not re-queued"})
    needs.sort(key=lambda n: -n["at"])
    return landings[-10:], needs


def main_ci(main, workflow, cache_dir, branch="main"):
    """The newest commits on origin/main with their CI outcome. Asked at most once a minute."""
    path = os.path.join(cache_dir, f"main-ci-{branch}.json".replace("/", "_"))
    cached = read_json(path)
    if cached and NOW - cached.get("at", 0) < 60:
        return cached["value"]
    stale = cached["value"] if cached else {"state": "unknown", "sha": None, "commits": []}
    log = run(["git", "-C", main, "log", f"origin/{branch}", "-8", "--format=%H%x09%ct%x09%s"])
    raw = run(["gh", "run", "list", "--branch", branch, "--workflow", os.path.basename(workflow), "--event", "push",
               "--limit", "25", "--json", "headSha,conclusion,status"], cwd=main, timeout=20)
    if log is None or raw is None:
        return stale
    try:
        runs = {r["headSha"]: r for r in json.loads(raw or "[]")}
    except (ValueError, KeyError, TypeError):
        return stale
    commits, current, group = [], None, 0
    for line in log.splitlines():
        sha, when, subject = (line.split("\t", 2) + ["", ""])[:3]
        own = runs.get(sha)
        if own or current is None:
            group += 1      # a new push, or the newest commits whose run has not appeared yet
        current = own or current
        r = own or current
        if r is None:
            outcome = "none"
        elif r.get("status") != "completed":
            outcome = "running"
        elif r.get("conclusion") == "success":
            outcome = "pass"
        elif r.get("conclusion") in ("failure", "timed_out", "startup_failure"):
            outcome = "fail"
        else:
            outcome = "none"    # cancelled or skipped: not a verdict
        commits.append({"sha": sha[:9], "at": int(when or 0), "subject": subject, "outcome": outcome, "push": group})
    verdict = next((c for c in commits if c["outcome"] in ("pass", "fail")), None)
    state = "running" if commits and commits[0]["outcome"] == "running" and not verdict else (verdict["outcome"] if verdict else "none")
    if verdict and verdict["outcome"] == "fail":
        state = "fail"      # land.sh refuses on the newest COMPLETED run, whatever is running now
    value = {"state": state, "sha": (verdict or (commits[0] if commits else {})).get("sha"), "commits": commits}
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(path + f".{os.getpid()}", "w") as f:
            json.dump({"at": NOW, "value": value}, f)
        os.replace(path + f".{os.getpid()}", path)
    except OSError:
        pass
    return value


def host():
    load = [float(x) for x in (read("/proc/loadavg") or "0 0 0").split()[:3]]
    mem = {}
    for line in (read("/proc/meminfo") or "").splitlines():
        key, _, value = line.partition(":")
        if key in ("MemTotal", "MemAvailable") and value.split():
            mem[key] = int(value.split()[0]) // 1024
    gate_pids, parents = set(), {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            argv = (read(f"/proc/{d}/cmdline") or "").split("\0")
            if len(argv) > 1 and os.path.basename(argv[0]) == "bash" and os.path.basename(argv[1]) == "gates.sh":
                gate_pids.add(int(d))
                try:
                    parents[int(d)] = int((read(f"/proc/{d}/stat") or "").rsplit(")", 1)[1].split()[1])
                except (IndexError, ValueError):
                    parents[int(d)] = 0
    return {"load": load, "cores": os.cpu_count() or 1, "memTotalMb": mem.get("MemTotal", 0),
            "memAvailMb": mem.get("MemAvailable", 0),
            "gateRuns": sum(1 for pid in gate_pids if parents.get(pid) not in gate_pids)}


def snapshot(start, queue_override, with_ci):
    repo = repository(start)
    if repo is None:
        return {"now": NOW, "installed": False, "why": "not inside a git repository"}
    top, main, repo_id = repo
    queue = queue_override or os.environ.get("LAND_QUEUE") or f"/tmp/land-queue-{repo_id}"
    has_script = any(os.path.isfile(os.path.join(base, "scripts", "landing", "land.sh")) for base in (top, main))
    if not has_script and not os.path.isdir(queue):
        return {"now": NOW, "installed": False, "repo": os.path.basename(main),
                "why": "no scripts/landing/land.sh here and no landing queue for this repository"}
    cache_dir = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "land-train-panel", repo_id)

    entries = read_entries(queue)
    halving = (read(os.path.join(queue, "halving")) or "").strip()
    halving = int(halving) if halving.isdigit() else 0
    cap = setting(top, "land_train_cap", 6)
    train, record = read_train(queue, cache_dir)
    if train and train["running"]:
        riders = {x.get("sha") for x in record.get("riders") or []}
        suspects = {x.get("sha") for x in record.get("suspects") or []}
        for e in entries:
            e["inTrain"] = e["fullSha"] in riders
            e["suspect"] = e["fullSha"] in suspects
    before = prequeue(entries, main, top)
    landings, needs = read_history(queue, entries, before)
    ci_on = with_ci and setting(top, "land_main_ci", True)
    branch = setting(top, "main_branch", "main")
    ci = main_ci(main, setting(top, "ci_workflow", ".github/workflows/ci.yml"), cache_dir, branch) if ci_on else None
    return {"now": NOW, "installed": True, "repo": os.path.basename(main), "queue": queue,
            "branch": branch, "halving": halving, "limit": (halving + 1) // 2 if halving > 0 else cap,
            "entries": entries, "train": train, "prequeue": before, "needsFixing": needs, "landings": landings,
            "mainCi": ci, "host": host()}


def main(argv):
    opts = {"--repo": os.getcwd(), "--queue": ""}
    with_ci, i = True, 0
    while i < len(argv):
        if argv[i] == "--no-ci":
            with_ci = False
            i += 1
        elif argv[i] in opts and i + 1 < len(argv):
            opts[argv[i]] = argv[i + 1]
            i += 2
        else:
            print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
            return 2
    json.dump(snapshot(opts["--repo"], opts["--queue"], with_ci), sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
