#!/usr/bin/env python3
"""
PreToolUse hook (Bash): no agent replaces, stops or destroys a data-store container on its own.

WHY THIS EXISTS
---------------
The database container on a development server usually holds data nobody can recreate. The rule
every team writes down is "do not recreate, `down`, prune or re-provision it -- and never
`docker compose down -v` or `docker volume rm` -- without the user's explicit, in-the-moment
approval for that specific action".

Prose only warns, and the session that most needs the rule is the one that never read it. This
stops the command instead. It was written after a deploy printed `Container app-postgres Recreate`
that nobody had asked for: a deploy recreates a store whose service definition changed, without
ever naming it.

TWO DECISIONS, NOT ONE
----------------------
  ask   -- restartable, blast-radius operations: `compose down` without -v, `--force-recreate`,
           stop/restart/kill of a store, a deploy or restore script. The user approves in the
           moment. Approving one does not approve the next.
  deny  -- operations that can destroy the data itself: `down -v`, `volume rm`/`prune` over a store
           volume, `docker rm` of a store container. Refused outright. The escape hatch is a
           one-shot env prefix, and ONLY the user may authorise it, in their own message:
               KIT_STORE_OPS_APPROVED=1 docker compose ... down -v
           Never set that prefix on your own initiative, and never to get past a refusal.

WHAT COUNTS AS A STORE
----------------------
A service, container or volume whose name contains one of `store_services` in `.claude/dev-kit.json`
(default: postgres, timescale, clickhouse, mysql, mariadb, mongo, mssql ...). `deploy_scripts` and
`restore_scripts` name the scripts that restart the running stack. See `kit_config.py`.

FALSE-POSITIVE SAFETY
---------------------
Only a segment whose first token is `docker` / `docker-compose` / a deploy or restore script is
considered, and heredoc bodies are stripped first, so documentation that quotes these commands is
never blocked. Read-only forms (`ps`, `logs`, `inspect`, `exec`, `stats`, `config`, `--dry-run`) are
never matched. Parsing is `shell_parse.py`, shared with the other guards and quote-aware: a `;` or
`&` inside a quoted argument does not split a command in half, and a command inside `$(...)`, a
backtick, `bash -c '...'`, `sh -c "..."` or `eval "..."` is read as a command of its own. The user's
prefix on a `bash -c` / `eval` reaches the string it runs; it does not reach a substitution.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shell_parse import segments as shell_segments, strip_heredocs  # noqa: E402
from kit_config import load as load_config  # noqa: E402

CONFIG = load_config()

OVERRIDE = "KIT_STORE_OPS_APPROVED"

# A service or container token that names a data store (`store_services` in the project's config).
_KINDS = "|".join(re.escape(k) for k in CONFIG["store_services"] if k) or r"(?!x)x"
STORE = re.compile(f"({_KINDS})", re.I)
# The named volumes that hold the data. Everything else in `docker volume ls` is anonymous.
STORE_VOLUME = re.compile(f"({_KINDS}).*data|data.*({_KINDS})", re.I)
DEPLOY_SCRIPTS = tuple(s for s in CONFIG["deploy_scripts"] if s)
RESTORE_SCRIPTS = tuple(s for s in CONFIG["restore_scripts"] if s)

DOC = "the project's rule: never replace a data-store container without asking"

# compose global flags that consume the following token
COMPOSE_GLOBAL_VALUE = {"-f", "--file", "-p", "--project-name", "--project-directory",
                        "--env-file", "--profile", "-H", "--host", "--context", "--ansi",
                        "--parallel", "--progress"}
# subcommand flags that consume the following token
SUB_VALUE = {"-t", "--timeout", "--scale", "--exit-code-from", "--wait-timeout", "--attach",
             "--no-attach", "--index"}


def is_store_command(exe):
    """docker, docker-compose, or one of the scripts that restart the running stack."""
    return exe in ("docker", "docker-compose") or exe.endswith(DEPLOY_SCRIPTS + RESTORE_SCRIPTS)


def segments(cmd):
    """(tokens, approved) for each docker / compose / deploy / restore command in `cmd`.

    Parsing -- quoting, heredocs, separators, substitutions, `bash -c` / `eval` strings -- is
    `shell_parse`, shared with the other three guards. It is quote-aware, so a `;` or `&`
    inside a quoted argument no longer splits a command in half, and `"$(docker compose down -v)"`,
    a backtick form or `bash -c 'docker compose down -v'` is a command of its own.
    """
    code, _ = strip_heredocs(cmd)
    return shell_segments(code, is_store_command, f"{OVERRIDE}=1")


def split_args(rest):
    """Positional args and the set of flags present, for one compose/docker subcommand."""
    positionals, flags, i = [], set(), 0
    while i < len(rest):
        t = rest[i]
        if t.startswith("-"):
            name = t.split("=", 1)[0]
            flags.add(name)
            if name in SUB_VALUE and "=" not in t:
                i += 1
        else:
            positionals.append(t)
        i += 1
    return positionals, flags


def classify(toks):
    """-> (decision, reason) or None. decision is 'ask' or 'deny'."""
    exe = toks[0].rsplit("/", 1)[-1]

    # Before the --dry-run exemption: a dry run still reads the live stack, and with --stop-services stops it.
    if RESTORE_SCRIPTS and exe.endswith(RESTORE_SCRIPTS):
        if "--help" in toks or "-h" in toks:
            return None
        return ("ask", (
            f"`{exe}` replaces the running database with an archive's copy: every user is cut off for "
            "the restore, and the live data changes. A dry run still reads the running stack. Say which "
            "archive, which database, and whether a safety backup is taken first, and let the user decide."))

    if "--dry-run" in toks:
        return None

    if DEPLOY_SCRIPTS and exe.endswith(DEPLOY_SCRIPTS):
        return ("ask", (
            f"`{exe}` restarts the app services: every user is cut off for the restart. A deploy also "
            "recreates a data store whose own service definition changed on this ref, as a dependency "
            "of the app and without ever naming it. Check the store stanzas of the compose file, say "
            "what will restart, and let the user decide. A store change lands in a window of its own."))

    # ---- docker compose / docker-compose ----------------------------------
    if exe == "docker-compose":
        rest = toks[1:]
        compose = True
    elif exe == "docker" and len(toks) > 1:
        rest = toks[1:]
        compose = False
    else:
        return None

    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        if rest[i].split("=", 1)[0] in COMPOSE_GLOBAL_VALUE and "=" not in rest[i]:
            i += 1
        i += 1
    if i >= len(rest):
        return None
    top = rest[i]
    rest = rest[i + 1:]

    if not compose:
        if top == "compose":
            compose = True
            i = 0
            while i < len(rest) and rest[i].startswith("-"):
                if rest[i].split("=", 1)[0] in COMPOSE_GLOBAL_VALUE and "=" not in rest[i]:
                    i += 1
                i += 1
            if i >= len(rest):
                return None
            top, rest = rest[i], rest[i + 1:]

    args, flags = split_args(rest)
    names = " ".join(args)
    hits_store = any(STORE.search(a) for a in args)

    if compose:
        if top == "down":
            if {"-v", "--volumes"} & flags:
                return ("deny", (
                    "`compose down -v` DESTROYS the volumes -- the named data volumes are the "
                    "databases themselves, and they do not come back."))
            if not args:
                return ("ask", (
                    "A bare `compose down` stops the WHOLE stack, the data stores included. Name the "
                    "app services instead if you only meant those."))
            if hits_store:
                return ("ask", f"`compose down {names}` stops a live store container.")
            return None
        if top == "up":
            if {"--force-recreate", "--renew-anon-volumes"} & flags:
                return ("ask", (
                    "`--force-recreate` replaces containers, and it reaches the stores two ways: "
                    "directly if named, and INDIRECTLY through `depends_on` whenever a store's own "
                    "service definition has changed on this ref. Check the store stanzas of the "
                    "compose file before running it."))
            return None
        if top in ("rm", "stop", "restart", "kill", "pause", "recreate"):
            if not args:
                return ("ask", f"A bare `compose {top}` hits every service, the data stores included.")
            if hits_store:
                if top == "rm":
                    return ("deny", (
                        f"`compose rm {names}` REMOVES a store container. Recreating it is the "
                        "user's call, and `-v` on this subcommand also takes anonymous volumes."))
                return ("ask", f"`compose {top} {names}` takes a live store down.")
            return None
        return None

    # ---- plain docker ------------------------------------------------------
    if top == "volume":
        sub = args[0] if args else ""
        vols = args[1:]
        if sub == "prune":
            return ("deny", (
                "`docker volume prune` deletes every volume not currently attached to a running "
                "container -- which is what the database volumes become the "
                "moment the stack is down."))
        if sub == "rm" and any(STORE_VOLUME.search(v) for v in vols):
            return ("deny", "`docker volume rm` on a store volume destroys the database itself.")
        return None
    if top == "system" and args and args[0] == "prune":
        if {"--volumes", "-a", "--all"} & flags:
            return ("deny", "`docker system prune --volumes/-a` can take the store volumes with it.")
        return ("ask", "`docker system prune` on the server that runs the live stack.")
    if top == "rm" and hits_store:
        return ("deny", (
            f"`docker rm {names}` removes a store container. Replacing a store is the user's "
            "decision, not a step in a task."))
    if top in ("stop", "restart", "kill", "update", "pause") and hits_store:
        return ("ask", f"`docker {top} {names}` takes a live store down.")
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    cmd = str((payload.get("tool_input") or {}).get("command") or "")
    if not cmd:
        return 0

    for toks, approved in segments(cmd):
        verdict = classify(toks)
        if not verdict:
            continue
        decision, reason = verdict
        if decision == "deny" and approved:
            continue
        tail = (
            f"{reason}\n\n"
            "The data-store containers on this host hold data that cannot be recreated. "
            "The standing rule: no agent replaces, downs, prunes or re-provisions "
            "one without the user's explicit approval for THAT action -- an earlier approval "
            f"never carries forward. See {DOC}.\n\n"
        )
        if decision == "deny":
            tail += (
                "Do not retry this command. Tell the user what you wanted to run and why, and let "
                f"them decide. If THEY authorise it in their own message, prefix `{OVERRIDE}=1`.\n"
                "Before any approved store operation: snapshot container id, volume name and "
                "per-table row counts, and compare after."
            )
        else:
            tail += (
                "Say what this will restart and what it costs, then let the user answer. Snapshot "
                "container id, volume name and per-table row counts first if it proceeds."
            )
        json.dump({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": ("Refused: " if decision == "deny" else "Needs your approval: ") + tail,
        }}, sys.stdout)
        return 0
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
