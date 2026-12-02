#!/usr/bin/env python3
"""
Per-project settings for the guards in this directory. One file, optional, never required.

The guards work with no configuration: the defaults below suit a project with a `main` branch, a
`.github/workflows/ci.yml` workflow and a database running in Docker. A project that differs writes
`.claude/dev-kit.json` at its root and overrides only the keys it needs; `dev-kit.example.json` beside
the plugin shows every key.

WHERE THE FILE IS LOOKED FOR, first hit wins:
  1. the path in the `DEV_KIT_CONFIG` environment variable (the tests use this);
  2. `$CLAUDE_PROJECT_DIR/.claude/dev-kit.json`;
  3. `.claude/dev-kit.json` in the working directory or any directory above it.

A missing, unreadable or malformed file is the defaults, never an error: a guard that crashes on its
own configuration lets every command through, which is the one thing a guard must not do.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {
    # The branch changes land on, and the one the guards treat as the protected line. A team that
    # lands on `dev` and promotes dev -> test -> prod sets "dev" here.
    "main_branch": "main",
    # The branches a change is promoted through, in order, starting with "main_branch": for example
    # ["dev", "test", "prod"], under whatever names the team uses. Every branch after the first moves
    # only through landing/promote.sh; a push to one typed by hand is refused.
    "promotion_chain": [],
    # `owner/name` on GitHub. Empty = read it from `git remote get-url origin`.
    "repo": "",
    # The workflow whose conclusion is "CI" for a PR merge and for a push to the main branch.
    "ci_workflow": ".github/workflows/ci.yml",
    # An optional second workflow that must also be green before a PR merge (a PR-description gate).
    "pr_body_workflow": "",
    # What the CI guard tells an agent to use instead of a push to main typed by hand.
    "land_command": "bash scripts/landing/land.sh",
    # A docker service, container or volume whose name contains one of these is a data store.
    "store_services": ["postgres", "timescale", "pgsql", "clickhouse", "mysql", "mariadb", "mongo",
                       "mssql", "sqlserver"],
    # Scripts that restart the running stack, matched on the end of the command's first word.
    "deploy_scripts": ["deploy.sh"],
    "restore_scripts": ["restore.sh"],
    # The GitHub login `gh` is authenticated as, when agents share the owner's login. Optional: it
    # only lets "typed by <login>" count as an owner's provenance line.
    "owner_login": "",
    # A label only the owner may apply (the go-ahead for agent work). Empty = no label is gated.
    "gated_label": "ready-for-agent",
}

FILE = Path(".claude") / "dev-kit.json"


def _find(cwd: str | None) -> Path | None:
    explicit = os.environ.get("DEV_KIT_CONFIG")
    if explicit:
        return Path(explicit)
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project and (Path(project) / FILE).is_file():
        return Path(project) / FILE
    here = Path(cwd or os.getcwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / FILE).is_file():
            return folder / FILE
    return None


def load(cwd: str | None = None) -> dict:
    """The defaults, overlaid with the project's file when there is a readable one."""
    settings = dict(DEFAULTS)
    try:
        path = _find(cwd)
        if path:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key, default in DEFAULTS.items():
                    if key in data and isinstance(data[key], type(default)):
                        settings[key] = data[key]
    except Exception:
        pass
    return settings
