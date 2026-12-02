#!/usr/bin/env python3
"""
PreToolUse hook (Bash): nothing an agent publishes through `gh` is anonymous.

WHY THIS EXISTS
---------------
When agents use the owner's `gh` login, every issue comment, PR body, PR review and issue an agent
writes comes back as the owner -- exactly what the owner's own writing looks like.

Controls built on "the owner decided" (a linked sign-off for a user-visible change, a baseline only
the owner may raise, a go-ahead label) then cannot tell an owner-dictated decision from an
agent-authored one.

It is silent rather than loud because a human-typed sign-off carries no marker and an agent-typed one
carries no marker either: ABSENCE IS INDISTINGUISHABLE FROM ABSENCE. Nothing fails, nothing is
flagged, and the control degrades to *an agent approved its own work* while still looking exactly
like the evidence it was meant to be.

Where this was written, a real owner decision typed by an agent session could be reconciled ONLY
because that session volunteered a provenance line. Nothing required it. The control worked by the
good manners of one session, which is not a control. This is the control.

BLANKET, NOT SELECTIVE
----------------------
It applies to every covered `gh` write, not only the ones that look like sign-offs. Classifying "is
this comment recording a decision" is the fragile part, and the part an agent gets wrong under
pressure. A blanket rule has no judgement call in it and costs one line.

WHAT IS COVERED
---------------
    gh issue comment / gh pr comment          always (they always author a body)
    gh issue create  / gh pr create           always, unless --web (a human submits that form)
    gh issue edit    / gh pr edit             only when --body / --body-file is present
    gh pr review                              always (an approval with no body is still an approval)
    gh issue close   / gh pr close            only when --comment is present
    gh issue reopen  / gh pr reopen           only when --comment is present
    gh api  POST/PATCH/PUT to an issue, pull, comment or review endpoint

The less obvious ones are the same write under another spelling, and a gate with a one-flag bypass
teaches that gates are decorative -- the same reason `ci-green-guard.py` covers
`gh api .../pulls/N/merge` beside `gh pr merge`.

AND ONE THING THAT IS REFUSED OUTRIGHT
--------------------------------------
Applying the go-ahead label (`gated_label` in `.claude/dev-kit.json`, default `ready-for-agent`) with
`--add-label`, `--label`, or the REST equivalent. It is the signal that work may start, so an agent
applying it to its own next package is the same self-authorisation in another form; and a label has
nowhere to put a provenance line, so there is nothing to require and refusal is the only move.
Removing the label is untouched -- withdrawing a go-ahead authorises nothing.

KNOWN GAPS, stated rather than papered over
-------------------------------------------
  * `gh api graphql` mutations (`addComment`, `createIssue`, ...) are not matched. Covering them means
    parsing a query string for mutation names.
  * A write run by a script, `xargs` or anything else `shell_parse` does not re-parse is not matched.
    A write inside a backtick or double-quoted `$(...)` substitution, `bash -c`, `sh -c` or `eval` IS
    matched; its body is read like any other, so a `--body-file $S/x.md` that names a shell variable
    cannot be read and is refused.
  * `--web` with a `--body` prefills a browser form. It is allowed, because a human still submits
    that form -- but the body it carries was written by the agent.
  * A write issued by `curl` with a token, or by an MCP server, does not pass through this hook.
  * A provenance line can be false. This does not prove a human dictated anything. It makes silence
    impossible, so a false line is a lie on the record -- legible, attributable and reviewable --
    instead of ambiguity, where nothing was ever claimed.

HOW THE BODY IS FOUND
---------------------
Only the text THIS command will publish: the value of `--body`, the contents of `--body-file` (or of
the heredoc it names on stdin), `gh api`'s `body=` field, and `--body "$(cat file)"`. Scoped to the
one segment, because anything wider launders -- `gh pr comment 500 --body '<line>' && gh pr comment
501 --body 'lgtm'` would otherwise pass, one signed comment vouching for an unsigned one beside it.

No body found is a refusal, not a pass: `gh issue comment 498` opens an editor and `gh pr create
--fill` takes the body from commit messages, and neither can be checked before it is published.

FALSE-POSITIVE SAFETY
---------------------
Only a segment whose first token is `gh` is considered, and heredoc bodies are stripped before
segments are found, so `cat > doc.md <<'EOF' ... EOF` quoting `gh issue comment ...` is not read as
issuing it. The heredoc text is then handed back as candidate body content for the segment that did
issue one. Parsing lives in `shell_parse.py`, shared with the other guards and quote-aware, so
`--body 'A&B thing'` and a backticked session name are not split mid-body, and
`git commit -m "fix; gh issue comment 5 --body x"` is not read as a comment nobody posted.

ESCAPE HATCH
------------
A one-shot env prefix, and ONLY the user may authorise it, in their own message:
    KIT_PROVENANCE_APPROVED=1 gh issue comment 498 --body "..."
Never set it on your own initiative, and never to get past a refusal. On this guard in particular,
adding it yourself IS the self-authorisation the gate exists to prevent.

Self-test (no network, no `gh`):
    python3 gh-provenance-guard.py --selftest
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shell_parse import (
    exe_name, read_payload, shell_command,   # noqa: E402
    flag_value, has_flag, heredoc_tags, segments as shell_segments, strip_heredocs,
)


from kit_config import load as load_config  # noqa: E402

_CONFIG = load_config()
try:
    from provenance import ACCEPTED_FORMS, TEMPLATE_AGENT, TEMPLATE_SIGNOFF, has_provenance_line
except Exception:  # pragma: no cover - reported as `ask`, never as a silent pass
    ACCEPTED_FORMS = TEMPLATE_AGENT = TEMPLATE_SIGNOFF = ""
    has_provenance_line = None

OVERRIDE = "KIT_PROVENANCE_APPROVED"
DOC = "a gh write by an agent is indistinguishable from the owner's own"

# subcommand -> whether a body is always authored, or only when a body flag is present
ALWAYS = "always"
WITH_BODY_FLAG = "with-body-flag"
COVERED = {
    ("issue", "comment"): ALWAYS,
    ("pr", "comment"): ALWAYS,
    ("issue", "create"): ALWAYS,
    ("pr", "create"): ALWAYS,
    ("issue", "edit"): WITH_BODY_FLAG,
    ("pr", "edit"): WITH_BODY_FLAG,
    # ALWAYS, not WITH_BODY_FLAG: `gh pr review 500 --approve` with no body authors no
    # text but records an OWNER *approval*, which is the purest form of the thing this
    # guard exists for. It has somewhere to put the claim -- `--body` -- so the rule is
    # "you must", not "there is nowhere".
    ("pr", "review"): ALWAYS,
    # `gh issue close <n> --comment "..."` publishes a comment like any other, and
    # docs/agents/issue-tracker.md recommends exactly that spelling.
    ("issue", "close"): WITH_BODY_FLAG,
    ("pr", "close"): WITH_BODY_FLAG,
    ("issue", "reopen"): WITH_BODY_FLAG,
    ("pr", "reopen"): WITH_BODY_FLAG,
}

BODY_FLAGS = {"--body", "-b", "--comment", "-c"}
BODY_FILE_FLAGS = {"--body-file", "-F"}

# The go-ahead label (`gated_label` in the project's config; empty gates nothing). An agent may not
# apply it. It is the signal that a package may be worked, so an agent applying it to its own next package is
# the same self-authorisation in another form -- and unlike a comment body, a label has nowhere to
# put a provenance line, so there is nothing to require and refusal is the only move. REMOVING it is
# untouched: withdrawing a go-ahead authorises nothing.
GATED_LABEL = _CONFIG["gated_label"].strip().lower()
LABEL_ADD_FLAGS = {"--add-label", "--label", "-l"}
# ...but only on a write. `gh issue list -l ready-for-agent` is a read and must stay allowed.
LABEL_WRITE_SUBCOMMANDS = {("issue", "create"), ("pr", "create"), ("issue", "edit"), ("pr", "edit")}
# `gh api` writes that author an issue/PR/comment/review body.
API_WRITE_METHODS = {"POST", "PATCH", "PUT"}
API_FIELD_FLAGS = {"-f", "-F", "--field", "--raw-field", "--input"}
API_TARGET = re.compile(r"/(?:issues|pulls)(?:/|$)|/(?:comments|reviews)(?:/|$)", re.I)


def subcommand(toks: list[str]) -> tuple[str, str]:
    """(noun, verb) for `gh [flags] <noun> <verb> …`.

    Anchored on the noun rather than on position, so a flag VALUE cannot be read as the subcommand:
    `gh pr comment 500 --body issue` has `issue` among its non-flag words, and taking words[0:2]
    positionally is only right until something like that comes along.
    """
    words = [t for t in toks[1:] if not t.startswith("-")]
    for i, w in enumerate(words):
        if w in ("issue", "pr", "api"):
            return w, (words[i + 1] if i + 1 < len(words) else "")
    return "", ""


def covered(toks: list[str]) -> tuple[str, bool] | None:
    """-> (what to call this write, whether a body flag was present), or None when not covered."""
    noun, verb = subcommand(toks)
    if (noun, verb) in COVERED:
        kind = COVERED[(noun, verb)]
        body_flag = has_flag(toks, BODY_FLAGS | BODY_FILE_FLAGS)
        if kind == WITH_BODY_FLAG and not body_flag:
            return None            # `gh pr edit 5 --add-label x` authors no body
        if "--web" in toks:
            return None            # opens a prefilled form a human submits
        return f"gh {noun} {verb}", body_flag
    if noun == "api":
        method = (flag_value(toks, {"-X", "--method"}) or "").upper()
        implied = has_flag(toks, API_FIELD_FLAGS)
        if method not in API_WRITE_METHODS and not (implied and not method):
            return None
        path = next((t for t in toks[2:] if not t.startswith("-") and "/" in t), "")
        if not API_TARGET.search(path):
            return None
        return f"gh api {path}", True
    return None


def applies_gated_label(toks: list[str]) -> str | None:
    """The spelling used to apply `ready-for-agent`, or None.

    A label flag takes a comma-separated list, and `--add-label a,ready-for-agent` is the same act as
    `--add-label ready-for-agent`.
    """
    if not GATED_LABEL:
        return None
    noun, verb = subcommand(toks)
    if (noun, verb) in LABEL_WRITE_SUBCOMMANDS:
        for i, t in enumerate(toks):
            name, value = (t.split("=", 1) + [None])[:2] if "=" in t else (t, None)
            if name not in LABEL_ADD_FLAGS:
                continue
            if value is None:
                value = toks[i + 1] if i + 1 < len(toks) else ""
            if GATED_LABEL in [v.strip().lower() for v in (value or "").split(",")]:
                return f"{name} {value}"
        return None
    if noun == "api":
        method = (flag_value(toks, {"-X", "--method"}) or "").upper()
        implied = has_flag(toks, API_FIELD_FLAGS)
        path = next((t for t in toks[2:] if not t.startswith("-") and "/" in t), "")
        if (method in API_WRITE_METHODS or (implied and not method)) and "/labels" in path:
            if any(GATED_LABEL in t.lower() for t in toks):
                return f"gh api {path}"
    return None


CAT_SUBST = re.compile(r"\$\(\s*cat\s+([^\s)]+)\s*\)")


def read_file(path: str, cwd: str, missing: list[str]) -> str:
    """The file's text, or "" with the path recorded in `missing`.

    Recorded rather than swallowed because "I could not read the body" and "the body has no
    provenance line" are different refusals, and saying the second when the first is true sends the
    reader looking for a line that is already there. Observed live: writing the body file and posting
    it in ONE Bash command refuses, because at PreToolUse time the heredoc has not run and the file
    does not exist yet.
    """
    try:
        f = Path(path)
        if not f.is_absolute():
            f = Path(cwd or ".") / f
        return f.read_text(encoding="utf-8", errors="replace")
    except Exception:
        missing.append(path)
        return ""


def published_text(toks: list[str], heredocs: list[tuple[str, str]], cwd: str) -> tuple[str, list[str]]:
    """Only the text THIS segment will publish.

    Scoped to the segment, and within it to the body flags, because anything wider launders. Handing
    every segment the whole command text means
        gh pr comment 500 --body '<line>' && gh pr comment 501 --body 'lgtm'
    passes -- one signed comment vouching for an unsigned one beside it -- and so does
        echo '<line>' && gh pr comment 500 --body 'lgtm'
    where the line is never published at all. Both were allowed before this was scoped, and both are
    the shape an agent reaches for under pressure.

    Nothing found means nothing to check, which is a refusal: `gh issue comment 498` with no body
    opens an editor, and `gh pr create --fill` takes the body from commit messages.
    """
    noun, _ = subcommand(toks)
    parts: list[str] = []
    missing: list[str] = []
    stdin = False

    if noun == "api":
        for t in toks:                                  # -f body=… / -F body=@file
            if t.startswith("body="):
                v = t[5:]
                parts.append(read_file(v[1:], cwd, missing) if v.startswith("@") else v)
        source = flag_value(toks, {"--input"})
    else:
        value = flag_value(toks, BODY_FLAGS)
        if value is not None:
            m = CAT_SUBST.search(value)                 # --body "$(cat draft.md)" is common here
            parts.append(read_file(m.group(1), cwd, missing) if m else value)
        source = flag_value(toks, BODY_FILE_FLAGS)

    if source == "-":
        stdin = True
    elif source:
        parts.append(read_file(source, cwd, missing))

    if stdin:
        tags = heredoc_tags(toks)
        parts.extend(body for tag, body in heredocs if tag in tags)
    return "\n".join(parts), missing


def verdict_for(cmd: str, cwd: str = ".") -> tuple[str, str] | None:
    """-> (decision, reason) or None to allow."""
    code, heredocs = strip_heredocs(cmd)
    for toks, approved in shell_segments(code, lambda exe: exe == "gh", f"{OVERRIDE}=1"):
        if approved:
            continue               # the user authorised this one command in their own message
        label = applies_gated_label(toks)
        if label:
            return ("deny", (
                f"`{label}` applies the `{GATED_LABEL}` go-ahead label.\n\n"
                "That label is the owner's signal that a package may be worked. An agent applying it "
                "— to its own next package most of all — is self-authorisation, and a label has "
                "nowhere to carry a provenance line, so unlike a comment there is nothing to "
                "require and nothing a reader could later check.\n\n"
                "Ask the owner to apply it. Removing the label is not refused."
            ))
        match = covered(toks)
        if not match:
            continue
        what, _ = match
        if has_provenance_line is None:
            return ("ask", "The provenance guard could not load provenance.py, so "
                           f"`{what}` could not be checked. It is not known to carry a provenance line.")
        text, missing = published_text(toks, heredocs, cwd)
        if has_provenance_line(text):
            continue
        if missing:
            return ("deny", (
                f"`{what}` names a body file that could not be read: {', '.join(missing)}\n\n"
                "So it cannot be checked for a provenance line, and an unchecked body is not an "
                "allowed one. If the file is written by THIS same command (a heredoc, say), it does "
                "not exist yet when this guard runs — write it in one command and post it in the "
                "next, and the guard will read it."
            ))
        return ("deny", (
            f"`{what}` carries no provenance line.\n\n"
            "`gh` here is authenticated as the owner, so this comes back with the owner as author, "
            "`author_association: OWNER` — indistinguishable from the owner's own writing. Every "
            "control built on \"the owner decided\" reads it as the owner.\n\n"
            f"{ACCEPTED_FORMS}\n\n"
            "Add one line to the body. If this records a decision the owner made, say so and say "
            "that the transcription is yours:\n"
            f"    {TEMPLATE_SIGNOFF}\n"
            "If it records nothing of the sort, naming yourself is enough:\n"
            f"    {TEMPLATE_AGENT}"
        ))
    return None


def main() -> int:
    payload = read_payload()
    cmd = shell_command(payload)       # "" unless a shell tool (Bash, or PowerShell on Windows) is about to run
    if not cmd or not re.search(r"\bgh\b", cmd):
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    try:
        verdict = verdict_for(cmd, cwd)
    except Exception as e:
        # Only a covered write reaches code that can throw, so a crash here is a write whose
        # provenance is unknown: ask, never wave it through.
        verdict = ("ask", f"The provenance guard failed while checking this command "
                          f"({type(e).__name__}: {e}), so it is not known to carry a provenance line.")
    if not verdict:
        return 0
    decision, reason = verdict
    tail = f"{reason}\n\nWhy: {DOC}. "
    if decision == "deny":
        tail += ("Do not route around this by switching tool. Add the line and run the command "
                 f"again. The `{OVERRIDE}=1` prefix is the user's to authorise in their own message "
                 "— adding it yourself is the self-authorisation this gate exists to prevent.")
    else:
        tail += "Say what you were about to publish and that its provenance could not be checked."
    json.dump({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": ("Refused: " if decision == "deny" else "Needs your approval: ") + tail,
    }}, sys.stdout)
    return 0


# ---------------------------------------------------------------------------------------------
# Self-test: `python3 gh-provenance-guard.py --selftest`
#
# A guard that has never been watched refusing a planted violation is the exact failure mode these
# gates exist to catch. Every rule above appears here, red and green.
# ---------------------------------------------------------------------------------------------

LINE = "Written by Claude Code session `app-de`."
SIGNOFF = ("Posted by Claude Code session `app-de` on the owner's explicit instruction. "
           "The decision is the owner's; the transcription is mine.")


def selftest() -> int:
    import tempfile

    tmp = tempfile.mkdtemp(prefix="gh-prov-selftest-")
    # Forward slashes: these paths are typed into shell commands below, where a Windows backslash is an escape.
    with_line = os.path.join(tmp, "with-line.md").replace("\\", "/")
    without = os.path.join(tmp, "without.md").replace("\\", "/")
    Path(with_line).write_text(f"Decision recorded.\n\n{SIGNOFF}\n", encoding="utf-8")
    Path(without).write_text("Decision recorded.\n", encoding="utf-8")

    cases = [
        # --- refused: a covered write with no provenance line anywhere -------------------------
        ("gh issue comment 498 --body 'Approved, go ahead.'", "deny"),
        ("gh pr comment 500 --body 'lgtm'", "deny"),
        ('gh issue create --title "T" --body "B"', "deny"),
        ('gh pr create --title "T" --body "B"', "deny"),
        ("gh pr create --fill", "deny"),                       # body derived from commits
        ("gh issue comment 498", "deny"),                      # editor would author it
        ("gh pr edit 500 --body 'new body'", "deny"),
        ("gh issue edit 498 --body 'new body'", "deny"),
        ("gh pr review 500 --approve --body 'ship it'", "deny"),
        ("gh issue close 498 --comment 'done'", "deny"),           # publishes a comment like any other
        ("gh pr close 500 -c 'superseded'", "deny"),
        (f"gh pr comment 500 --body-file {without}", "deny"),
        # A body file that does not exist yet cannot be checked, and unchecked is not allowed.
        # Observed live: writing the file and posting it in ONE command refuses, because at
        # PreToolUse time the heredoc that writes it has not run.
        ("gh pr comment 500 --body-file /nonexistent/body.md", "deny"),
        ("gh api repos/acme/app/issues/498/comments -f body=ok", "deny"),
        ("gh api repos/acme/app/pulls/500/reviews -X POST -f body=ok -f event=APPROVE", "deny"),
        ("gh api repos/acme/app/issues/comments/123 -X PATCH -f body=ok", "deny"),
        ("gh pr comment 500 --body-file -", "deny"),           # stdin, nothing readable, no line
        # the bare Claude Code footer names no session, so it is not a provenance line
        ("gh pr create --title T --body 'x\n\n\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)'", "deny"),

        # --- allowed: the line is there ---------------------------------------------------------
        (f"gh issue comment 498 --body 'Approved.\n\n{SIGNOFF}'", None),
        (f"gh pr comment 500 --body '{LINE}'", None),
        (f'gh pr create --title "T" --body "B\n\n{LINE}"', None),
        (f"gh pr comment 500 --body-file {with_line}", None),
        # a flag VALUE that spells a subcommand must not shift which subcommand this is
        ("gh pr comment 500 --body issue", "deny"),
        (f"gh pr comment 500 --body 'issue. {LINE}'", None),
        (f"gh issue close 498 --comment 'done. {LINE}'", None),
        (f"gh api repos/acme/app/issues/498/comments -f body='ok. {LINE}'", None),
        (f"gh pr comment 500 --body-file - <<'EOF'\nDecision.\n\n{SIGNOFF}\nEOF", None),
        ("gh pr comment 500 --body-file - <<'EOF'\nDecision, unsigned.\nEOF", "deny"),

        # --- refused: the go-ahead label -------------------------------------------------------
        ("gh issue edit 498 --add-label ready-for-agent", "deny"),
        ("gh pr edit 500 --add-label ready-for-agent", "deny"),
        ("gh issue edit 498 --add-label bug,ready-for-agent", "deny"),
        ("gh issue edit 498 --add-label=ready-for-agent", "deny"),
        ("gh issue edit 498 --add-label Ready-For-Agent", "deny"),   # gh matches labels case-insensitively
        (f"gh issue create --title T --label ready-for-agent --body 'B\n\n{LINE}'", "deny"),
        ("gh api repos/acme/app/issues/498/labels -f labels[]=ready-for-agent", "deny"),
        # ...and the ways it is NOT refused
        ("gh issue edit 498 --remove-label ready-for-agent", None),   # withdrawing authorises nothing
        ("gh issue list -l ready-for-agent", None),                   # a read
        ("gh issue view 498 --json labels", None),
        ("gh issue edit 498 --add-label bug", None),                  # another label
        ("KIT_PROVENANCE_APPROVED=1 gh issue edit 498 --add-label ready-for-agent", None),

        # --- allowed: not a covered write -------------------------------------------------------
        ("gh issue close 498", None),                          # no comment authored
        ("gh issue view 498 --json body", None),
        ("gh pr list --state open", None),
        ("gh pr merge 500 --squash", None),                    # ci-green-guard's rule, not this one
        ("gh issue create --web", None),
        ("gh pr create --web --title T", None),
        ("gh api repos/acme/app/issues/498 --jq .body", None),          # a read
        ("gh api repos/acme/app/issues/498/comments --paginate", None),  # a read
        ("gh api rate_limit -X POST -f a=b", None),            # a write, but not to a body
        ("gh api repos/acme/app/labels -X POST -f name=x", None),        # not an issue body
        ("gh auth status", None),

        # --- allowed: documentation that merely quotes a covered write --------------------------
        ("cat > doc.md <<'EOF'\nRun: gh issue comment 5 --body 'hi'\nEOF", None),
        ("echo \"gh pr comment 5 --body 'hi'\"", None),
        ("grep -rn 'gh issue comment' docs/", None),

        # --- laundering: one signed body must not vouch for an unsigned one beside it ------------
        (f"gh pr comment 500 --body 'ok. {LINE}' && gh pr comment 501 --body 'lgtm'", "deny"),
        (f"echo '{LINE}' && gh pr comment 500 --body 'lgtm'", "deny"),   # never published
        (f"gh pr comment 500 --body-file {with_line} && gh pr comment 501 --body 'lgtm'", "deny"),
        ("gh pr comment 500 --body 'ok'\ngh pr comment 501 --body 'lgtm'", "deny"),   # second line

        # --- a bodyless approving review records an OWNER approval, which is the purest case ------
        ("gh pr review 500 --approve", "deny"),
        ("gh pr review 500 --request-changes --body 'no'", "deny"),
        (f"gh pr review 500 --approve --body 'ship it. {LINE}'", None),

        # --- separators that are operators, and the same characters that are not ------------------
        ("true & gh pr comment 500 --body 'lgtm'", "deny"),
        ("X=$(gh pr comment 500 --body 'lgtm')", "deny"),
        ("gh pr comment 5 --body 'A&B thing'", "deny"),            # `&` inside a body is not an operator
        (f"gh pr comment 5 --body 'A&B. {LINE}'", None),
        (f"gh pr comment 5 --body 'session {chr(96)}app-de{chr(96)} said no'", "deny"),  # backtick in a body
        ('git commit -m "fix thing; gh issue comment 5 --body x"', None),   # a `;` inside a quoted arg
        ("echo \"see <<NOTE\"\ngh pr comment 500 --body 'lgtm'", "deny"),  # fake heredoc hides nothing
        (f"gh pr comment 5 --body \"$(cat {with_line})\"", None),
        (f"gh pr comment 5 --body \"$(cat {without})\"", "deny"),

        # --- the user's one-shot authorisation --------------------------------------------------
        ("KIT_PROVENANCE_APPROVED=1 gh issue comment 498 --body 'Approved.'", None),

        # --- a covered write hidden behind another command still counts --------------------------
        ("cd /tmp && gh pr comment 500 --body 'lgtm'", "deny"),
        (f"cd /tmp && gh pr comment 500 --body '{LINE}'", None),
    ]
    failures = 0
    for cmd, expected in cases:
        got = verdict_for(cmd, cwd=tmp)
        decision = got[0] if got else None
        ok = decision == expected
        failures += not ok
        shown = cmd.replace("\n", "\\n")
        print(f"{'PASS' if ok else 'FAIL'}  expected {str(expected):5} got {str(decision):5}  {shown[:96]}")
    print(f"\n{len(cases) - failures}/{len(cases)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # a Windows console code page cannot print every case
        sys.exit(selftest())
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
