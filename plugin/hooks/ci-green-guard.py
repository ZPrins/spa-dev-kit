#!/usr/bin/env python3
"""
PreToolUse hook (Bash): nothing reaches the main branch on top of a red CI run.

WHY THIS EXISTS
---------------
A main branch can go weeks without one successful CI run while changes keep landing on it: the
per-job view looks mostly green, a failing step silently skips the lint and test steps behind it,
and real failures pile up unseen. Where this was written, `main` went 37 runs without a success.

GitHub cannot always enforce this: branch protection is not available on every plan, and commits
that reach the main branch by direct push never pass a PR check anyway. So the gate lives where the
pushes and merges are issued.

TWO RULES
---------
  PR merge  (`gh pr merge N`, `gh api .../pulls/N/merge`)
      Refused unless the CI workflow's latest run for the PR's HEAD commit concluded `success` --
      and, when the project configures one, the PR-description workflow's too (`pr_body_workflow`:
      a separate workflow, because it re-runs when the description is edited, so the newest run for
      the head decides). Still running, red, cancelled or missing -> refused, with what was found.

  promotion  (a team that lands on one branch and releases from others: `promotion_chain`)
      A push to a later branch of the chain is REFUSED: those branches only move through
      `promote.sh`, forward, to a commit the branch before already has. Running `promote.sh` ASKS:
      a promotion is the user's decision each time.

  push to main  (`git push ... main`, `HEAD:main`, `--all`, or a bare push from the main branch)
      Refused while the main branch's latest COMPLETED CI run is red -- a `push` run, the only kind
      that is a verdict about the branch (MAIN_RUN_EVENTS). Cancelled runs are skipped: a
      cancellation (a pending run replaced by a newer push, or one cancelled by hand) is not a
      verdict. While the branch is green, a direct push ASKS: changes land through the landing
      script (`land_command`), which runs every CI gate on this host under a landing lock and does
      its own push -- a push typed by hand skips all of that. The landing script applies the
      red-main rule itself, admitting only reverts while the branch is red.

When GitHub cannot be asked, the answer is `ask`, never a silent pass: a gate that waves things
through because it could not look is the failure this exists to prevent.

ESCAPE HATCH
------------
A one-shot env prefix, and ONLY the user may authorise it, in their own message:
    KIT_CI_RED_APPROVED=1 gh pr merge 72 --squash
The case it exists for: fixes that are each red alone and green together. Never set it on your own
initiative, and never to get past a refusal.

CONFIGURATION
-------------
`main_branch`, `repo`, `ci_workflow`, `pr_body_workflow` and `land_command` in the project's
`.claude/dev-kit.json`; see `kit_config.py`. Every key has a default.

FALSE-POSITIVE SAFETY
---------------------
Only a segment whose first token is `git` or `gh` is considered, heredoc bodies are stripped first,
and GitHub is only called when a segment really is a merge or a push to main -- every other Bash
command costs a regex. Parsing is `shell_parse.py`, shared with the other guards and quote-aware:
`git commit -m "fix; git push origin main"` is not a push, and a merge or push inside a
double-quoted `$(...)`, a backtick, `bash -c`, `sh -c` or `eval` is read too.
`python3 ci-green-guard.py --selftest` exercises the rules with the lookups stubbed;
`tests/test_ci_green_guard.py` pins where it looks.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shell_parse import exe_name, read_payload, shell_command, segments as shell_segments, strip_heredocs  # noqa: E402
from kit_config import load as load_config  # noqa: E402

CONFIG = load_config()

OVERRIDE = "KIT_CI_RED_APPROVED"
WORKFLOW_PATH = CONFIG["ci_workflow"]
# Optional: a second workflow that judges the PR description. Empty = only CI is required.
CHANGE_CLASS_PATH = CONFIG["pr_body_workflow"]
LAND_COMMAND = CONFIG["land_command"]
# (workflow, what to call it, what to do when it is red) -- every one must be green for a PR merge.
def pr_workflows(pr_body_path):
    required = [(WORKFLOW_PATH, "CI",
                 "A red PR run is the only evidence there is that this change works; merging it puts "
                 "the main branch on the same footing.")]
    if pr_body_path:
        required.append((pr_body_path, "the PR description gates",
                         "The PR description does not yet say what this project requires of it. Fix "
                         "the description -- editing it re-runs the gates. Do not edit a stated "
                         "merge-blocker out to get past this: clear it first."))
    return tuple(required)


PR_WORKFLOWS = pr_workflows(CHANGE_CLASS_PATH)
MAIN = CONFIG["main_branch"]
# The later branches of the promotion chain (test, prod, under whatever names): they move only through
# promote.sh, which takes a commit the branch before already has and checks that step's gate.
PROMOTED = tuple(b for b in CONFIG["promotion_chain"][1:] if isinstance(b, str) and b and b != CONFIG["main_branch"])
# Used only when `git remote get-url origin` cannot be read. Empty means the lookup fails, which asks.
DEFAULT_REPO = CONFIG["repo"]
DOC = "a green run must mean the code executed, and nothing lands on a red line"

# Conclusions that are a verdict about the code. `cancelled` and `skipped` are not: a newer push
# cancels an older PR run (`cancel-in-progress`), and the newer run is the one that counts. On `main`
# a running run is no longer cancelled, but a pending one can still be replaced by a newer push
# and any run can be cancelled by hand -- none of those is a verdict either.
VERDICTS = {"success", "failure", "timed_out", "startup_failure", "action_required", "neutral"}

# The events whose CI run on the main branch is a verdict about it: push only. A workflow may also
# run on workflow_dispatch, but a dispatched run can skip push-only steps, so a green one is a
# weaker verdict than a green push run and cannot stand for the state of the branch: counting it
# would let a hand-dispatched green run lift the refusal over a red push run.
# MUST agree with `main_verdict` in the landing script (`--event push`), which applies this
# red-main rule to a landing.
MAIN_RUN_EVENTS = ("push",)


# ---------------------------------------------------------------------------------------------
# Command parsing
# ---------------------------------------------------------------------------------------------

def segments(cmd):
    """(tokens, approved) for each `git` or `gh` command in `cmd`.

    Parsing -- quoting, heredocs, separators, substitutions, `bash -c` / `eval` strings -- is
    `shell_parse`, shared with the other three guards. It is quote-aware, so
    `git commit -m "fix; git push origin main"` is no longer read as a push to main (the old raw-string
    split refused it), and `"$(git push origin main)"` or `bash -c 'git push origin main'` is.
    """
    code, _ = strip_heredocs(cmd)
    return shell_segments(code, lambda exe: exe in ("git", "gh") or exe.endswith("promote.sh"), f"{OVERRIDE}=1")


def git_opts(toks):
    """Split `git [-C dir] [-c k=v] ... <sub> rest` -> (cwd or None, sub, rest)."""
    i, cwd = 1, None
    while i < len(toks) and toks[i].startswith("-"):
        if toks[i] == "-C" and i + 1 < len(toks):
            cwd = toks[i + 1]
            i += 2
            continue
        if toks[i] in ("-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(toks):
            i += 2
            continue
        i += 1
    if i >= len(toks):
        return cwd, None, []
    return cwd, toks[i], toks[i + 1:]


PUSH_VALUE_FLAGS = {"--repo", "--receive-pack", "--exec", "-o", "--push-option", "--signed"}


def push_destinations(rest, current_branch):
    """The branches `git push <rest>` would update on the remote; {"*"} for every branch (--all, --mirror)."""
    positionals, flags, i = [], set(), 0
    while i < len(rest):
        t = rest[i]
        if t.startswith("-"):
            name = t.split("=", 1)[0]
            flags.add(name)
            if name in PUSH_VALUE_FLAGS and "=" not in t:
                i += 1
        else:
            positionals.append(t)
        i += 1
    if {"--all", "--mirror"} & flags:
        return {"*"}
    if {"--tags", "--delete", "-d"} & flags and len(positionals) <= 1:
        return set()
    refspecs = positionals[1:]
    if not refspecs:
        # `git push` / `git push origin`: pushes the current branch to its upstream.
        return {current_branch()}
    found = set()
    for spec in refspecs:
        spec = spec.lstrip("+")
        dst = spec.split(":", 1)[1] if ":" in spec else spec
        if dst == "HEAD" and ":" not in spec:
            dst = current_branch()
        found.add(dst[len("refs/heads/"):] if dst.startswith("refs/heads/") else dst)
    return found


def push_targets_main(rest, current_branch):
    """True when `git push <rest>` would update the main branch on the remote."""
    found = push_destinations(rest, current_branch)
    return "*" in found or MAIN in found


def push_targets_promoted(rest, current_branch):
    """The later branch of the promotion chain that `git push <rest>` would move, or None."""
    if not PROMOTED:
        return None
    found = push_destinations(rest, current_branch)
    if "*" in found:
        return PROMOTED[0]
    return next((b for b in PROMOTED if b in found), None)


def is_promotion(toks):
    """A run of promote.sh that would move a branch (not --status, --dry-run or --help)."""
    return exe_name(toks[0]).endswith("promote.sh") and not ({"--status", "--dry-run", "--help", "-h"} & set(toks[1:]))


def pr_merge_number(toks):
    """PR number for `gh pr merge [N|url|branch]` or `gh api .../pulls/N/merge`; '' = current branch."""
    if len(toks) >= 3 and toks[1] == "pr" and toks[2] == "merge":
        for t in toks[3:]:
            if t.startswith("-"):
                continue
            m = re.search(r"(?:^|/pull/)#?(\d+)$", t)
            return m.group(1) if m else ("branch:" + t)
        return ""
    if len(toks) >= 3 and toks[1] == "api":
        path = next((t for t in toks[2:] if "pulls/" in t), "")
        m = re.search(r"pulls/(\d+)/merge\b", path)
        if m and re.search(r"(-X|--method)[= ]?\s*PUT", " ".join(toks), re.I):
            return m.group(1)
    return None


# ---------------------------------------------------------------------------------------------
# GitHub lookups (stubbed by --selftest)
# ---------------------------------------------------------------------------------------------

class Unknown(Exception):
    """GitHub could not be asked. Reported as `ask`, never as a pass."""


def gh_json(path):
    try:
        out = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=12)
    except Exception as e:  # gh missing, timeout
        raise Unknown(f"`gh api {path}` could not run: {e}")
    if out.returncode != 0:
        raise Unknown(f"`gh api {path}` failed: {(out.stderr or out.stdout).strip()[:200]}")
    try:
        return json.loads(out.stdout)
    except ValueError:
        raise Unknown(f"`gh api {path}` returned something that is not JSON")


def repo_slug(cwd):
    try:
        url = subprocess.run(["git", "-C", cwd or ".", "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        m = re.search(r"github\.com[:/]([^/]+/[^/.]+)", url)
        if m:
            return m.group(1)
    except Exception:
        pass
    return DEFAULT_REPO


def latest_ci_run(runs, completed_only=False, path=WORKFLOW_PATH):
    """The newest run of one workflow, skipping cancelled/skipped (superseded, not verdicts)."""
    mine = [r for r in runs if r.get("path", "").split("@")[0] == path]
    mine.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    for r in mine:
        if r.get("status") != "completed":
            if completed_only:
                continue
            return r
        if r.get("conclusion") in VERDICTS:
            return r
    return None


class GitHub:
    def __init__(self, cwd):
        self.cwd = cwd
        self.repo = repo_slug(cwd)

    def pr_head(self, number):
        if number.startswith("branch:"):
            owner = self.repo.split("/")[0]
            prs = gh_json(f"repos/{self.repo}/pulls?head={owner}:{number[7:]}&state=open")
            if not prs:
                raise Unknown(f"no open PR for branch {number[7:]}")
            pr = prs[0]
        else:
            pr = gh_json(f"repos/{self.repo}/pulls/{number}")
        return pr["number"], pr["head"]["sha"]

    def runs_for_sha(self, sha):
        return gh_json(f"repos/{self.repo}/actions/runs?head_sha={sha}&per_page=100").get("workflow_runs", [])

    def main_runs(self):
        # The CI workflow's own runs, so that no other workflow that runs on a push to the main
        # branch can take a place on the page of 20. GitHub filters by the event; the filter here
        # is the same rule, kept where the tests can see it.
        (event,) = MAIN_RUN_EVENTS
        runs = gh_json(f"repos/{self.repo}/actions/workflows/{WORKFLOW_PATH.rsplit('/', 1)[-1]}/runs"
                       f"?branch={MAIN}&event={event}&per_page=20").get("workflow_runs", [])
        return [r for r in runs if r.get("event") in MAIN_RUN_EVENTS]

    def current_branch(self):
        try:
            return subprocess.run(["git", "-C", self.cwd or ".", "rev-parse", "--abbrev-ref", "HEAD"],
                                  capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            return ""


# ---------------------------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------------------------

def describe(run):
    return (f"run {run.get('id')} on {str(run.get('head_sha', ''))[:8]}: "
            f"{run.get('status')}/{run.get('conclusion')} {run.get('html_url', '')}").strip()


def check_merge(gh, number):
    """-> None (allow) or (decision, reason)."""
    try:
        if number == "":
            branch = gh.current_branch()
            if not branch or branch == "HEAD":
                raise Unknown("`gh pr merge` names no PR and the current branch could not be read")
            number = "branch:" + branch
        pr_number, sha = gh.pr_head(number)
        runs = gh.runs_for_sha(sha)
    except Unknown as e:
        return ("ask", f"Could not read the CI state of this PR, so it is not known to be green. {e}")
    for path, name, why in PR_WORKFLOWS:
        run = latest_ci_run(runs, path=path)
        if run is None:
            return ("deny", f"PR #{pr_number}: {name} has no run for its head {sha[:8]}. "
                            "Push the branch (or edit the description, or re-run it) and merge once it is green.")
        if run.get("status") != "completed":
            return ("deny", f"PR #{pr_number}: {name} is still running for its head ({describe(run)}). "
                            "Merge once it concludes `success`.")
        if run.get("conclusion") != "success":
            return ("deny", f"PR #{pr_number}: {name} concluded `{run.get('conclusion')}` for its head "
                            f"({describe(run)}). {why}")
    return None


def check_push_main(gh):
    try:
        run = latest_ci_run(gh.main_runs(), completed_only=True)
    except Unknown as e:
        return ("ask", f"Could not read `main`'s CI state, so it is not known to be green. {e}")
    if run is None or run.get("conclusion") == "success":
        return ("ask", f"Changes land on `{MAIN}` through `{LAND_COMMAND}` from a worktree branch: it "
                       "stacks it with the branches waiting, runs every CI gate locally under the landing lock, and pushes. A push "
                       "typed by hand skips those gates. Use the landing script, or tell the user why not.")
    return ("deny", f"`main`'s latest completed CI run is red ({describe(run)}). Pushing more onto "
                    "a red line is how a branch stays red for weeks: nothing new can be shown to work while it is "
                    "red. Land the fix through a PR whose own CI run is green -- merging that is "
                    "allowed -- or ask the user.")


def classify(toks, gh):
    exe = exe_name(toks[0])
    if exe == "gh":
        number = pr_merge_number(toks)
        if number is None:
            return None
        return check_merge(gh, number)
    if exe.endswith("promote.sh"):
        if not is_promotion(toks):
            return None
        target = next((t for t in toks[1:] if not t.startswith("-")), "the next branch")
        return ("ask", f"This promotes to `{target}`: it moves that branch forward and records it. A promotion is the "
                       "user's decision, each time. Say which commit, from which branch, and what its gate found; "
                       "a `--sign-off` is the approving person's own words, never yours.")
    cwd, sub, rest = git_opts(toks)
    if sub != "push":
        return None
    promoted = push_targets_promoted(rest, gh.current_branch)
    if promoted:
        return ("deny", f"`{promoted}` is a later branch of the promotion chain ({' -> '.join((MAIN,) + PROMOTED)}). It only moves "
                        "forward to a commit the branch before it already has, through `promote.sh`, which checks that "
                        "step's gate and records the promotion. A push typed by hand skips all of that. "
                        f"Use `bash scripts/landing/promote.sh {promoted}`, or tell the user why not.")
    if cwd:
        # `git -C <dir> push`: the push is from that repository, so its CI decides, not the session's.
        gh.cwd = cwd
        gh.repo = repo_slug(cwd)
    if not push_targets_main(rest, gh.current_branch):
        return None
    return check_push_main(gh)


def verdict_for(cmd, gh_factory):
    for toks, approved in segments(cmd):
        exe = exe_name(toks[0])
        # Cheap pre-filter: only a merge or a push can reach GitHub at all.
        if exe == "gh" and pr_merge_number(toks) is None:
            continue
        if exe == "git" and git_opts(toks)[1] != "push":
            continue
        if exe.endswith("promote.sh") and not is_promotion(toks):
            continue
        if approved:
            # The user authorised this one command in their own message; do not even ask GitHub.
            continue
        verdict = classify(toks, gh_factory())
        if verdict:
            return verdict
    return None


def main():
    payload = read_payload()
    cmd = shell_command(payload)       # "" unless a shell tool (Bash, or PowerShell on Windows) is about to run
    if not cmd or not re.search(r"\b(git|gh)\b", cmd):
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    try:
        verdict = verdict_for(cmd, lambda: GitHub(cwd))
    except Exception as e:
        # Only a merge or a push to main gets past the pre-filter into code that can throw, so a
        # crash here is a merge/push whose CI state is unknown: ask, never wave it through.
        verdict = ("ask", f"The CI guard failed while checking this command ({type(e).__name__}: {e}).")
    if not verdict:
        return 0
    decision, reason = verdict
    tail = f"{reason}\n\nWhy: {DOC}. "
    if decision == "deny":
        tail += ("Do not retry this command or route around it. Tell the user what you wanted to land "
                 f"and what CI says, and let them decide. If THEY authorise it in their own message, "
                 f"prefix `{OVERRIDE}=1`.")
    else:
        tail += "Say what you are about to land and that CI could not be checked, then let the user answer."
    json.dump({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": ("Refused: " if decision == "deny" else "Needs your approval: ") + tail,
    }}, sys.stdout)
    return 0


# ---------------------------------------------------------------------------------------------
# Self-test: every rule, with GitHub stubbed. `python3 ci-green-guard.py --selftest`
# ---------------------------------------------------------------------------------------------

def selftest():
    # The PR-description workflow is optional; the cases below pin the rule for a project that has one.
    global CHANGE_CLASS_PATH, PR_WORKFLOWS, DEFAULT_REPO
    CHANGE_CLASS_PATH = CHANGE_CLASS_PATH or ".github/workflows/pr-body.yml"
    PR_WORKFLOWS = pr_workflows(CHANGE_CLASS_PATH)
    DEFAULT_REPO = DEFAULT_REPO or "acme/app"
    CI = WORKFLOW_PATH

    def run(conclusion, status="completed", created="2026-09-11T10:00:00Z", path=CI):
        return {"id": 1, "head_sha": "a" * 40, "status": status, "conclusion": conclusion,
                "created_at": created, "path": path, "html_url": ""}

    class Stub:
        def __init__(self, pr_runs=(), main_runs=(), branch="feature", fail=False):
            self.cwd, self.repo = ".", DEFAULT_REPO
            self._pr, self._main, self._branch, self._fail = list(pr_runs), list(main_runs), branch, fail

        def pr_head(self, number):
            if self._fail:
                raise Unknown("stubbed outage")
            return 72, "a" * 40

        def runs_for_sha(self, sha):
            return self._pr

        def main_runs(self):
            if self._fail:
                raise Unknown("stubbed outage")
            return self._main

        def current_branch(self):
            return self._branch

    CC = CHANGE_CLASS_PATH
    green, red = [run("success"), run("success", path=CC)], [run("failure"), run("success", path=CC)]
    cases = [
        # a PR merge also needs the PR-body workflow green for the same head
        ("gh pr merge 72", Stub(pr_runs=[run("success")]), "deny"),                            # never ran
        ("gh pr merge 72", Stub(pr_runs=[run("success"), run("failure", path=CC)]), "deny"),
        ("gh pr merge 72", Stub(pr_runs=[run("success"), run(None, status="in_progress", path=CC)]), "deny"),
        # an edit that fixed the description: the newest change-class run decides
        ("gh pr merge 72", Stub(pr_runs=[run("success"), run("failure", path=CC),
                                         run("success", created="2026-09-11T11:00:00Z", path=CC)]), None),
        ("gh pr merge 72", Stub(pr_runs=[run("success"), run("success", path=CC),
                                         run("failure", created="2026-09-11T11:00:00Z", path=CC)]), "deny"),
        # a green change-class run does not vouch for CI
        ("gh pr merge 72", Stub(pr_runs=[run("success", path=CC)]), "deny"),
        # a push to main is not a PR merge: no change-class run is looked for; green main still asks
        ("git push origin main", Stub(main_runs=[run("success")]), "ask"),
        # (command, stub, expected decision or None)
        ("gh pr merge 72 --squash", Stub(pr_runs=green), None),
        ("gh pr merge 72 --squash", Stub(pr_runs=red), "deny"),
        ("gh pr merge 72", Stub(pr_runs=[run(None, status="in_progress"), run("success", path=CC)]), "deny"),
        ("gh pr merge 72", Stub(pr_runs=[]), "deny"),
        ("gh pr merge https://github.com/acme/app/pull/72", Stub(pr_runs=red), "deny"),
        ("gh pr merge 72", Stub(fail=True), "ask"),
        ("gh pr merge --squash", Stub(pr_runs=red, branch="feature"), "deny"),     # current branch's PR
        ("gh pr merge --squash", Stub(pr_runs=green, branch="feature"), None),
        # a cancelled newest run is superseded, not a verdict: the red one beneath it decides
        ("gh pr merge 72", Stub(pr_runs=[run("cancelled", created="2026-09-11T11:00:00Z"), run("failure"),
                                         run("success", path=CC)]), "deny"),
        # another workflow's green run does not vouch for CI
        ("gh pr merge 72", Stub(pr_runs=[run("success", path=".github/workflows/other.yml")]), "deny"),
        ("gh api repos/acme/app/pulls/72/merge --method PUT --input m.json", Stub(pr_runs=red), "deny"),
        ("gh api repos/acme/app/pulls/72/merge -X PUT", Stub(pr_runs=green), None),
        ("gh api repos/acme/app/pulls/72", Stub(pr_runs=red), None),              # a read, not a merge
        ("KIT_CI_RED_APPROVED=1 gh pr merge 72", Stub(pr_runs=red), None),          # user-authorised
        ("git push origin main", Stub(main_runs=red), "deny"),
        ("git push origin HEAD:main", Stub(main_runs=red), "deny"),
        ("git push -f origin +feature:refs/heads/main", Stub(main_runs=red), "deny"),
        ("git push", Stub(main_runs=red, branch="main"), "deny"),
        ("git push origin", Stub(main_runs=red, branch="main"), "deny"),
        ("git push --all origin", Stub(main_runs=red), "deny"),
        ("git push", Stub(main_runs=red, branch="feature"), None),
        ("git push -u origin feature", Stub(main_runs=red), None),
        ("git push origin main", Stub(main_runs=green), "ask"),                   # land.sh does the push
        ("git push origin main", Stub(main_runs=[run(None, status="in_progress"), run("success")]), "ask"),
        ("git push origin main", Stub(main_runs=[run("cancelled", created="2026-09-11T11:00:00Z"), run("failure")]), "deny"),
        ("git push origin main", Stub(fail=True), "ask"),
        ("git -C /some/wt push origin main", Stub(main_runs=red), "deny"),
        ("cd x && git push origin main", Stub(main_runs=red), "deny"),
        ("git status && git log -1", Stub(main_runs=red), None),
        ("git push --tags origin", Stub(main_runs=red), None),
        ("cat <<'EOF'\ngit push origin main\nEOF", Stub(main_runs=red), None),     # documentation
        ("echo 'gh pr merge 72'", Stub(pr_runs=red), None),
    ]
    failures = 0
    for cmd, stub, expected in cases:
        got = verdict_for(cmd, lambda s=stub: s)
        decision = got[0] if got else None
        ok = decision == expected
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  expected {str(expected):5} got {str(decision):5}  {cmd!r}")

    # WHICH runs decide a push to main. The cases above stub main_runs(), so they cannot see the
    # query it sends; these stub `gh api` itself, with a fake that filters by `event=` and by the
    # workflow in the path as GitHub does. tests/test_ci_green_guard.py has the fuller set.
    def main_run(event, conclusion, created):
        return dict(run(conclusion, created=created), event=event)

    def fake_gh_api(runs):
        def fake(path):
            route, _, query = path.partition("?")
            params = dict(kv.split("=", 1) for kv in query.split("&") if "=" in kv)
            found = [r for r in runs if "event" not in params or r["event"] == params["event"]]
            if "/actions/workflows/" in route:
                found = [r for r in found if r["path"].endswith("/" + route.split("/actions/workflows/", 1)[1].split("/", 1)[0])]
            return {"workflow_runs": found}
        return fake

    early, late = "2026-09-11T10:00:00Z", "2026-09-11T11:00:00Z"
    population = [
        ("a green workflow_dispatch run newer than a red push does not clear it", "deny",
         [main_run("workflow_dispatch", "success", late), main_run("push", "failure", early)]),
        ("a red workflow_dispatch run newer than a green push never decides", "ask",
         [main_run("workflow_dispatch", "failure", late), main_run("push", "success", early)]),
        ("a red pull_request run newer than a green push never decides", "ask",
         [main_run("pull_request", "failure", late), main_run("push", "success", early)]),
        ("a red push, as before", "deny", [main_run("push", "failure", early)]),
    ]
    global gh_json
    real = gh_json
    for name, expected, runs in population:
        gh = GitHub.__new__(GitHub)
        gh.cwd, gh.repo = ".", DEFAULT_REPO
        gh_json = fake_gh_api(runs)
        try:
            got = verdict_for("git push origin main", lambda g=gh: g)
        finally:
            gh_json = real
        decision = got[0] if got else None
        ok = decision == expected
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  expected {str(expected):5} got {str(decision):5}  main runs: {name}")

    total = len(cases) + len(population)
    print(f"\n{total - failures}/{total} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # a Windows console code page cannot print every case
        sys.exit(selftest())
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
