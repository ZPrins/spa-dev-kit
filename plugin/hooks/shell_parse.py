#!/usr/bin/env python3
"""
Quote-aware shell-command parsing, shared by every PreToolUse guard in this directory.

WHY THIS EXISTS
---------------
Four guards -- `git-shared-checkout-guard.py`, `store-container-guard.py`, `ci-green-guard.py` and
`gh-provenance-guard.py` -- all have to answer the same question before they can apply any rule of
their own: *which commands is this Bash invocation actually about to run?* Each carried its own copy
of `strip_heredocs` / `segments` / `flag_value`, and the copies had drifted, so they were four rules
rather than one. Extracted here after a review found that the drift had produced real defects
in only one of them and that the other three still carried the older, worse version.

WHAT THE OLD COPIES GOT WRONG
-----------------------------
They split the RAW command string on `;`, `|`, `&&` and newlines. A raw split cannot tell an operator
from the same character inside a quoted argument, which fails in both directions:

  FALSE POSITIVE   `git commit -m "fix thing; git push origin main"`
                   splits at the `;` and refuses a push nobody issued.
  FALSE NEGATIVE   `gh pr comment 5 --body 'A&B thing'` splits mid-body once `&` is a separator, and
                   `--body 'session `app-de`'` splits on the backtick; in both cases the fragment no
                   longer starts with the executable and the guard never sees the command.
  FALSE NEGATIVE   `echo $(git add .)` -- `$(` was not a separator at all, so the inner command was
                   never a segment. That hole is `test_command_substitution_is_not_split_into_a_
                   segment` in the git guard's own tests, carried as an `expectedFailure` since it
                   was written. It closes here.
  FALSE NEGATIVE   `echo "see <<NOTE"` opens no heredoc in bash, but a regex looking for `<<` read it
                   as one and swallowed every following line -- a `gh` or `git` write among them --
                   as a heredoc body.

So: tokenize once, with `shlex` in POSIX mode and `punctuation_chars`, which knows about quoting and
emits `;` `&&` `||` `|` `&` `(` `)` as tokens of their own. Then split the TOKEN list.

`prepare` runs first, in one quote-aware pass: comments, newlines, line continuations and
double-quoted substitutions are not `shlex`'s to handle. At first, `shlex` handled
comments after the newlines had become ` ; `, so a `# note` first line hid every later command from
all four guards, and `echo a#b && git stash` hid the stash. A `"` or `'` in a heredoc inside
`"$(cat <<'EOF' … )"` also ended or opened the outer quotes, which made a whole `gh` write
untokenizable, and so invisible.

COMMANDS INSIDE COMMANDS
-------------------------------
`shlex` splits an unquoted `$(…)`, but a `$(…)` inside double quotes, and every backtick, stays glued
to a word -- and bash runs all of them. A later fix taught the git guard alone to read them, with a
scanner of its own; the other three guards let `echo "$(docker volume rm app-postgres-data)"` through.
That scanner (`substitutions` and its helpers) lives here now, and `segments` yields every command it
finds, at any depth, beside the top-level ones:

  * every `$(…)` and backtick substitution bash would run -- anywhere but inside single quotes (or a
    heredoc body, which `strip_heredocs` has already removed). A heredoc INSIDE a substitution --
    `git commit -m "$(cat <<'EOF' … EOF\n)"`, how this repository writes every commit message -- is
    skipped as text, so an apostrophe or a backticked command in the prose opens nothing;
  * the string handed to a shell's `-c` -- `bash -c`, `sh -c`, `bash -lc`, `/bin/sh -ec`, through
    any wrapper -- and the arguments of `eval`. Only a `-c` among
    the shell's OWN options counts: in `bash script.sh -c x` the `-c` belongs to the script.

A command found in a substitution that the tokenizer already split (an unquoted `$(…)`) is reported
once, not twice. A one-shot override prefix reaches the string a prefixed `bash -c` or `eval` runs --
it is the command the user prefixed, and it inherits that environment -- but not a substitution, which
runs before the prefixed command and is not the one the user named. A substitution that cannot be read
with certainty (unterminated, unbalanced quotes, nested past MAX_DEPTH) is not guessed at: `segments`
skips it and `unreadable` reports it, so a guard can fail closed on one that mentions its command.

WHAT IT DELIBERATELY DOES NOT DO
--------------------------------
  * It is not a shell. Parameter expansion, arithmetic and process substitution are not evaluated;
    a guard sees `$FOO` as the literal token `$FOO`, and `bash -c "$CMD"` as the command `$CMD`.
  * Quotes are removed, as a shell removes them. A guard matching a regex against a rebuilt command
    string is matching the unquoted form.
  * Only `-c` strings and `eval` are re-parsed. A script on stdin (`bash <<EOF … EOF`), a script
    file, and commands handed to other programs -- `xargs`, `find -exec`, `timeout`, `watch`, `ssh`,
    `python -c` -- are not: deciding which programs' arguments are commands is guessing, and guessing
    wrong re-introduces the false positives this module was written to remove.

Self-test:
  python3 plugin/hooks/shell_parse.py --selftest      (and plugin/hooks/tests/test_shell_parse.py)
"""
from __future__ import annotations

import json
import re
import shlex
import sys

# The tools that run a shell command. On Windows, Claude Code has a `PowerShell` tool beside `Bash`
# (the only one when Git Bash is not installed), and a guard that looks at `Bash` alone never sees it.
SHELL_TOOLS = ("Bash", "PowerShell")


def exe_name(token: str) -> str:
    """The executable a command's first word names: `/usr/bin/git`, `C:\\Git\\cmd\\git.exe` and `git` are `git`."""
    name = re.split(r"[/\\]", token)[-1]
    return name[:-4] if name.lower().endswith(".exe") else name


def read_payload() -> dict:
    """The hook's JSON input, decoded as UTF-8 whatever the console's code page is (Windows); {} when unreadable."""
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def shell_command(payload: dict) -> str:
    """The command a shell tool is about to run, in the form this module parses; "" for any other tool.

    A PowerShell command is read with the same parser: `;`, `|`, `&&`, quotes and `$(...)` mean the same
    for the plain commands the guards look for. Two spellings differ and are folded first: a backslash is
    a path separator there, not an escape, and a backtick is the escape character (a line continuation
    at the end of a line), not a command substitution. PowerShell's own ways to run a command
    (`Invoke-Expression`, `Start-Process`, a script block) are NOT read: a stated gap.
    """
    if payload.get("tool_name") not in SHELL_TOOLS:
        return ""
    cmd = str((payload.get("tool_input") or {}).get("command") or "")
    if payload.get("tool_name") == "PowerShell":
        cmd = re.sub(r"`\r?\n", " ", cmd).replace("`", "").replace("\\", "/")
    return cmd

# `shlex(punctuation_chars=True)` emits these as tokens of their own; these are the ones that end one
# command and begin another. `<` `>` are punctuation too, but they are redirections INSIDE a command.
SEPARATOR_TOKENS = {";", ";;", "&&", "||", "|", "&", "(", ")", "{", "}"}

# Command wrappers to look through, with any flags of their own. `bash deploy.sh` is a deploy.
WRAPPERS = ("sudo", "env", "bash", "sh", "time", "nohup", "command")
# …and the wrapper flags that take a value, so the VALUE is skipped too. Without this, `sudo -u x git
# status` leaves `x` as the executable and the command is never seen -- which is what every guard did
# before this module, despite one of them carrying `# \`sudo -u x\`` as a comment on the loop that
# did not do it.
WRAPPER_VALUE_FLAGS = {"-u", "--user", "-g", "--group", "-C", "--chdir", "-D", "-p", "--prompt",
                       "-r", "--role", "-t", "--type", "-S", "--split-string"}
# Process-control wrappers, each with its OWN value flags (a shared set would make `sudo -n git` skip
# `git`: `-n` is a value flag of `nice` but a boolean of `sudo`). `setsid nohup Deploy/live/deploy.sh`
# left `setsid` as the executable, so the store guard never asked before three deploys (2026-10-25).
PROCESS_WRAPPERS = {
    "setsid": set(),
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"},
    "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
}
# …and how many operands each takes before the command: `timeout 30 git stash` runs `git stash`.
PROCESS_WRAPPER_OPERANDS = {"timeout": 1}

_HEREDOC_TAG = re.compile(r"^-?\s*(?:['\"]?)([A-Za-z_][A-Za-z0-9_]*)")
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def scan(text: str):
    """Yield (index, char, in_quotes) over `text`, tracking '…' and "…" spans.

    Everything that has to know "is this operator real, or is it inside a string" starts here.
    """
    quote, escaped = None, False
    for i, ch in enumerate(text):
        if escaped:
            escaped = False
            yield i, ch, quote is not None
            continue
        if quote:
            if ch == "\\" and quote == '"':
                escaped = True
            elif ch == quote:
                quote = None
            yield i, ch, True
            continue
        if ch in "'\"":
            quote = ch
            yield i, ch, True
            continue
        yield i, ch, False


def heredoc_tag(line: str) -> str | None:
    """The tag a real heredoc on this line opens, or None. A `<<` in a comment opens nothing."""
    line, _ = prepare(line)
    for i, ch, quoted in scan(line):
        if ch == "<" and not quoted and line[i:i + 2] == "<<":
            m = _HEREDOC_TAG.match(line[i + 2:])
            if m:
                return m.group(1)
    return None


def strip_heredocs(cmd: str) -> tuple[str, list[tuple[str, str]]]:
    """(command with heredoc bodies removed, [(tag, body), …] in order).

    Both halves matter. Removing the bodies stops documentation that QUOTES a guarded command from
    being read as issuing one -- this repository writes `cat > doc.md <<'EOF' … EOF` constantly.
    Keeping them is how a guard reads a body passed on stdin.

    A heredoc that never terminates is not a heredoc: its lines go back into the command, or a stray
    `<<X` hides everything after it from every guard.
    """
    code, heredocs, current, skip_to = [], [], [], None
    for line in cmd.splitlines():
        if skip_to is not None:
            if line.strip() == skip_to:
                heredocs.append((skip_to, "\n".join(current)))
                current, skip_to = [], None
            else:
                current.append(line)
            continue
        tag = heredoc_tag(line)
        if tag:
            skip_to = tag
        code.append(line)
    if skip_to is not None:
        code.extend(current)
    return "\n".join(code), heredocs


_WORD_BREAK = " \t\n;&|()<>"
_MASK = re.compile("\x00(\\d+)\x00")


def prepare(code: str) -> tuple[str, list[str]]:
    """(`code` made ready for `shlex`, the substitution spans masked out of it), in one quote-aware pass.

    Four things `shlex` cannot be left to do, each of which it got wrong:

      * COMMENTS. Bash starts a comment at an unquoted `#` that begins a word and ends it at the end of
        the LINE. `shlex` was left to it once each newline had been rewritten to ` ; `, so a comment ran
        to the end of the whole command: `# note` on the first line hid every command after it from all
        four guards. `shlex` also starts a comment at a `#` in the MIDDLE of a word, so `echo a#b &&
        git stash` hid the `git stash`. Here a `#` in quotes, after a backslash or inside a word (`a#b`,
        `$#`, `${#x}`) is not a comment, and a quote character inside a comment opens nothing.
      * NEWLINES outside quotes become an explicit ` ; `: `shlex` treats a newline as whitespace, so the
        second line of a two-line invocation would not be at a segment start.
      * LINE CONTINUATIONS (backslash-newline, outside single quotes) are joined.
      * SUBSTITUTIONS INSIDE DOUBLE QUOTES, and every backtick one, are replaced by a placeholder and
        handed back in the list. Their contents are shell of their own -- `"$(cat <<'EOF' … EOF\n)"`
        carries a heredoc whose prose may hold `"`, `'` or `#` -- and a character-level reading of the
        outer string would let one of those end or open a quote that bash never ends or opens.
        `command_tokens` puts the original text back into the token that holds it.

    An unquoted `$(…)` is left in place: the tokenizer splits it into commands of its own.
    """
    out: list[str] = []
    spans: list[str] = []
    quote, i, at_word_start = None, 0, True
    while i < len(code):
        ch = code[i]
        if quote == "'":
            quote = None if ch == "'" else quote
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            out.append(" " if code[i + 1:i + 2] == "\n" else code[i:i + 2])
            i += 2
            at_word_start = False
            continue
        span_end = None
        if ch == "$" and code[i + 1:i + 2] == "(" and quote == '"':
            span_end = _close_paren(code, i + 1)
        elif ch == "`":
            span_end = _close_backtick(code, i)
        if span_end is not None:
            spans.append(code[i:span_end + 1])
            out.append(f"\x00{len(spans) - 1}\x00")
            i, at_word_start = span_end + 1, False
            continue
        if quote == '"':
            quote = None if ch == '"' else quote
            out.append(ch)
            i += 1
            continue
        if ch == "#" and at_word_start:
            nl = code.find("\n", i)
            i = len(code) if nl < 0 else nl
            continue
        if ch in "'\"":
            quote = ch
        out.append(" ; " if ch == "\n" else ch)
        at_word_start = quote is None and ch in _WORD_BREAK
        i += 1
    return "".join(out), spans


def tokenize(code: str) -> list[str] | None:
    """Quote-aware tokens, separators as tokens of their own. None means unbalanced quotes.

    None is not an error to report: bash could not run that string either, so there is no command in
    it to guard. It is the honest answer to a fragment, and it is why nothing here falls back to a
    naive `.split()` -- that fallback is what resurrected `git commit -m "fix; …"` as a real command.
    Comments are not `shlex`'s to find (see `prepare`); call `command_tokens` on raw shell text.
    """
    lex = shlex.shlex(code, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return list(lex)
    except ValueError:
        return None


def command_tokens(code: str) -> list[str] | None:
    """`tokenize` over `prepare(code)`, with each masked substitution put back into its token."""
    text, spans = prepare(code)
    toks = tokenize(text)
    if toks is None:
        return None
    return [_MASK.sub(lambda m: spans[int(m.group(1))], t) for t in toks]


def segments(cmd: str, is_target, override: str | None = None):
    """Yield (tokens, approved) for each command in `cmd` whose executable satisfies `is_target`.

    Every command bash would run counts: the top-level ones, and those inside substitutions and inside
    the strings `bash -c` / `sh -c` / `eval` run (see the module docstring), top-level first.

    `is_target(exe)` receives the basename of the executable, so a caller can match `docker` exactly
    or `deploy.sh` by suffix. `override`, when given, is an env-assignment token (`NAME=1`) that the
    USER may put in front of one command to authorise it; it is reported, never acted on here.

    `cmd` should already have had its heredocs removed by `strip_heredocs`.
    """
    seen: set[tuple[tuple[str, ...], bool]] = set()
    for kind, toks, approved, nested in _walk(cmd, override, 0, False):
        if kind != "command" or not is_target(exe_name(toks[0])):
            continue
        key = (tuple(toks), approved)
        if nested and key in seen:
            continue               # an unquoted `$(…)` the tokenizer already split: one command, not two
        seen.add(key)
        yield toks, approved


def unreadable(cmd: str):
    """Yield the text of each nested command string in `cmd` that cannot be read with certainty.

    A substitution that never closes, a substitution or `-c` / `eval` string whose quotes do not
    balance, or one nested deeper than MAX_DEPTH. `segments` cannot say what such a string runs, so it
    yields nothing for it; a guard that must fail closed asks here whether one mentions its command.
    `cmd` should already have had its heredocs removed by `strip_heredocs`.
    """
    for kind, body, _approved, _nested in _walk(cmd, None, 0, False):
        if kind == "unreadable":
            yield body


MAX_DEPTH = 8
# Shells whose `-c` string is a command. `bash` and `sh` are also WRAPPERS: `bash deploy.sh` is a deploy.
SHELLS = {"bash", "sh", "dash", "zsh", "ksh"}
# Shell options that take a value, so the value is not read as the command string or the script.
SHELL_VALUE_OPTIONS = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}


def _walk(code: str, override: str | None, depth: int, inherited: bool):
    """Yield ("command", tokens, approved, nested) or ("unreadable", text, False, True) for `code`.

    Top-level commands come first, then each nested string's, depth first. `inherited` is the approval
    of the command whose `-c` string or `eval` arguments `code` is.
    """
    nested = depth > 0
    bodies: list[tuple[str, bool, bool]] = []    # (command string, approval it inherits, readable)
    toks = command_tokens(code)
    if toks is not None:
        current: list[str] = []
        for t in toks + [";"]:
            if t not in SEPARATOR_TOKENS:
                current.append(t)
                continue
            cmd_toks, approved = _unwrap(current, override)
            current = []
            approved = approved or inherited
            if not cmd_toks:
                continue
            script = _shell_string(cmd_toks)
            if script is not None:
                bodies.append((script, approved, True))
            else:
                yield "command", cmd_toks, approved, nested
    for body, readable in substitutions(code):
        # A substitution runs before the command that holds it; that command's prefix is not its own.
        bodies.append((body, False, readable))
    for body, approved, readable in bodies:
        inner, _ = strip_heredocs(body)
        if not readable or depth >= MAX_DEPTH or command_tokens(inner) is None:
            yield "unreadable", body, False, True
            continue
        for kind, t, a, _n in _walk(inner, override, depth + 1, approved):
            yield kind, t, a, True


def _unwrap(toks: list[str], override: str | None) -> tuple[list[str], bool]:
    """The command with env assignments and wrappers removed, and whether the override prefixed it.

    A shell carrying `-c` is not a wrapper -- its string is the command -- so it is left in place for
    `_shell_string` to read.
    """
    approved = False
    while toks and _ENV_ASSIGNMENT.match(toks[0]):
        if override and toks[0] == override:
            approved = True
        toks = toks[1:]
    while toks:
        exe = exe_name(toks[0])
        if exe in PROCESS_WRAPPERS:
            value_flags = PROCESS_WRAPPERS[exe]
        elif exe in WRAPPERS and _shell_string(toks) is None:
            value_flags = WRAPPER_VALUE_FLAGS
        else:
            break
        toks = toks[1:]
        while toks and toks[0].startswith("-"):
            takes_value = toks[0] in value_flags
            toks = toks[2:] if takes_value and len(toks) > 1 else toks[1:]
        toks = toks[PROCESS_WRAPPER_OPERANDS.get(exe, 0):]
    return toks, approved


def _shell_string(toks: list[str]) -> str | None:
    """The command string of `<shell> [options] -c STRING …` or `eval ARGS…`; None for anything else.

    `-c` counts only among the shell's own options, which end at the first operand: in
    `bash script.sh -c x` the `-c` is the script's argument and bash runs the script. `eval` joins its
    arguments with spaces and runs the result, so `eval git stash` and `eval "git stash"` are the same.
    """
    exe = exe_name(toks[0])
    if exe == "eval":
        return " ".join(toks[1:])
    if exe not in SHELLS:
        return None
    i, has_c = 1, False
    while i < len(toks):
        t = toks[i]
        if t == "--":
            i += 1
            break
        if t in SHELL_VALUE_OPTIONS:
            i += 2
            continue
        if t.startswith("--"):
            i += 1
            continue
        if len(t) > 1 and t[0] in "-+":
            has_c = has_c or (t[0] == "-" and "c" in t[1:])
            i += 1
            continue
        break
    return toks[i] if has_c and i < len(toks) else None


# ---------------------------------------------------------------------------------------------
# The substitution scanner. Written for the git guard; moved here so all four
# guards read substitutions with one parser.
# ---------------------------------------------------------------------------------------------

_SUBST_HEREDOC_TAG = re.compile(r"-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)")


def substitutions(code: str):
    """Yield (body, readable) for each `$(…)` and backtick substitution bash would run in `code`.

    Bash runs a substitution anywhere but inside single quotes (or a quoted heredoc, whose body
    `strip_heredocs` has already removed). The tokenizer splits an unquoted `$(…)` into a segment of
    its own, but one inside double quotes, and every backtick, stays glued to a word -- so
    `echo "$(git add .)"` was invisible. `readable` is False when the substitution never closes;
    the body is then everything after its opening.
    """
    quote, i, at_word_start = None, 0, True
    while i < len(code):
        ch = code[i]
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        if ch == "\\":
            i += 2
            at_word_start = False
            continue
        if quote is None and ch == "#" and at_word_start:
            nl = code.find("\n", i)  # a comment: bash reads none of it, quotes included
            i = len(code) if nl < 0 else nl
            continue
        if ch == "$" and code[i + 1:i + 2] == "(":
            end = _close_paren(code, i + 1)
            if end is None:
                yield code[i + 2:], False
                return
            yield code[i + 2:end], True
            i, at_word_start = end + 1, False
            continue
        if ch == "`":
            end = _close_backtick(code, i)
            if end is None:
                yield code[i + 1:], False
                return
            yield re.sub(r"\\([`$\\])", r"\1", code[i + 1:end]), True
            i, at_word_start = end + 1, False
            continue
        if quote == '"':
            if ch == '"':
                quote = None
        elif ch in "'\"":
            quote = ch
        at_word_start = quote is None and ch in " \t\n;&|()"
        i += 1


def _close_paren(s: str, i: int) -> int | None:
    """Index of the `)` closing the `$(` whose `(` is at s[i], or None. Quotes and nesting are respected."""
    depth, quote, j = 0, None, i
    while j < len(s):
        ch = s[j]
        if quote == "'":
            if ch == "'":
                quote = None
        elif ch == "\\":
            j += 1
        elif quote == '"':
            if ch == '"':
                quote = None
            elif ch == "`":
                end = _close_backtick(s, j)
                if end is None:
                    return None
                j = end
        elif ch in "'\"":
            quote = ch
        elif ch == "`":
            end = _close_backtick(s, j)
            if end is None:
                return None
            j = end
        elif s.startswith("<<", j) and not s.startswith("<<<", j):
            # A heredoc inside the substitution -- `git commit -m "$(cat <<'EOF' … EOF\n)"`, the way
            # this repo writes every commit message. Its body is not shell: skip to its terminator, or an
            # apostrophe in the prose opens a quote that never closes.
            end = _heredoc_end(s, j)
            if end is None:
                return None
            j = end
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return None


def _heredoc_end(s: str, i: int) -> int | None:
    """Index of the last character of the terminator line of the heredoc whose `<<` is at s[i].

    Not a heredoc (no tag after `<<`): i + 1, so scanning simply continues. A tag that is never
    terminated: None -- the substitution cannot be read.
    """
    m = _SUBST_HEREDOC_TAG.match(s, i + 2)
    if not m:
        return i + 1
    line_end = s.find("\n", m.end())
    while line_end >= 0:
        nxt = s.find("\n", line_end + 1)
        line = s[line_end + 1:] if nxt < 0 else s[line_end + 1:nxt]
        if line.strip() == m.group(1):
            return len(s) - 1 if nxt < 0 else nxt - 1
        line_end = nxt
    return None


def _close_backtick(s: str, i: int) -> int | None:
    """Index of the backtick closing the one at s[i], or None. `\\`` inside is a literal (a nested one)."""
    j = i + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "`":
            return j
        j += 1
    return None


def heredoc_tags(toks: list[str]) -> set[str]:
    """The heredoc tags this segment names, for matching bodies back to the command that reads them."""
    return {toks[i + 1] for i, t in enumerate(toks[:-1]) if t == "<<"}


def flag_value(toks: list[str], names) -> str | None:
    """The value of the first of `names` present, whether spelled `--x v` or `--x=v`."""
    for i, t in enumerate(toks):
        if t in names and i + 1 < len(toks):
            return toks[i + 1]
        if "=" in t and t.split("=", 1)[0] in names:
            return t.split("=", 1)[1]
    return None


def has_flag(toks: list[str], names) -> bool:
    return any(t in names or ("=" in t and t.split("=", 1)[0] in names) for t in toks)


# ---------------------------------------------------------------------------------------------
# Self-test: `python3 shell_parse.py --selftest`. The fuller table is tests/test_shell_parse.py,
# which runs in the deploy job beside the four guards' own tests.
# ---------------------------------------------------------------------------------------------

def selftest() -> int:
    def segs(cmd, target="git", override=None):
        code, _ = strip_heredocs(cmd)
        return [t for t, _ in segments(code, lambda e: e == target, override)]

    cases = [
        # (name, command, expected first tokens of each matching segment)
        ("a plain command", "git status", [["git", "status"]]),
        ("two commands", "git status && git log", [["git", "status"], ["git", "log"]]),
        ("a `;` INSIDE a quoted argument is not a separator",
         'git commit -m "fix thing; git push origin main"', [["git", "commit", "-m", "fix thing; git push origin main"]]),
        ("an `&` inside a quoted argument is not a separator",
         "git commit -m 'A&B fix'", [["git", "commit", "-m", "A&B fix"]]),
        ("a backtick inside a quoted argument is not a separator",
         "git commit -m 'session `app-de`'", [["git", "commit", "-m", "session `app-de`"]]),
        ("`&` between commands IS a separator", "true & git status", [["git", "status"]]),
        ("command substitution is its own segment", "echo $(git add .)", [["git", "add", "."]]),
        ("an assignment from a substitution is its own segment",
         "X=$(git add .)", [["git", "add", "."]]),
        ("a second line is its own segment", "git status\ngit log", [["git", "status"], ["git", "log"]]),
        ("a line continuation is not", "git log \\\n  --oneline", [["git", "log", "--oneline"]]),
        ("a newline inside quotes is not a separator",
         "git commit -m 'one\ntwo'", [["git", "commit", "-m", "one\ntwo"]]),
        ("wrappers are looked through", "sudo git status", [["git", "status"]]),
        ("a wrapper flag that takes a value takes it", "sudo -u x git status", [["git", "status"]]),
        ("env -u NAME cmd", "env -u JWT_SECRET git status", [["git", "status"]]),
        ("a boolean wrapper flag", "bash -x git status", [["git", "status"]]),
        ("setsid and nohup are looked through", "setsid nohup git stash", [["git", "stash"]]),
        ("nice's -n takes its value", "nice -n 10 git stash", [["git", "stash"]]),
        ("timeout's duration is skipped", "timeout -k 5 30 git stash", [["git", "stash"]]),
        ("ionice's -c takes its value", "ionice -c 3 git stash", [["git", "stash"]]),
        ("sudo -n stays a boolean", "sudo -n git status", [["git", "status"]]),
        ("env assignments are stripped", "FOO=bar git status", [["git", "status"]]),
        ("an absolute path still matches", "/usr/bin/git status", [["/usr/bin/git", "status"]]),
        ("a subshell", "( git status )", [["git", "status"]]),
        ("a heredoc body is not a command", "cat > d.md <<'EOF'\ngit add .\nEOF", []),
        ("a FAKE heredoc hides nothing", 'echo "see <<NOTE"\ngit add .', [["git", "add", "."]]),
        ("an unterminated heredoc hides nothing", "cat <<EOF\ngit add .", [["git", "add", "."]]),
        ("an echoed command is not a command", "echo 'git add .'", []),
        ("unbalanced quotes yield nothing", "git commit -m 'oops", []),
        # every command bash would run, however it is nested
        ("a substitution inside double quotes", 'echo "$(git add .)"', [["git", "add", "."]]),
        ("a backtick substitution", "echo `git add .`", [["git", "add", "."]]),
        ("a single-quoted substitution is text", "echo '$(git add .)'", []),
        ("a heredoc inside a substitution is text",
         "cat \"$(cat <<'EOF'\nit's `git stash`\nEOF\n)\"", []),
        ("a `bash -c` string", "bash -lc 'git stash'", [["git", "stash"]]),
        ("an `sh -c` string", '/bin/sh -c "git stash"', [["git", "stash"]]),
        ("an `eval` string", 'eval "git stash"', [["git", "stash"]]),
        ("a script's own `-c` is not bash's", "bash x.sh -c 'git stash'", []),
        # a comment ends at its line, and only a `#` that begins a word starts one
        ("a leading comment line hides nothing after it", "# note\ngit stash", [["git", "stash"]]),
        ("a `#` inside a word is not a comment", "echo a#b && git stash", [["git", "stash"]]),
        ("a quote inside a comment opens nothing", "# don't\ngit stash", [["git", "stash"]]),
    ]
    failures = 0
    for name, cmd, expected in cases:
        got = segs(cmd)
        ok = got == expected
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"      expected {expected}\n      got      {got}")

    # heredoc bodies come back attached to their tag
    code, heredocs = strip_heredocs("gh pr comment 5 --body-file - <<'EOF'\nhello\nEOF")
    ok = heredocs == [("EOF", "hello")]
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  a heredoc body is returned with its tag")

    # the override is reported, not acted on
    got = [(t[:2], a) for t, a in
           [(t, a) for t, a in segments(*(lambda c: (c, lambda e: e == "git"))("OK=1 git status"), override="OK=1")]]
    ok = got == [(["git", "status"], True)]
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  a user override prefix is reported")

    print(f"\n{len(cases) + 2 - failures}/{len(cases) + 2} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # a Windows console code page cannot print every case
        sys.exit(selftest())
    sys.exit(0)
