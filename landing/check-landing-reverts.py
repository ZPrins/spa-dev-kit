#!/usr/bin/env python3
"""A landing must not undo a change that reached main after the landing's own work started.

  python3 check-landing-reverts.py                       # origin/main..HEAD
  python3 check-landing-reverts.py --base <rev> --head <rev> [--days N]
  python3 check-landing-reverts.py --selftest            # planted cases, throwaway repositories

Exit 0: nothing undone. Exit 1: refused, with the files and the commits. Exit 2: could not decide
(a git call failed, or --base is not an ancestor of --head) -- never a pass.

WHY THIS EXISTS

A feature landed 36 minutes after an unrelated fix and reverted all six of the fix's files. The
branch had been squashed with `git fetch && git reset --soft
origin/main`: the commit's PARENT was the new main, its TREE was the old one. To land.sh that is a
branch already on top of origin/main, so nothing was rebased; the gates were green because the old
code had been green; the push was a clean fast-forward. Nothing in the path could see it, and the
commit message could not say it because its author did not know. Files copied in from a stale
worktree produce the same commit by another route, so the check reads the result, not the command.

WHAT IT REFUSES

For every path the landing changes (base..head, net), against the commits that touched that path on
the base's first-parent history in the last --days days (default 14):

  modified   the landed file is what it was before one or more of those commits -- exactly, or in
             the lines one of them changed while the landing edits other lines. For the second:
             the commit's own patch still applies to the landed file, and merging the commit into
             the landed file is clean and changes it. A file that has the change merges to itself;
             a landing that rewrote those lines conflicts, and is an ordinary follow-up edit. And most of the
             names the commit introduced must be gone: a rewrite keeps them, a stale tree loses them.
  deleted    the path was added by one of those commits. (A stale tree does not have it.) A delete
             that git sees as a rename -- the content moved -- is not this.
  added      the path was deleted by one of those commits. (A stale tree still has it.) This covers
             the renamed-on-main case from the other side.

DELIBERATELY UNDOING A COMMIT

Name it in a commit message of the landing: `Reverts: <sha>` (7+ hex digits), one line per commit,
or git's own `This reverts commit <sha>`. A refusal is lifted only when every commit it names for a
file is named that way.

WHAT IT CANNOT SEE

A stale copy of a file whose in-between change is older than --days; and a landing that rewrites
the very lines an in-between commit changed into something that is neither the old nor the new text
-- which is an ordinary edit as far as any reader of the diff can tell.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

MAX_COMMITS_PER_PATH = 10

# Files a tool writes from the code (house rule: regenerate on a rebase, never hand-merge). For these only an exact old
# copy counts as an undo; see find_undone. Patterns (`*` crosses `/`); a project replaces the list with
# "generated_files" in .claude/dev-kit.json.
GENERATED = ["*/openapi/*.json", "*/types/api/*.d.ts", "*.g.cs", "*ModelSnapshot.cs"]


def is_generated(path: str) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in GENERATED)


def load_settings(repo: str) -> None:
    """The project's own list of generated files, when it gives one. An unreadable file is the default list."""
    global GENERATED
    try:
        with open(os.path.join(repo, ".claude", "dev-kit.json"), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("generated_files"), list):
            GENERATED = [str(p) for p in data["generated_files"]]
    except (OSError, ValueError):
        pass

SCRUBBED = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR")


class GitFailed(Exception):
    pass


def git(repo: str, *args: str, ok=(0,), stdin: bytes | None = None, env: dict | None = None) -> tuple[int, bytes]:
    # A caller's GIT_DIR must never point these commands at another repository (the self-test builds
    # throwaway ones; a leaked GIT_DIR once corrupted a shared .git this way).
    full = {k: v for k, v in os.environ.items() if k not in SCRUBBED}
    full.update(env or {})
    p = subprocess.run(["git", "-C", repo, *args], input=stdin, capture_output=True, env=full)
    if p.returncode not in ok:
        raise GitFailed(f"git {' '.join(args)} -> {p.returncode}: {p.stderr.decode(errors='replace').strip()}")
    return p.returncode, p.stdout


def out(repo: str, *args: str) -> str:
    return git(repo, *args)[1].decode(errors="replace").strip()


def blob(repo: str, rev: str, path: str) -> str | None:
    code, o = git(repo, "rev-parse", "-q", "--verify", f"{rev}:{path}", ok=(0, 1))
    return o.decode().strip() if code == 0 else None


def touching(repo: str, base: str, path: str, days: int) -> list[str]:
    """Commits on base's first-parent history that changed `path` within the window, newest first."""
    listing = out(repo, "log", "--first-parent", f"--since={days} days ago", f"-n{MAX_COMMITS_PER_PATH}",
                  "--format=%H", base, "--", path)
    return listing.split()


def named_reverts(repo: str, base: str, head: str) -> list[str]:
    messages = out(repo, "log", "--format=%B", f"{base}..{head}")
    found = re.findall(r"^Reverts: *([0-9a-f]{7,40})\b", messages, re.M)
    found += re.findall(r"^This reverts commit ([0-9a-f]{7,40})", messages, re.M)
    return found


def changed_paths(repo: str, base: str, head: str) -> list[tuple[str, str, str | None]]:
    """(status letter, path, renamed-to) for the landing's net change."""
    raw = git(repo, "diff", "--name-status", "-M", "-z", base, head)[1].decode(errors="surrogateescape")
    parts = [p for p in raw.split("\0")]
    result, i = [], 0
    while i < len(parts) and parts[i]:
        status = parts[i][0]
        if status in "RC":
            result.append((status, parts[i + 1], parts[i + 2]))
            i += 3
        else:
            result.append((status, parts[i + 1], None))
            i += 2
    return result


def find_undone(repo: str, base: str, head: str, days: int) -> list[tuple[str, str, list[str]]]:
    """(path, what happened, the commits undone) for every path the landing takes back in time."""
    scratch = tempfile.mkdtemp(prefix="landing-reverts-")
    # One throwaway index per side, so `git apply --cached --check` can ask "does this patch apply to
    # that tree" without a checkout.
    at_head = {"GIT_INDEX_FILE": os.path.join(scratch, "head.index")}
    at_base = {"GIT_INDEX_FILE": os.path.join(scratch, "base.index")}
    findings: list[tuple[str, str, list[str]]] = []
    try:
        git(repo, "read-tree", head, env=at_head)
        git(repo, "read-tree", base, env=at_base)

        def content(sha: str) -> bytes:
            return git(repo, "cat-file", "blob", sha)[1]

        def lacks(commit: str, path: str, landed: str, env: dict) -> bool:
            """That side's file lacks this commit's change to `path`, and nothing else explains it."""
            before, after = blob(repo, f"{commit}^", path), blob(repo, commit, path)
            if before is None or after is None or before == after:
                return False
            # 1. Every hunk of the commit still applies: the file is as the commit found it there.
            patch = git(repo, "diff", "--binary", "--no-renames", f"{commit}^", commit, "--", path)[1]
            if git(repo, "apply", "--cached", "--check", "-", ok=(0, 1, 128), stdin=patch, env=env)[0] != 0:
                return False
            # 2. ...which is also true of a file that HAS the change, when the hunk only appends between
            #    repeating lines (a method before a class's closing brace, an entry in generated JSON).
            #    So merge the commit into the landed file: if the change is there the merge returns the
            #    file unchanged; if the landing rewrote those lines it conflicts (an ordinary follow-up
            #    edit); only when the change is absent does it merge cleanly into something different.
            with tempfile.TemporaryDirectory(prefix="landing-reverts-merge-") as tmp:
                names = []
                for label, sha in (("landed", landed), ("before", before), ("after", after)):
                    names.append(os.path.join(tmp, label))
                    with open(names[-1], "wb") as f:
                        f.write(content(sha))
                p = subprocess.run(["git", "merge-file", "-p", *names], capture_output=True)
                return p.returncode == 0 and p.stdout != content(landed)

        def changed_lines(patch: bytes) -> tuple[set[bytes], set[bytes]]:
            """(added, removed) line texts of a unified diff, headers left out."""
            added, removed = set(), set()
            for line in patch.split(b"\n"):
                if line.startswith(b"+") and not line.startswith(b"+++"):
                    added.add(line[1:])
                elif line.startswith(b"-") and not line.startswith(b"---"):
                    removed.add(line[1:])
            return added, removed

        def names_gone(commit: str, path: str, landed: str) -> bool:
            """Most of the names the commit introduced to `path` are missing from the landed file -- or it introduced none.
            Without that the change is still there, rewritten: when two blocks end alike (two twin methods), merge-file can
            place the commit's added block after either and read a file that HAS it, rewritten, as lacking it (once: a
            rewrite of a scope builder, which kept its name, signature and doc, to bind a value)."""
            name = re.compile(rb"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")
            before, after = blob(repo, f"{commit}^", path), blob(repo, commit, path)
            introduced = set(name.findall(content(after))) - set(name.findall(content(before)))
            if not introduced:
                return True
            present = set(name.findall(content(landed)))
            return len(introduced - present) * 2 > len(introduced)

        def landing_touches(commit: str, path: str) -> bool:
            """The landing's own diff takes back a line the commit added, or brings back one it removed.
            Without that it cannot have undone the commit's change, whatever `lacks` reads into the
            file: in generated JSON whose blocks repeat, merge-file can place the commit's hunk on
            another, identical-looking block and so read a file that HAS the change as lacking it
            (once: an additive OpenAPI spec regen was refused as undoing an earlier commit's 404s)."""
            c_added, c_removed = changed_lines(
                git(repo, "diff", "--no-renames", f"{commit}^", commit, "--", path)[1])
            l_added, l_removed = changed_lines(
                git(repo, "diff", "--no-renames", base, head, "--", path)[1])
            return bool(l_removed & c_added) or bool(l_added & c_removed)

        def added_was_deleted(path: str) -> None:
            for commit in touching(repo, base, path, days):
                if blob(repo, commit, path) is None and blob(repo, f"{commit}^", path) is not None:
                    findings.append((path, "brings back a file deleted by", [commit]))
                    return

        for status, path, renamed_to in changed_paths(repo, base, head):
            if status == "M":
                commits = touching(repo, base, path, days)
                landed = blob(repo, head, path)
                deepest = -1
                for k, commit in enumerate(commits):
                    before = blob(repo, f"{commit}^", path)
                    if before is None:
                        break  # the commit that created the file: a modification cannot undo that
                    if before == landed:
                        deepest = k
                        break
                # A change the base already lacks was undone by an earlier landing, not by this one.
                at_main = blob(repo, base, path)
                if is_generated(path):
                    # Regenerated, never edited: only an exact old copy (a stale tree) is evidence. The line-level
                    # test misreads a regeneration that reorders look-alike blocks, or drops an endpoint its code
                    # removed, as an undo. Freshness against the code is the project's own gate to prove (the spec is
                    # what the code serves, the types are what the spec generates); the source files the code
                    # lives in get the full test below.
                    undone = commits[: deepest + 1]
                else:
                    undone = [c for k, c in enumerate(commits) if k <= deepest or
                              (lacks(c, path, landed, at_head) and not lacks(c, path, at_main, at_base)
                               and landing_touches(c, path) and names_gone(c, path, landed))]
                if undone:
                    findings.append((path, "is back to what it was before", undone))
            elif status == "D":
                commits = touching(repo, base, path, days)
                for k, commit in enumerate(commits):
                    if blob(repo, f"{commit}^", path) is None:
                        findings.append((path, "deletes a file added by", commits[: k + 1]))
                        break
            elif status == "A":
                added_was_deleted(path)
            elif status == "R" and renamed_to:
                added_was_deleted(renamed_to)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return findings


def check(repo: str, base: str, head: str, days: int) -> int:
    try:
        base_sha, head_sha = out(repo, "rev-parse", "--verify", f"{base}^{{commit}}"), out(repo, "rev-parse", "--verify", f"{head}^{{commit}}")
        code, _ = git(repo, "merge-base", "--is-ancestor", base_sha, head_sha, ok=(0, 1))
        if code != 0:
            print(f"[landing-reverts] cannot decide: {base} is not an ancestor of {head} -- rebase onto it first", file=sys.stderr)
            return 2
        findings = find_undone(repo, base_sha, head_sha, days)
        allowed = named_reverts(repo, base_sha, head_sha)
    except GitFailed as e:
        print(f"[landing-reverts] cannot decide: {e}", file=sys.stderr)
        return 2

    def is_allowed(commit: str) -> bool:
        return any(commit.startswith(a) for a in allowed)

    refused = [(p, what, [c for c in commits if not is_allowed(c)]) for p, what, commits in findings]
    refused = [f for f in refused if f[2]]
    lifted = len(findings) - len(refused)
    if not refused:
        note = f" ({lifted} file(s) undo a commit the landing names with Reverts:)" if lifted else ""
        print(f"[landing-reverts] ok: the landing undoes nothing that reached main in the last {days} days{note}")
        return 0

    def describe(commit: str) -> str:
        return out(repo, "log", "-1", "--date=format:%Y-%m-%d %H:%M", "--format=%h (%ad) %s", commit)[:140]

    shas: list[str] = []
    print("[landing-reverts] REFUSED: this landing undoes changes that are already on main.\n", file=sys.stderr)
    for path, what, commits in refused:
        print(f"  {path}\n      {what}:", file=sys.stderr)
        for c in commits:
            print(f"        {describe(c)}", file=sys.stderr)
            if c not in shas:
                shas.append(c)
    owned = " ".join(sorted({p for p, _, _ in refused}))
    print(f"""
The usual cause is a stale tree: the branch was squashed with `git reset --soft origin/main` (the
commit gets the new main as its parent and keeps the OLD files), or files were copied in from an
old worktree. The commit then carries old copies of files its change never meant to touch.

To fix, on the branch:
  - a file this change does not own -- take main's copy and amend:
        git checkout origin/main -- <path>
  - a file this change also edits -- re-apply the commit it lost, then keep your own edits:
        git diff <sha>^ <sha> -- <path> | git apply --3way
  - to squash safely next time:  git reset --soft "$(git merge-base origin/main HEAD)"  then rebase.
  Paths: {owned}

If undoing a commit IS the change, say so in a commit message of the landing, one line per commit:
{chr(10).join(f"    Reverts: {c[:12]}" for c in shas)}""", file=sys.stderr)
    return 1


# ---- self-test ---------------------------------------------------------------------------------------

BODY = [f"line {n}" for n in range(1, 41)]
API_TYPES = "frontend/src/types/api/app-api.v1.d.ts"


def selftest() -> int:
    failures: list[str] = []

    def run_case(name: str, expect: int, build, days: int = 14) -> None:
        with tempfile.TemporaryDirectory(prefix="landing-reverts-selftest-") as repo:
            git(repo, "init", "-q", "-b", "main")
            for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
                git(repo, "config", k, v)
            names = build(Repo(repo))
            devnull = open(os.devnull, "w")
            saved = sys.stdout, sys.stderr
            sys.stdout = sys.stderr = devnull
            try:
                got = check(repo, "main", "work", days)
                found = find_undone(repo, out(repo, "rev-parse", "main"), out(repo, "rev-parse", "work"), days) if got != 2 else []
            finally:
                sys.stdout, sys.stderr = saved
                devnull.close()
            if got != expect:
                failures.append(f"{name}: exit {got}, expected {expect}")
            elif names is not None:
                named = sorted({c for _, _, commits in found for c in commits})
                if named != sorted(names):
                    failures.append(f"{name}: named {[n[:7] for n in named]}, expected {[n[:7] for n in sorted(names)]}")
            print(f"  {'ok  ' if not failures or not failures[-1].startswith(name + ':') else 'FAIL'} {name}")

    class Repo:
        def __init__(self, path: str):
            self.path = path

        def write(self, name: str, lines: list[str]) -> None:
            full = os.path.join(self.path, name)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write("\n".join(lines) + "\n")

        def commit(self, message: str, date: str | None = None) -> str:
            git(self.path, "add", "-A")
            env = {"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date} if date else None
            git(self.path, "commit", "-q", "--allow-empty", "-m", message, env=env)
            return out(self.path, "rev-parse", "HEAD")

        def g(self, *args: str) -> str:
            return out(self.path, *args)

        def start(self) -> str:
            """main: a.txt and b.txt; `work` branches here and adds its own change to b.txt."""
            self.write("a.txt", BODY)
            self.write("b.txt", BODY)
            first = self.commit("first")
            self.g("checkout", "-q", "-b", "work")
            self.write("b.txt", BODY + ["work's own line"])
            self.commit("work: b")
            self.g("checkout", "-q", "main")
            return first

        def main_edits_a(self, line: int = 5, text: str = "changed on main") -> str:
            body = self.g("show", "main:a.txt").split("\n")
            body[line - 1] = text
            self.write("a.txt", body)
            return self.commit(f"main: a line {line}")

        def stale_squash(self, message: str = "work, squashed") -> None:
            """The defect: new parent, old tree."""
            self.g("checkout", "-q", "work")
            self.g("reset", "-q", "--soft", "main")
            self.commit(message)

    def stale_squash(r: Repo):
        r.start()
        e = r.main_edits_a()
        r.stale_squash()
        return [e]

    def clean_rebase(r: Repo):
        r.start()
        r.main_edits_a()
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        return []

    def stale_with_own_edit_in_the_same_file(r: Repo):
        r.start()
        r.g("checkout", "-q", "work")
        body = list(BODY)
        body[34] = "work edits line 35"
        r.write("a.txt", body)
        r.commit("work: a line 35")
        r.g("checkout", "-q", "main")
        e = r.main_edits_a(5)
        r.stale_squash()
        return [e]

    def follow_up_rewrites_the_same_line(r: Repo):
        r.start()
        r.main_edits_a(5)
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        body = r.g("show", "work:a.txt").split("\n")
        body[4] = "changed again, on purpose"
        r.write("a.txt", body)
        r.commit("work: a line 5 again")
        return []

    CLASS = ["class C", "{"] + [f"    void M{n}() {{ }}" for n in range(1, 9)] + ["    void Last()", "    {", "    }", "}"]
    APPENDED = ["", "    void Added()", "    {", "    }"]

    def main_appends(r: Repo) -> str:
        r.write("c.cs", CLASS)
        r.commit("first")
        r.g("checkout", "-q", "-b", "work")
        r.g("checkout", "-q", "main")
        r.write("c.cs", CLASS[:-1] + APPENDED + ["}"])
        return r.commit("main: append a method")

    def appended_block_is_present(r: Repo):
        main_appends(r)
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        body = r.g("show", "work:c.cs").split("\n")
        body[2] = "    void M1() { return; }"
        r.write("c.cs", body)
        r.commit("work: edit M1")
        return []

    def follow_up_edits_the_appended_block(r: Repo):
        main_appends(r)
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        body = r.g("show", "work:c.cs").split("\n")
        body[body.index("    void Added()")] = "    void AddedAndRenamed()"
        r.write("c.cs", body)
        r.commit("work: rename the added method")
        return []

    def appended_block_is_undone(r: Repo):
        e = main_appends(r)
        r.g("checkout", "-q", "work")
        body = list(CLASS)
        body[2] = "    void M1() { return; }"
        r.write("c.cs", body)
        r.commit("work: edit M1")
        r.stale_squash()
        return [e]

    # Generated OpenAPI JSON: every endpoint's responses look alike, so merge-file can line a commit's
    # hunk up with another endpoint's. Shaped after a real false refusal.
    def endpoint(name: str, with_404: bool = False) -> list[str]:
        not_found = ['      "404": {', '        "description": "Not Found",', '        "content": {',
                     '          "application/json": {', '            "schema": {', '              "$ref": "#/m"',
                     '            }', '          }', '        }', '      },']
        return ([f'  "/{name}": {{', '    "responses": {', '      "200": {', '        "description": "OK"', '      },',
                 '      "403": {', '        "description": "denied"', '      },']
                + (not_found if with_404 else [])
                + ['      "500": {', '        "description": "error"', '      }', '    }', '  },'])

    def schema(name: str, properties: int) -> list[str]:
        body = [f'  "{name}": {{', '    "type": "object",', '    "properties": {']
        for n in range(properties):
            body += [f'      "p{n}": {{', '        "type": "string",', '        "nullable": true', '      },']
        return body + ['    }', '  },']

    def spec(*parts: list[str]) -> list[str]:
        return ["{"] + [line for part in parts for line in part] + ["}"]

    def additive_regen_of_repeating_json(r: Repo):
        schemas = [schema("S0", 4), schema("S1", 4)]
        r.write("spec.json", spec(*[endpoint(f"e{n}") for n in range(5)], *schemas))
        r.commit("first")
        r.g("checkout", "-q", "-b", "work")
        r.g("checkout", "-q", "main")
        r.write("spec.json", spec(*[endpoint(f"e{n}", n == 3) for n in range(5)], *schemas))
        r.commit("main: a 404 on e3")
        later = [endpoint("e2"), endpoint("e3", True), endpoint("moved")]
        r.write("spec.json", spec(*later, *schemas))
        r.commit("main: e0 and e1 go, e4 is renamed")
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        r.write("spec.json", spec(*later, schema("Work", 2), *schemas))
        r.commit("work: one new schema, nothing else")
        return []

    # The generated API files (GENERATED): blocks are regenerated, not edited. Shaped after a real false
    # refusal (a regenerated types file kept every line an earlier commit added, reordered).
    def regenerated(r: Repo, main_block: bool, work_blocks: list[str]) -> str:
        r.write(API_TYPES, spec(*[endpoint(f"e{n}") for n in range(3)]))
        r.commit("first")
        r.g("checkout", "-q", "-b", "work")
        r.g("checkout", "-q", "main")
        r.write(API_TYPES, spec(endpoint("e0"), endpoint("fresh", True), endpoint("e1"), endpoint("e2")))
        e = r.commit("main: the fresh endpoint")
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        blocks = [endpoint("e0"), endpoint("e1"), endpoint("e2")] + [endpoint(b, b == "fresh") for b in work_blocks]
        r.write(API_TYPES, spec(*blocks))
        r.commit("work: regenerated")
        return e

    def regen_moves_mains_block(r: Repo):
        regenerated(r, True, ["fresh", "mine"])
        return []

    def regen_drops_mains_endpoint(r: Repo):
        regenerated(r, True, ["mine"])
        return []

    def stale_generated_copy(r: Repo):
        r.write(API_TYPES, spec(*[endpoint(f"e{n}") for n in range(3)]))
        r.write("a.txt", BODY)
        r.commit("first")
        r.g("checkout", "-q", "-b", "work")
        r.write("a.txt", BODY + ["work's own line"])
        r.commit("work: a")
        r.g("checkout", "-q", "main")
        r.write(API_TYPES, spec(endpoint("e0"), endpoint("fresh", True), endpoint("e1"), endpoint("e2")))
        e = r.commit("main: the fresh endpoint")
        r.stale_squash()
        return [e]

    # Two methods that end alike: merge-file can place a commit's added method after the twin of the context it was
    # written beside. Shaped after a real false refusal.
    TWIN_TAIL = ["        if (excluded is { Count: > 0 })", "        {", "            filters.Add(NotIn(excluded));", "        }", "",
                 "        return Join(filters);", "    }", ""]

    def twin(name: str, scope: str, bound: bool) -> list[str]:
        tail = [line.replace("NotIn(excluded)", "NotIn(b.List(excluded))") for line in TWIN_TAIL] if bound else TWIN_TAIL
        return [f"    /// {name}'s scope", f"    string {name}(int x, {'Binder b, ' if bound else ''}string[] excluded)", "    {",
                f"        var filters = {scope}(x{', b' if bound else ''});"] + tail

    TWINS = ["class C", "{"] + twin("A", "ScopeA", False) + ["    /// the revision", "    int Rev() { return 0; }", "}"]
    ADDED_TWIN = twin("B", "ScopeB", False)

    def main_adds_a_twin(r: Repo) -> str:
        r.write("t.cs", TWINS)
        r.commit("first")
        r.g("checkout", "-q", "-b", "work")
        r.g("checkout", "-q", "main")
        r.write("t.cs", TWINS[:14] + ADDED_TWIN + TWINS[14:])
        return r.commit("main: a twin method")

    def follow_up_rewrites_a_line_of_the_twin(r: Repo):
        main_adds_a_twin(r)
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        # Both twins are rewritten (bound), so merge-file can line main's hunk up after either and adds a second B.
        r.write("t.cs", ["class C", "{"] + twin("A", "ScopeA", True) + twin("B", "ScopeB", True) + TWINS[14:])
        r.commit("work: bind both twins' values")
        return []

    def stale_tree_lacks_the_twin(r: Repo):
        e = main_adds_a_twin(r)
        r.g("checkout", "-q", "work")
        body = list(TWINS)
        body[5] = "        var filters = ScopeA(x + 1);"
        r.write("t.cs", body)
        r.commit("work: edit A")
        r.stale_squash()
        return [e]

    def already_undone_on_main(r: Repo):
        r.start()
        e = r.main_edits_a(5)
        r.g("revert", "--no-edit", e)
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        body = r.g("show", "work:a.txt").split("\n")
        body[34] = "work edits line 35"
        r.write("a.txt", body)
        r.commit("work: a line 35")
        return []

    def undoes_the_newest_only(r: Repo):
        r.start()
        e = r.main_edits_a(5)
        r.g("revert", "--no-edit", e)
        x = r.main_edits_a(20, "also changed on main")
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        body = r.g("show", "work:a.txt").split("\n")
        body[19] = "line 20"
        r.write("a.txt", body)
        r.commit("work: put line 20 back")
        return [x]

    def two_commits_undone(r: Repo):
        r.start()
        e1 = r.main_edits_a(5)
        e2 = r.main_edits_a(20, "also changed on main")
        r.stale_squash()
        return [e1, e2]

    def only_the_newer_of_two_undone(r: Repo):
        r.start()
        r.main_edits_a(5)
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        r.g("checkout", "-q", "main")
        e2 = r.main_edits_a(20, "also changed on main")
        r.stale_squash()
        return [e2]

    def deletes_a_file_main_added(r: Repo):
        r.start()
        r.write("new.txt", ["added on main"])
        e = r.commit("main: new file")
        r.stale_squash()
        return [e]

    def brings_back_a_file_main_deleted(r: Repo):
        r.start()
        os.unlink(os.path.join(r.path, "a.txt"))
        e = r.commit("main: delete a")
        r.stale_squash()
        return [e]

    def main_renamed_and_edited(r: Repo):
        r.start()
        os.rename(os.path.join(r.path, "a.txt"), os.path.join(r.path, "a.md"))
        body = list(BODY)
        body[4] = "changed in the rename"
        r.write("a.md", body)
        e = r.commit("main: rename a")
        r.stale_squash()
        return [e]

    def landing_moves_a_recent_file(r: Repo):
        r.start()
        r.write("new.txt", BODY)
        r.commit("main: new file")
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        os.makedirs(os.path.join(r.path, "moved"))
        os.rename(os.path.join(r.path, "new.txt"), os.path.join(r.path, "moved", "new.txt"))
        r.commit("work: move it")
        return []

    def named_revert(r: Repo):
        r.start()
        e = r.main_edits_a()
        r.stale_squash(f"work, and undo that on purpose\n\nReverts: {e[:10]}")
        return [e]

    def git_revert(r: Repo):
        r.start()
        e = r.main_edits_a()
        r.g("checkout", "-q", "work")
        r.g("rebase", "-q", "main")
        r.g("revert", "--no-edit", e)
        return [e]

    def names_one_of_two(r: Repo):
        r.start()
        e1 = r.main_edits_a(5)
        e2 = r.main_edits_a(20, "also changed on main")
        r.stale_squash(f"work\n\nReverts: {e1[:10]}")
        return [e1, e2]

    def older_than_the_window(r: Repo):
        old = "2020-01-01T00:00:00"
        r.write("a.txt", BODY)
        r.write("b.txt", BODY)
        r.commit("first", old)
        r.g("checkout", "-q", "-b", "work")
        r.write("b.txt", BODY + ["work's own line"])
        r.commit("work: b", old)
        r.g("checkout", "-q", "main")
        body = list(BODY)
        body[4] = "changed on main"
        r.write("a.txt", body)
        r.commit("main: a", old)
        r.stale_squash()
        return []

    def not_rebased(r: Repo):
        r.start()
        r.main_edits_a()
        return None

    print("[landing-reverts] self-test")
    run_case("a stale squash that returns a file to its old content is refused", 1, stale_squash)
    run_case("the same work, rebased, passes", 0, clean_rebase)
    run_case("a stale file the landing also edits elsewhere is refused", 1, stale_with_own_edit_in_the_same_file)
    run_case("a follow-up that rewrites the same line passes", 0, follow_up_rewrites_the_same_line)
    run_case("an appended block that is present, though its patch would apply twice, passes", 0, appended_block_is_present)
    run_case("a follow-up that edits the appended block passes", 0, follow_up_edits_the_appended_block)
    run_case("an appended block the stale file lacks is refused", 1, appended_block_is_undone)
    run_case("an additive change to repeating JSON that keeps main's block passes", 0, additive_regen_of_repeating_json)
    run_case("a regenerated API file that only moves main's block passes", 0, regen_moves_mains_block)
    run_case("a regenerated API file that drops main's endpoint (a follow-up) passes", 0, regen_drops_mains_endpoint)
    run_case("a stale copy of a generated API file is still refused", 1, stale_generated_copy)
    run_case("a follow-up that rewrites both of two twin methods, one of them main's, passes", 0, follow_up_rewrites_a_line_of_the_twin)
    run_case("a stale tree that lacks a method main added beside its twin is refused", 1, stale_tree_lacks_the_twin)
    run_case("a change an earlier landing already undid is not this landing's", 0, already_undone_on_main)
    run_case("a file returned to a content it has had twice names only the newest commit", 1, undoes_the_newest_only)
    run_case("two commits undone in one file are both named", 1, two_commits_undone)
    run_case("only the commit that is undone is named", 1, only_the_newer_of_two_undone)
    run_case("deleting a file main just added is refused", 1, deletes_a_file_main_added)
    run_case("bringing back a file main just deleted is refused", 1, brings_back_a_file_main_deleted)
    run_case("a file main renamed and the stale tree still has is refused", 1, main_renamed_and_edited)
    run_case("moving a recently added file passes", 0, landing_moves_a_recent_file)
    run_case("`Reverts: <sha>` lifts the refusal", 0, named_revert)
    run_case("`git revert` lifts the refusal", 0, git_revert)
    run_case("naming one of two undone commits does not lift it", 1, names_one_of_two)
    run_case("a change older than the window is not seen (documented limit)", 0, older_than_the_window)
    run_case("a branch not on top of the base cannot be decided", 2, not_rebased)
    if failures:
        print("[landing-reverts] self-test FAILED:\n  " + "\n  ".join(failures), file=sys.stderr)
        return 1
    print("[landing-reverts] self-test passed")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if "--selftest" in args:
        return selftest()
    opts = {"--base": "origin/main", "--head": "HEAD", "--days": "14"}
    i = 0
    while i < len(args):
        if args[i] not in opts or i + 1 >= len(args):
            print(f"[landing-reverts] unknown or incomplete argument: {args[i]}", file=sys.stderr)
            return 2
        opts[args[i]] = args[i + 1]
        i += 2
    if not opts["--days"].isdigit() or int(opts["--days"]) < 1:
        print("[landing-reverts] --days takes a positive whole number", file=sys.stderr)
        return 2
    # The repository this copy of the script is in: land.sh runs the stacked tree's own copy.
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        repo = git(here, "rev-parse", "--show-toplevel")[1].decode().strip()
    except GitFailed as e:
        print(f"[landing-reverts] cannot decide: {e}", file=sys.stderr)
        return 2
    load_settings(repo)
    return check(repo, opts["--base"], opts["--head"], int(opts["--days"]))


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):      # LF on every platform: bash reads this output
        _stream.reconfigure(newline="\n")
    sys.exit(main())
