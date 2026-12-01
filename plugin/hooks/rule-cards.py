#!/usr/bin/env python3
"""
PreToolUse hook: hand the agent a short "rule card" when a tool call touches the area the card governs.

WHY THIS EXISTS
---------------
Measured across 180 real agent sessions: 10% ever opened one of the project's written engineering
contracts, and some contracts were never opened at all. A rule written inline in the always-loaded
instruction file reached more than half of them -- but that file costs its full length in every
session, whatever the task.

Rules land when they arrive without being chosen. Documents an agent must decide to open do not. So
the must-not-miss rules live as cards, and a card is injected only when a tool call actually touches
its area. A card costs nothing in a session that never goes near its subject.

WHAT A CARD IS
--------------
One Markdown file with a small header:

    ---
    name: ui-page
    paths: /pages/.*\\.(tsx|jsx|css)$
    commands: npm run (lint|typecheck)
    ---
    Contract 08 -- UI page design (this file is a route-level page):
    - ...

  name      unique; a project card replaces the kit's card of the same name.
  paths     optional regex, searched in the absolute path of the file an Edit / Write touches. Write
            it with `/`: a Windows path (C:\\repo\\src\\pages\\Orders.tsx) is matched as
            C:/repo/src/pages/Orders.tsx.
  commands  optional regex, searched in a Bash command.
  body      what the agent is told. A project card with an empty body switches that card off.

WHERE CARDS COME FROM
---------------------
  1. the kit's own cards, in `cards/` beside this plugin's `hooks/` folder;
  2. the project's, in `.claude/rule-cards/` at its root (`$CLAUDE_PROJECT_DIR`, or the nearest
     directory above the working directory that has one). Same name = the project's wins.

DESIGN RULES FOR CARDS
----------------------
- Short. A card that is longer than the document it points at has failed.
- Once per session per card, by a marker file keyed on the session id. Without this a card re-fires
  on every edit and becomes the noise it was meant to remove.
- Never block. This hook only adds context; it returns no permission decision.
- Fail silent. A broken card or a broken hook must never wedge a tool call, so every path exits 0.

    python3 rule-cards.py --list      the cards in force here, and where each came from
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

MARKER_DIR = os.path.join(tempfile.gettempdir(), "dev-kit-rule-cards")
KIT_CARDS = Path(__file__).resolve().parent.parent / "cards"
PROJECT_CARDS = Path(".claude") / "rule-cards"
HEADER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)


def parse_card(text: str) -> dict | None:
    """{'name', 'paths', 'commands', 'body'} for one card file, or None when it is not a card."""
    m = HEADER.match(text.replace("\r\n", "\n"))
    if not m:
        return None
    fields = {}
    for line in m.group(1).split("\n"):
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("name", "paths", "commands"):
            fields[key.strip()] = value.strip()
    if not fields.get("name"):
        return None
    card = {"name": fields["name"], "paths": None, "commands": None, "body": m.group(2).strip()}
    for key in ("paths", "commands"):
        if fields.get(key):
            try:
                card[key] = re.compile(fields[key])
            except re.error:
                return None        # a card whose pattern cannot compile is no card; --list shows the gap
    return card


def cards_in(folder: Path, source: str) -> list[dict]:
    found = []
    try:
        files = sorted(folder.glob("*.md"))
    except OSError:
        return found
    for f in files:
        try:
            card = parse_card(f.read_text(encoding="utf-8"))
        except OSError:
            card = None
        if card:
            card["source"] = f"{source}: {f.name}"
            found.append(card)
    return found


def project_cards_dir(cwd: str | None) -> Path | None:
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project and (Path(project) / PROJECT_CARDS).is_dir():
        return Path(project) / PROJECT_CARDS
    try:
        here = Path(cwd or os.getcwd()).resolve()
    except OSError:
        return None
    for folder in (here, *here.parents):
        if (folder / PROJECT_CARDS).is_dir():
            return folder / PROJECT_CARDS
    return None


def load_cards(cwd: str | None = None, kit_dir: Path = KIT_CARDS) -> list[dict]:
    """The kit's cards, with the project's laid over them by name. An empty body removes the card."""
    by_name = {c["name"]: c for c in cards_in(kit_dir, "kit")}
    project = project_cards_dir(cwd)
    if project:
        for c in cards_in(project, "project"):
            by_name[c["name"]] = c
    return [c for c in by_name.values() if c["body"]]


def already_shown(session_id: str, name: str) -> bool:
    """One card, once per session. Without this it re-fires on every edit and becomes noise."""
    try:
        os.makedirs(MARKER_DIR, exist_ok=True)
        key = hashlib.sha256(f"{session_id}:{name}".encode()).hexdigest()[:32]
        marker = os.path.join(MARKER_DIR, key)
        if os.path.exists(marker):
            return True
        with open(marker, "w") as fh:
            fh.write(name)
        return False
    except Exception:
        # Cannot dedupe -> stay quiet rather than repeat forever.
        return True


def matching(cards: list[dict], file_path: str, command: str) -> list[dict]:
    hits = []
    for card in cards:
        if (card["paths"] and file_path and card["paths"].search(file_path)) or \
           (card["commands"] and command and card["commands"].search(command)):
            hits.append(card)
    return hits


def main() -> int:
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))   # UTF-8 on every platform
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    tool_input = payload.get("tool_input") or {}
    session_id = str(payload.get("session_id", "nosession"))
    # One spelling of a path for every card: Windows hands over backslashes.
    file_path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "").replace("\\", "/")
    command = str(tool_input.get("command") or "")
    if not file_path and not command:
        return 0

    cards = load_cards(payload.get("cwd"))
    texts = [c["body"] for c in matching(cards, file_path, command) if not already_shown(session_id, c["name"])]
    if not texts:
        return 0
    json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n\n".join(texts)},
               "suppressOutput": True}, sys.stdout)
    return 0


def list_cards() -> int:
    cards = load_cards()
    for card in sorted(cards, key=lambda c: c["name"]):
        where = " | ".join(f"{k} {card[k].pattern}" for k in ("paths", "commands") if card[k])
        print(f"{card['name']:<18} {card['source']:<34} {where}")
    print(f"\n{len(cards)} card(s) in force")
    return 0


if __name__ == "__main__":
    if "--list" in sys.argv:
        sys.exit(list_cards())
    try:
        sys.exit(main())
    except Exception:
        # Never wedge a tool call over a rule card.
        sys.exit(0)
