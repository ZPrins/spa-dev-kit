#!/usr/bin/env python3
"""
What a provenance line is, and what a sign-off's provenance block is. One definition, shared.

WHY THIS EXISTS
---------------
When agents use the owner's `gh` login, every issue comment, PR body, PR review and issue an agent
writes comes back as the owner: same author, same `author_association: OWNER`. Any control built on
"the owner decided" -- a linked sign-off for a user-visible change, a baseline only the owner may
raise, a go-ahead label -- can no longer tell an owner-dictated decision from an agent-authored one.

A human-typed sign-off carries no marker. An agent-typed one carries no marker either. ABSENCE IS
INDISTINGUISHABLE FROM ABSENCE, so there is nothing for a reader -- or a check -- to catch. Nothing
fails, nothing is flagged, and the control degrades to *an agent approved its own work* while still
looking exactly like the thing it was meant to be evidence of.

You cannot detect that a comment was agent-posted. You CAN require every comment to state its own
provenance, human or agent. Absence then fails, where before absence was invisible.

WHO USES THIS MODULE
--------------------
  gh-provenance-guard.py   refuses a `gh` write whose body carries no provenance line
  a CI check of your own   `signoff_verdict(body)` judges a comment offered as an owner sign-off

Import from here rather than keeping a copy, because two copies of a regex are two rules.

WHAT THIS DOES NOT BUY
----------------------
It does not prove a human dictated anything. An agent can write a false provenance line as easily as
a true one, and this cannot tell. What it buys is that silence becomes impossible: every sign-off
carries an explicit, auditable claim about who decided, so a reader always knows what is being
asserted. A false line is then a lie on the record -- legible, attributable and reviewable after the
fact -- rather than ambiguity, where nothing was ever claimed and nothing can be checked.

Self-test (no network):
  python3 provenance.py --selftest
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit_config import load as load_config  # noqa: E402

# The owner's GitHub login, when configured, counts as "the owner" in an owner author claim.
_LOGIN = load_config()["owner_login"].strip()
_OWNER = r"the\s+owner|me[,\s]+the\s+owner" + (f"|{re.escape(_LOGIN)}" if _LOGIN else "")

# ---------------------------------------------------------------------------------------------
# The rule
#
# An AUTHOR CLAIM says who typed the text. Two kinds, and the kind matters:
#
#   "agent"  names the session, so the text is attributable to a transcript that can be read back.
#            A bare "Generated with Claude Code" is deliberately NOT enough: it names no session, so
#            it restores exactly the ambiguity this exists to remove.
#   "owner"  claims the owner typed it themselves. That claim also settles whose decision it is, so
#            an owner-authored line needs nothing further.
#
# A DECISION CLAIM says whose decision the text records. Only an agent-authored sign-off needs one:
# the agent is the transcriber, and the claim is what distinguishes "the owner chose this" from
# "I decided this". It is not required of an ordinary `gh` write, which records no decision.
# ---------------------------------------------------------------------------------------------

# The session token must be quoted, or carry a hyphen or a digit -- the shape session names have
# (`app-c7`, `app-de`, `app-29`). Without that, "the claude code session log is long" is an author
# claim, and prose about sessions is exactly what this repo's documentation is full of.
AGENT_AUTHOR = re.compile(
    r"\b(?:claude\s+code|agent|ai)\s+session\s+"
    r"(?:[`'\"‘“][^`'\"’”\s]+"
    r"|(?=[\w.\-]*[-\d])[A-Za-z0-9][\w.\-]*)",
    re.I,
)

OWNER_AUTHOR = re.compile(
    r"\b(?:hand[-\s]?)?(?:typed|written|authored|composed|entered|dictated)\s+"
    r"(?:directly\s+|personally\s+|in\s+person\s+|here\s+)?by\s+"
    rf"(?:{_OWNER})\b"
    r"|\bthe\s+owner[’']?s\s+own\s+words\b"
    r"|\bthe\s+owner\s+typed\s+this\b",
    re.I,
)

DECISION_CLAIM = re.compile(
    r"\bthe\s+decision\s+is\s+the\s+owner[’']?s\b"
    r"|\bon\s+the\s+owner[’']?s\s+(?:explicit\s+|direct\s+|own\s+)?(?:instruction|direction|decision)\b"
    r"|\bthe\s+owner\s+(?:decided|chose|approved|directed|instructed|signed\s+off)\b"
    r"|\bdictated\s+by\s+the\s+owner\b",
    re.I,
)

# What the gates print when they refuse. Copy-pasteable, because a refusal that does not say exactly
# what to write is a puzzle, and a puzzle gets routed around.
TEMPLATE_AGENT = (
    "Written by Claude Code session `<session>` (e.g. `app-de`)."
)
TEMPLATE_SIGNOFF = (
    "Posted by Claude Code session `<session>` on the owner's explicit instruction, after presenting "
    "the options above. The decision is the owner's; the transcription is mine."
)
TEMPLATE_OWNER = (
    "Typed by the owner."
)

ACCEPTED_FORMS = (
    "A provenance line is ONE line that says who typed the text:\n"
    f"  agent  {TEMPLATE_AGENT}\n"
    f"  owner  {TEMPLATE_OWNER}\n"
    "A sign-off needs a provenance BLOCK -- one paragraph carrying the author claim and, when the\n"
    "author is an agent, whose decision it records:\n"
    f"  {TEMPLATE_SIGNOFF}"
)


# A sign-off is judged more strictly than a `gh` command line, because the inputs differ. The hook
# searches a whole shell command, where the body is embedded mid-line and nothing can be anchored.
# A sign-off is a markdown comment, where a provenance statement is a STATEMENT: it opens its own
# line. Without that anchor, prose that merely QUOTES the template satisfies the check -- "the cost
# is one line (`Typed by the owner.`)" passed before this was added, which is a gate that cannot
# fail on the thing it is for.
OPENER = re.compile(
    r"^\s*(?:>\s*)*"                                    # blockquote
    r"(?:[*\-–—•]\s+)*"                                 # list bullet — needs the space, or `**Prov` is eaten
    r"(?:[*_]{1,2}\s*)?"                                # opening emphasis
    r"(?:provenance\b\s*[:–—-]?\s*(?:[*_]{1,2})?\s*)?"  # an optional `**Provenance:**` label
    r"(?:hand[-\s]?)?"
    r"(?:posted|written|typed|authored|composed|transcribed|filed|entered|dictated|recorded|published|sent)\b",
    re.I,
)


def author_claim(text: str) -> str | None:
    """'agent', 'owner' or None, searched anywhere in `text`.

    Agent first: naming a session is the more specific claim, and "posted by Claude Code session
    `app-de` ... approved by the owner" is agent-authored however it reads to `by the owner`.
    """
    if AGENT_AUTHOR.search(text):
        return "agent"
    if OWNER_AUTHOR.search(text):
        return "owner"
    return None


def block_author_claim(para: str) -> str | None:
    """'agent', 'owner' or None for a paragraph offered as a provenance statement.

    The paragraph must OPEN with an authorship verb, and carry the identity somewhere in it -- the
    identity may have wrapped onto the next line, which a per-line rule would miss.
    """
    first = para.split("\n", 1)[0]
    return author_claim(para) if OPENER.match(first) else None


def paragraphs(body: str) -> list[str]:
    """Blank-line separated blocks, which is what 'a provenance block' means."""
    out, current = [], []
    for line in body.replace("\r\n", "\n").split("\n"):
        if line.strip():
            current.append(line)
        elif current:
            out.append("\n".join(current))
            current = []
    if current:
        out.append("\n".join(current))
    return out


def provenance_line(body: str | None) -> str | None:
    """The first line of `body` carrying an author claim, or None.

    Per LINE, not per body: an author claim in the opening paragraph and a decision claim nine
    paragraphs later is not one statement, and reading them as one is how a check starts passing
    things nobody wrote.
    """
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        if author_claim(line):
            return line.strip()
    return None


def has_provenance_line(body: str | None) -> bool:
    """Does this text name its author at all? The tier-1 question.

    Falls back to the paragraph when no single line carries the claim, so that a statement wrapped
    across two lines still counts. Tier 1 must never be STRICTER than the sign-off rule below, or
    the hook refuses text the CI check would accept.
    """
    if provenance_line(body) is not None:
        return True
    return any(author_claim(p) for p in paragraphs(body or ""))


def provenance_block(body: str | None) -> str | None:
    """The first paragraph that is a complete provenance block, or None.

    Complete means: an author claim, plus -- when that author is an agent -- a claim about whose
    decision the text records. An owner author-claim needs no decision claim: if the owner typed it,
    the decision is already attributed.
    """
    for para in paragraphs(body or ""):
        kind = block_author_claim(para)
        if kind == "owner":
            return para.strip()
        if kind == "agent" and DECISION_CLAIM.search(para):
            return para.strip()
    return None


def signoff_verdict(body: str | None) -> tuple[bool, str]:
    """-> (ok, message) for a comment offered as an owner sign-off."""
    block = provenance_block(body)
    if block:
        kind = block_author_claim(block)
        return True, f"provenance block present ({kind}-authored): {block.splitlines()[0].strip()[:160]}"
    if any(block_author_claim(p) == "agent" for p in paragraphs(body or "")):
        return False, (
            "the sign-off names its author but not whose decision it records. An agent is the "
            "transcriber; the claim that distinguishes 'the owner chose this' from 'I decided this' "
            "is missing."
        )
    if has_provenance_line(body):
        return False, (
            "a provenance claim appears in the text, but not as a statement of its own: a provenance "
            "block OPENS its own line (\"Posted by ...\", \"Typed by ...\"), so that prose quoting "
            "the wording cannot satisfy the check by accident."
        )
    return False, "the sign-off carries no provenance line, so it asserts nothing about who decided."


# ---------------------------------------------------------------------------------------------
# Self-test: `python3 provenance.py --selftest`
# ---------------------------------------------------------------------------------------------

# The shape of the real comment this rule was written about -- an owner decision an agent posted,
# which could be reconciled only because the session volunteered a provenance line. If the canonical
# example stops passing, the rule is wrong, not the example. It DID stop passing once: the first
# anchored OPENER did not allow the `**Provenance:**` label it actually opens with.
REAL_SIGNOFF = (
    "Owner's decision on option B, recorded below.\n"
    "\n"
    "**Provenance:** posted by Claude Code session `app-c7` on the owner's explicit instruction, after\n"
    "presenting the options above. The decision is the owner's; the transcription is mine.\n"
)


def selftest() -> int:
    cases = [
        # (name, text, expected author kind, expected line?, expected block?)
        ("the comment this rule was written about", REAL_SIGNOFF, "agent", True, True),
        ("owner typed it themselves", "Option B.\n\nTyped by the owner.", "owner", True, True),
        ("owner's own words, opening its line", "Do B.\n\nWritten in the owner's own words.", "owner", True, True),
        # The anchoring rule, and why it is here: without it, prose that merely QUOTES the wording
        # satisfies the check. This exact text passed before OPENER was added.
        ("prose quoting the template is not a sign-off",
         "The cost is one line (`Typed by the owner.`), and only on a VISIBLE sign-off.", "owner", True, False),
        ("a claim that does not open its line", "Do B. These are the owner's own words.", "owner", True, False),
        ("the `**Provenance:**` label form, bold on both sides",
         "ok\n\n**Provenance:** typed by the owner.", "owner", True, True),
        ("a bulleted provenance statement", "ok\n\n- Written by Claude Code session `app-de`.", "agent", True, False),
        ("a quoted provenance statement", "ok\n\n> Typed by the owner.", "owner", True, True),
        ("a wrapped provenance statement still counts",
         "ok\n\nPosted by Claude Code\nsession `app-de` on the owner's instruction.", "agent", True, True),
        ("hand-typed by the owner", "Approved.\n\nHand typed by the owner.", "owner", True, True),
        ("agent line, no decision claim", "Looks fine.\n\nWritten by Claude Code session `app-de`.", "agent", True, False),
        ("agent line plus decision claim, same paragraph", "B it is.\n\nTranscribed by Claude Code session `app-de`; the owner chose option B.", "agent", True, True),
        ("agent and decision in DIFFERENT paragraphs is not a block",
         "Written by Claude Code session `app-de`.\n\nSeparately: the owner decided this months ago.", "agent", True, False),
        ("bare Claude Code footer names no session", "Body.\n\n\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)", None, False, False),
        ("prose about sessions is not a claim", "The claude code session log is long.", None, False, False),
        ("unquoted session name still counts", "ok\n\nWritten by Claude Code session app-de.", "agent", True, False),
        ("nothing at all", "Approved, go ahead.", None, False, False),
        ("empty", "", None, False, False),
        ("null", None, None, False, False),
        ("agent session spelling", "ok\n\nPosted by agent session app-29 on the owner's instruction.", "agent", True, True),
        ("CRLF body", "ok\r\n\r\nTyped by the owner.\r\n", "owner", True, True),
        ("curly apostrophe in the decision claim",
         "ok\n\nPosted by Claude Code session `app-de`. The decision is the owner’s; the transcription is mine.", "agent", True, True),
        ("mention of the owner without an author claim", "The owner decided this.", None, False, False),
    ]
    failures = 0
    for name, text, kind_expected, line_expected, block_expected in cases:
        prov = has_provenance_line(text)
        block = provenance_block(text)
        kind = author_claim(text or "")
        ok = (kind == kind_expected and prov == line_expected and bool(block) == block_expected)
        # signoff_verdict must agree with provenance_block, always.
        verdict_ok, _ = signoff_verdict(text)
        ok = ok and verdict_ok == block_expected
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  author={str(kind):5} prov={prov!s:5} block={bool(block)!s:5}  {name}")
    print(f"\n{len(cases) - failures}/{len(cases)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # a Windows console code page cannot print every case
        sys.exit(selftest())
    print(__doc__.strip())
    print()
    print(ACCEPTED_FORMS)
