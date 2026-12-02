# Sourced by the landing scripts. The two things that differ between Linux and Windows (Git Bash) are
# settled here once, so the scripts themselves are the same everywhere.

# 1. Python. Linux and macOS have `python3`. Windows usually has `python` or the `py` launcher, and its
#    `python3` can be a shortcut that only prints "Python was not found", so each is asked to run one line
#    before it is trusted. The scripts go on calling `python3`.
land_python_ok() { "$@" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; }
if ! land_python_ok python3; then
  if land_python_ok python; then
    python3() { python "$@"; }
  elif land_python_ok py -3; then
    python3() { py -3 "$@"; }
  else
    echo "[land] REFUSED: no Python 3.9+ found (tried python3, python, py -3). Install Python 3 and put it on PATH." >&2
    exit 2
  fi
fi

# 2. Paths. Git Bash writes C:\Users\me\AppData\Local\Temp as /tmp, which a Windows program such as Python
#    cannot open when it reads that path out of a file. `native` gives the spelling both understand
#    (C:/Users/...); on Linux it is the path unchanged.
#    `posix` is the other way round, for the one place a Windows spelling cannot go: an entry of PATH,
#    where bash reads the colon of C:/ as the end of the entry.
if command -v cygpath >/dev/null 2>&1; then
  native() { cygpath -m "$1"; }
  posix() { cygpath -u "$1"; }
else
  native() { printf '%s\n' "$1"; }
  posix() { printf '%s\n' "$1"; }
fi

# 3. Text. A Windows console has a code page that cannot print every character of a test name or an error
#    message, and Python would stop on the first one it cannot. UTF-8 for everything Python reads and prints.
export PYTHONUTF8=1
