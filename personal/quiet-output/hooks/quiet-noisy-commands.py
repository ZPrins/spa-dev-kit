#!/usr/bin/env python3
"""
Claude Code PreToolUse hook (matcher: Bash) that keeps noisy command output out of context.

Two modes, one file:

  1. Hook mode (no args, JSON on stdin). If the Bash command looks noisy — a build, an install, a
     test run, anything that draws a progress bar — it is rewritten so its combined output goes to a
     temp file, and this script is then invoked in filter mode on that file. The command's own exit
     status is preserved. Commands that do not look noisy, or that already pipe/redirect their
     output, are left exactly as written.

  2. Filter mode (--filter <file> <exit-code> <label>). Prints the whole output when it is short.
     When it is long, prints only the lines that matter — errors, failures, warnings, and the final
     summary — plus a one-line header naming where the full log was kept.

Nothing is ever discarded: the full output is always saved under LOG_DIR.
"""
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time

# ---- tunables -------------------------------------------------------------------------------------

SHORT_OUTPUT_LINES = 40          # at or below this, the whole output is shown untouched
TAIL_LINES = 12                  # the final summary: always keep this many trailing lines
MAX_KEPT_LINES = 160             # if the filter still keeps more than this, show head+tail of it
LOG_DIR = os.environ.get("CLAUDE_QUIET_LOG_DIR") or os.path.join(tempfile.gettempdir(), "claude-quiet")
LOG_RETENTION_SECONDS = 2 * 24 * 3600

# Lines to keep when output is long. Case-insensitive.
KEEP = re.compile(
    r"(?i)("
    r"\w*error\b|\berrors\b|\bfail(ed|ure|ures|ing)?\b|\bfatal\b|\w*exception\b|\bpanic\b|\btraceback\b|"
    r"\bwarn(ing|ings)?\b|\bdenied\b|\bnot found\b|\bcannot\b|\bcould not\b|\bunable\b|\bmissing\b|"
    r"\btime(d)? out\b|\brefused\b|\bconflict\b|\bdeprecated\b|"
    r"npm err|err!|\bE:\s|"
    r"\bbuild succeeded\b|\bbuild failed\b|\btime elapsed\b|\bpassed!|\bfailed!|\btotal tests\b|\bskipped:|"
    r"^\s*(tests?|test files?|test suites?|snapshots?|duration|time|start at)\s*[:=]|"
    r"\badded \d+ packages?\b|\bremoved \d+ packages?\b|\bchanged \d+ packages?\b|\baudited\b|"
    r"\bvulnerabilit|\bup to date\b|\bexit code\b|\bexited with\b|"
    r"\bsuccessfully (installed|built|tagged|pushed)\b|\bcompleted\b|\bfinished in\b|\bdone in\b|"
    r"^\s*(✗|×|✘|❌|FAIL\b|ERROR\b|WARN\b|not ok\b)"
    r")"
)

# Lines that match KEEP but are still noise on their own.
DROP = re.compile(
    r"(?i)("
    r"^\s*\d+\s+warning\(s\)\s*$|^\s*\d+\s+error\(s\)\s*$|"   # kept via the summary tail anyway
    r"^\s*warning\s*$|^\s*error\s*$|"
    r"^\s*npm warn (?:ERESOLVE|config|old lockfile)|"
    r"^\s*(✓|✔|√|PASS\b|ok\s+\d)|"                            # a passing test, whatever its name says
    r"^\s*\[\s*[=#>\-\.\s]*\]\s*\d*%?\s*$"                   # bare progress bars
    r")"
)

# A line that opens a failure block. The next few lines (the assertion, the diff, the stack) are
# kept as context even when they match nothing on their own.
FAILURE_HEADER = re.compile(
    r"(?i)(^\s*(FAIL\b|ERROR\b|×|✗|✘|❌|not ok\b)|\w*error\b|\w*exception\b|\bpanic\b|\btraceback\b|"
    r"\berror\s+(CS|MSB|NU|NETSDK|TS)\d+|npm err)"
)
CONTEXT_AFTER = 8
CONTEXT_CONTINUES = re.compile(r"^\s*([-+]\s|at\s|❯.*:\d+:\d+|\d+\s*\||\|)")   # diff, stack frame, code frame
CONTEXT_END = re.compile(r"^\s*<[a-zA-Z/!]")                                   # a DOM / XML dump begins

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")

# ---- what counts as noisy -------------------------------------------------------------------------

# Each pattern is matched against one shell segment (see split_segments) with env assignments and
# wrappers such as sudo/time/env stripped, so `make` only fires when make is the command.
NOISY = [
    r"^dotnet\s+(build|test|restore|publish|run|pack|clean|msbuild|tool\s+restore|workload)\b",
    r"^msbuild\b",
    r"^(npm|pnpm|yarn|bun)\s+(install|i|ci|add|update|upgrade|test|build|audit|run(\s+\S+)?)\b",
    r"^npx\s+(vitest|jest|mocha|tsc|vite|webpack|esbuild|eslint|playwright|cypress|prettier|tsx\s+\S*test)\b",
    r"^(vitest|jest|mocha|playwright|cypress|tsc|vite|webpack|esbuild|rollup)\b",
    r"^node\s+\S*(vitest|jest|mocha)\b",
    r"^(pip3?|pipx|uv|poetry|conda|pdm)\s+(install|sync|add|download|uninstall|update|upgrade)\b",
    r"^(pytest|py\.test|tox|nox)\b",
    r"^python3?\s+-m\s+(pytest|pip|unittest|build|tox)\b",
    r"^(cargo|go)\s+(build|test|install|get|run|check|clippy|vet|mod\s+(download|tidy))\b",
    r"^(make|cmake|ninja|meson|bazel|buck2?)\b",
    r"^(mvn|mvnw|gradle|gradlew|\./gradlew|\./mvnw|sbt|ant)\b",
    r"^(apt|apt-get|dnf|yum|brew|apk|pacman|zypper|snap|choco|winget)\s+(install|update|upgrade|remove|dist-upgrade|full-upgrade)\b",
    r"^docker(\s+compose)?\s+(build|pull|push|up)\b",
    r"^docker-compose\s+(build|pull|up)\b",
    r"^(podman|nerdctl)\s+(build|pull|push)\b",
    r"^git\s+(clone|fetch|pull|push|lfs\s+\S+|submodule\s+update)\b",
    r"^wget\b",
    r"^curl\b(?!.*\s-s)(?!.*--silent)",
    r"^(rsync|scp)\b.*(--progress|-P\b)",
    r"^(terraform|tofu|pulumi)\s+(init|plan|apply|destroy)\b",
    r"^(helm)\s+(install|upgrade|dependency)\b",
    r"^(kubectl)\s+(apply|rollout)\b",
    r"^(gem|bundle)\s+(install|update|exec\s+rspec)\b",
    r"^(rspec|rake\s+(test|spec))\b",
    r"^(composer)\s+(install|update|require)\b",
    r"^(phpunit)\b",
    r"^(swift|xcodebuild)\s+(build|test)\b",
    r"^(nix)\s+(build|develop|shell)\b|^nix-build\b",
]
NOISY_RE = [re.compile(p) for p in NOISY]

WRAPPERS = {"sudo", "time", "env", "nice", "nohup", "command", "exec", "stdbuf", "timeout", "doas"}
FILTER_PIPE = re.compile(r"\|\s*(grep|rg|tail|head|wc|sed|awk|sort|uniq|tee|less|more|cut|jq|python3?|xargs|tr|column)\b")
FILE_REDIRECT = re.compile(r"(?<![0-9&<])>>?\s*(?!&)\S")   # `> file`, `>> file`, `&> file`; not `2>&1`, `>&2`
MARKER = "__cq_out"


def split_segments(cmd: str):
    """Split a shell command line into simple-command segments. Quote-aware only enough to avoid
    splitting inside single/double quotes; heredoc bodies are treated as text."""
    segs, buf, i, n, q = [], [], 0, len(cmd), None
    while i < n:
        c = cmd[i]
        if q:
            buf.append(c)
            if c == "\\" and q == '"' and i + 1 < n:
                buf.append(cmd[i + 1]); i += 1
            elif c == q:
                q = None
        elif c in ("'", '"'):
            q = c; buf.append(c)
        elif c == "\\" and i + 1 < n:
            buf.append(c); buf.append(cmd[i + 1]); i += 1
        elif c == "\n" or c == ";":
            segs.append("".join(buf)); buf = []
        elif cmd.startswith("&&", i) or cmd.startswith("||", i):
            segs.append("".join(buf)); buf = []; i += 1
        elif c == "|" or c == "&":
            segs.append("".join(buf)); buf = []
        elif c in "({":
            segs.append("".join(buf)); buf = []
        elif c in ")}":
            segs.append("".join(buf)); buf = []
        else:
            buf.append(c)
        i += 1
    segs.append("".join(buf))
    return [s.strip() for s in segs if s.strip()]


def command_head(segment: str) -> str:
    """Strip leading VAR=value assignments and wrapper commands so the real command comes first."""
    try:
        words = shlex.split(segment, posix=True)
    except ValueError:
        words = segment.split()
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
        words = words[1:]
    while words and words[0] in WRAPPERS:
        words = words[1:]
        # skip option words belonging to the wrapper (e.g. `timeout 30`, `nice -n 5`, `sudo -u x`)
        while words and (words[0].startswith("-") or re.match(r"^\d+[smhd]?$", words[0])):
            words = words[1:]
    return " ".join(words)


def is_noisy(cmd: str) -> bool:
    if MARKER in cmd:
        return False                       # already rewritten
    if FILTER_PIPE.search(cmd):
        return False                       # the author is already filtering
    if FILE_REDIRECT.search(cmd):
        return False                       # output already goes to a file
    for seg in split_segments(cmd):
        head = command_head(seg)
        if any(rx.search(head) for rx in NOISY_RE):
            return True
    return False


def label_for(cmd: str) -> str:
    for seg in split_segments(cmd):
        head = command_head(seg)
        if any(rx.search(head) for rx in NOISY_RE):
            return head
    return cmd.strip()


def rewrite(cmd: str) -> str:
    me = os.path.abspath(__file__)
    py = sys.executable or "python3"
    label = shlex.quote(label_for(cmd)[:80])
    # Newlines around the body are deliberate: a trailing `# comment` or a heredoc would otherwise
    # swallow the closing brace. `( exit rc )` hands the original exit status back to the tool.
    return (
        f'{MARKER}="$(mktemp -t claude-quiet.XXXXXX)"\n'
        f"{{\n{cmd}\n}} >\"${MARKER}\" 2>&1\n"
        f"{MARKER}_rc=$?\n"
        f'{shlex.quote(py)} {shlex.quote(me)} --filter "${MARKER}" "${MARKER}_rc" {label} || cat "${MARKER}"\n'
        f'( exit "${MARKER}_rc" )'
    )


# ---- filter mode ----------------------------------------------------------------------------------

def normalise(raw: str):
    raw = ANSI.sub("", raw)
    out = []
    for line in raw.split("\n"):
        if "\r" in line:
            line = line.split("\r")[-1]     # a progress bar redraws in place; keep the final frame
        out.append(line.rstrip())
    while out and not out[-1]:
        out.pop()
    return out


def keep_log(src: str, label: str) -> str:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        now = time.time()
        for name in os.listdir(LOG_DIR):
            p = os.path.join(LOG_DIR, name)
            try:
                if now - os.path.getmtime(p) > LOG_RETENTION_SECONDS:
                    os.remove(p)
            except OSError:
                pass
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-")[:48] or "cmd"
        dest = os.path.join(LOG_DIR, f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{slug}.log")
        shutil.move(src, dest)
        return dest
    except Exception:
        return src


def choose_lines(lines):
    kept = []   # (index, text)
    seen = set()
    n = len(lines)
    tail_start = max(0, n - TAIL_LINES)
    context = 0
    for i, line in enumerate(lines):
        if i >= tail_start:
            kept.append((i, line)); continue
        if context > 0:
            context -= 1
            if DROP.search(line):
                continue                       # a passing test listed under a failing one
            if CONTEXT_END.search(line):
                context = 0                    # a DOM dump or similar wall of markup: stop here
                continue
            if CONTEXT_CONTINUES.search(line):
                context = max(context, 3)
            kept.append((i, line))
            if FAILURE_HEADER.search(line):
                context = CONTEXT_AFTER
            continue
        if not line.strip():
            continue
        if KEEP.search(line) and not DROP.search(line):
            key = line.strip()
            if key in seen:
                continue           # MSBuild prints every warning twice; once is enough
            seen.add(key)
            kept.append((i, line))
            if FAILURE_HEADER.search(line):
                context = CONTEXT_AFTER
    if len(kept) > MAX_KEPT_LINES:
        half = MAX_KEPT_LINES // 2
        kept = kept[:half] + [(-1, f"   ⋯ {len(kept) - 2 * half} more matching lines in the full log ⋯")] + kept[-half:]
    return kept


def render(lines, kept):
    out, prev = [], -1
    for i, text in kept:
        if i == -1:
            out.append(text); continue
        if prev != -1 and i > prev + 1:
            out.append(f"   ⋯ {i - prev - 1} lines ⋯")
        elif prev == -1 and i > 0:
            out.append(f"   ⋯ {i} lines ⋯")
        out.append(text)
        prev = i
    return out


def filter_mode(path: str, rc: str, label: str) -> int:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except OSError as e:
        sys.stderr.write(f"[quiet] could not read {path}: {e}\n")
        return 1
    lines = normalise(raw)
    if len(lines) <= SHORT_OUTPUT_LINES:
        sys.stdout.write("\n".join(lines) + ("\n" if lines else ""))
        try:
            os.remove(path)
        except OSError:
            pass
        return 0
    dest = keep_log(path, label)
    kept = choose_lines(lines)
    body = render(lines, kept)
    status = "exit 0" if rc == "0" else f"exit {rc}"
    sys.stdout.write(
        f"[quiet] {label}: {len(lines):,} lines → {len(kept)} shown · {status} · full log: {dest}\n"
        + "\n".join(body) + "\n"
    )
    return 0


# ---- hook mode ------------------------------------------------------------------------------------

def hook_mode() -> int:
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))   # UTF-8 on every platform
    except Exception:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    tool_input = payload.get("tool_input") or {}
    cmd = tool_input.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return 0
    if not is_noisy(cmd):
        return 0
    updated = dict(tool_input)
    updated["command"] = rewrite(cmd)
    json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated}}, sys.stdout)
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--filter":
        sys.exit(filter_mode(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "command"))
    if len(sys.argv) >= 3 and sys.argv[1] == "--check":
        # Debug aid: `quiet-noisy-commands.py --check 'dotnet build x'` prints noisy/quiet.
        print("noisy" if is_noisy(sys.argv[2]) else "quiet")
        sys.exit(0)
    sys.exit(hook_mode())
