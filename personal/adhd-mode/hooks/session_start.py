#!/usr/bin/env python3
"""SessionStart hook: prints the i-have-adhd skill, without its front matter, so the session follows it
from the first reply. Prints nothing, and never fails the session, when the skill file is missing.

Python, not a shell script, so it starts the same way on Linux, macOS and Windows.
"""
import pathlib
import sys


def main() -> int:
    try:
        text = (pathlib.Path(__file__).resolve().parent.parent / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        return 0
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[0].strip() == "---":                 # drop the front matter block
        try:
            lines = lines[lines.index("---", 1) + 1:]
        except ValueError:
            pass
    out = "ADHD mode is ON for this session (set by a SessionStart hook). Follow these rules from the first reply:\n" + "\n".join(lines)
    sys.stdout.buffer.write(out.encode("utf-8"))            # bytes: a Windows console code page cannot mangle it
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
