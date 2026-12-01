#!/usr/bin/env bash
#
# Start one of this plugin's Python hooks with whichever Python 3 this machine has.
#
#   run-python.sh closed|open <script.py> [args...]
#
# Linux and macOS have `python3`. Windows usually has `python` or the `py` launcher instead, and its
# `python3` can be a Store shortcut that only prints "Python was not found". So each candidate is asked
# to run one line before it is trusted. The hook's stdin passes straight through to the script.
#
# When no Python 3.9+ answers:
#   closed   exit 2, which BLOCKS the tool call and shows the line below to the agent. For a guard:
#            a guard that cannot look must not wave the command through.
#   open     exit 0, silently. For a hook that only adds information.
#
# Claude Code runs this through bash on every platform (Git Bash on Windows: install Git for Windows).

mode="${1:-open}"
shift
# UTF-8 for everything the hook reads and prints, whatever the Windows console code page is.
export PYTHONUTF8=1
for candidate in python3 python "py -3"; do
  # shellcheck disable=SC2086 # `py -3` is two words on purpose
  if $candidate -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    # shellcheck disable=SC2086
    exec $candidate "$@"
  fi
done
if [[ "$mode" == closed ]]; then
  echo "spa-dev-kit guard: no Python 3.9+ found (tried python3, python, py -3), so this command could not be checked and was not run. Install Python 3 and make sure it is on PATH; tell the user." >&2
  exit 2
fi
exit 0
