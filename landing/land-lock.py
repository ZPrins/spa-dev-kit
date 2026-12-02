#!/usr/bin/env python3
"""Locks for the landing train that work the same on Linux and on Windows.

land.sh is a bash script, and bash has no lock of its own. On Linux it used the `flock` program and read
/proc to tell whether another landing was still alive; Windows has neither. This helper holds the lock
instead, with the lock the operating system itself gives a file (flock on Linux and macOS, a byte-range
lock on Windows), which has the one property everything here depends on:

    A LOCK ENDS WHEN ITS PROCESS ENDS, however it ends. Nobody has to clean up after a crash.

    land-lock.py hold PATH [--ready FILE] [--waiting FILE]
        Takes the lock on PATH and keeps it until its own standard input closes. land.sh starts it with
        its input on a pipe that only land.sh holds open, so the lock is released the moment land.sh
        exits, is killed, or closes that pipe on purpose. --ready FILE is created once the lock is held;
        --waiting FILE when someone else held it and this had to wait. If the input closes first, it
        leaves without ever taking the lock.

    land-lock.py run [--timeout SECONDS] PATH -- COMMAND [ARG...]
        Takes the lock, runs the command, releases it; exits with the command's status. While it waits
        a file PATH.waiting.<pid> exists. Exit 75 when the lock could not be had in time (default 300 s).

    land-lock.py held PATH...
        Prints each PATH whose lock some live process holds, one per line. That is how a landing is known
        to be alive: each one holds the lock on its own `<entry>.alive` file for as long as it runs, so a
        number in a queue entry that now belongs to an unrelated process cannot be mistaken for it.

    land-lock.py --selftest

Other scripts here use `locked(path)` from this file to append to a shared file one writer at a time.
"""
import contextlib
import os
import subprocess
import sys
import tempfile
import threading
import time

POLL = 0.1


def open_lock_file(path):
    return os.open(path, os.O_RDWR | os.O_CREAT, 0o644)


if os.name == "nt":
    import msvcrt

    def try_lock(fd):
        """True when this process now holds the lock; False when another does."""
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)      # the first byte stands for the whole file
            return True
        except OSError:
            return False

    def unlock(fd):
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
else:
    import fcntl

    def try_lock(fd):
        """True when this process now holds the lock; False when another does."""
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def unlock(fd):
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


def touch(path):
    if path:
        with open(path, "w"):
            pass


def wait_for_lock(fd, gave_up, on_wait=None):
    """Takes the lock, trying again every POLL seconds until `gave_up()` says stop. True when it is held."""
    waited = False
    while not try_lock(fd):
        if gave_up():
            return False
        if not waited and on_wait:
            on_wait()
        waited = True
        time.sleep(POLL)
    return True


@contextlib.contextmanager
def locked(path, timeout=60.0):
    """Holds the lock on `path` for the body. Raises TimeoutError when it cannot be had in `timeout` seconds."""
    fd = open_lock_file(path)
    try:
        deadline = time.monotonic() + timeout
        if not wait_for_lock(fd, lambda: time.monotonic() > deadline):
            raise TimeoutError(f"the lock on {path} was not free within {timeout:.0f} s")
        try:
            yield
        finally:
            unlock(fd)
    finally:
        os.close(fd)


def is_held(path):
    """Whether some live process holds the lock on `path`. A file that is not there is held by nobody."""
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return False
    try:
        if try_lock(fd):
            unlock(fd)
            return False
        return True
    finally:
        os.close(fd)


def cmd_hold(args):
    ready = waiting = None
    rest = []
    i = 0
    while i < len(args):
        if args[i] == "--ready" and i + 1 < len(args):
            ready, i = args[i + 1], i + 2
        elif args[i] == "--waiting" and i + 1 < len(args):
            waiting, i = args[i + 1], i + 2
        else:
            rest.append(args[i])
            i += 1
    if len(rest) != 1:
        return usage()
    closed = threading.Event()

    def watch_input():
        try:
            while sys.stdin.buffer.read(4096):
                pass
        except (OSError, ValueError):
            pass
        closed.set()

    threading.Thread(target=watch_input, daemon=True).start()
    fd = open_lock_file(rest[0])
    if not wait_for_lock(fd, closed.is_set, lambda: touch(waiting)):
        return 0                      # whoever asked is gone: there is nobody to hold it for
    touch(ready)
    closed.wait()
    return 0                          # the process ends here, and the lock with it


def cmd_run(args):
    timeout = 300.0
    if len(args) >= 2 and args[0] == "--timeout":
        try:
            timeout = float(args[1])
        except ValueError:
            return usage()
        args = args[2:]
    if len(args) < 3 or args[1] != "--":
        return usage()
    path, command = args[0], args[2:]
    mark = f"{path}.waiting.{os.getpid()}"
    fd = open_lock_file(path)
    deadline = time.monotonic() + timeout
    try:
        if not wait_for_lock(fd, lambda: time.monotonic() > deadline, lambda: touch(mark)):
            print(f"[land-lock] the lock on {path} was not free within {timeout:.0f} s", file=sys.stderr)
            return 75
    finally:
        with contextlib.suppress(OSError):
            os.remove(mark)
    try:
        return subprocess.run(command).returncode
    except OSError as e:
        print(f"[land-lock] could not run {command[0]}: {e}", file=sys.stderr)
        return 127


def cmd_held(args):
    for path in args:
        if is_held(path):
            print(path)
    return 0


def usage():
    print(__doc__.split("\n\n")[2] if False else "usage: land-lock.py hold PATH [--ready F] [--waiting F] | run [--timeout S] PATH -- CMD... | held PATH... | --selftest",
          file=sys.stderr)
    return 2


def selftest():
    fails = 0

    def check(name, got, want):
        nonlocal fails
        if got != want:
            fails += 1
        print(f"{'ok  ' if got == want else 'FAIL'}  {name}" + ("" if got == want else f"  (got {got!r}, wanted {want!r})"))

    me = [sys.executable, os.path.abspath(__file__)]
    with tempfile.TemporaryDirectory() as d:
        lock, ready, waiting = (os.path.join(d, n) for n in ("the.lock", "ready", "waiting"))

        def held():
            return subprocess.run(me + ["held", lock], capture_output=True, text=True).stdout.split() == [lock]

        def until(condition, seconds=20):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if condition():
                    return True
                time.sleep(0.05)
            return False

        check("a lock nobody holds is not held", held(), False)
        check("a file that is not there is held by nobody", is_held(os.path.join(d, "absent")), False)

        holder = subprocess.Popen(me + ["hold", lock, "--ready", ready], stdin=subprocess.PIPE)
        check("hold: the ready file appears", until(lambda: os.path.exists(ready)), True)
        check("hold: another process sees it held", held(), True)

        second = subprocess.Popen(me + ["hold", lock, "--ready", ready + "2", "--waiting", waiting], stdin=subprocess.PIPE)
        check("a second holder says it is waiting", until(lambda: os.path.exists(waiting)), True)
        check("...and does not get the lock", os.path.exists(ready + "2"), False)

        slow = subprocess.run(me + ["run", "--timeout", "0.5", lock, "--", sys.executable, "-c", "print('ran')"], capture_output=True, text=True)
        check("run: gives up with 75 when the lock is not free in time", (slow.returncode, slow.stdout), (75, ""))

        holder.stdin.close()
        check("closing its input ends the holder", holder.wait(20), 0)
        check("...and the waiter gets the lock", until(lambda: os.path.exists(ready + "2")), True)
        check("still held, by the second", held(), True)

        second.kill()                     # killed outright: no handler runs, nothing is cleaned up
        second.wait(20)
        check("a killed holder's lock is free", until(lambda: not held()), True)

        ran = subprocess.run(me + ["run", lock, "--", sys.executable, "-c", "import sys; print('ran'); sys.exit(7)"], capture_output=True, text=True)
        check("run: runs the command under the lock and returns its status", (ran.returncode, ran.stdout.strip()), (7, "ran"))
        check("run: the lock is free afterwards", held(), False)

        gone = subprocess.Popen(me + ["hold", lock, "--ready", ready + "3"], stdin=subprocess.PIPE)
        until(lambda: os.path.exists(ready + "3"))
        waiter = subprocess.Popen(me + ["hold", lock, "--ready", ready + "4"], stdin=subprocess.PIPE)
        time.sleep(0.3)
        waiter.stdin.close()
        check("a waiter whose input closes leaves without the lock", (waiter.wait(20), os.path.exists(ready + "4")), (0, False))
        gone.stdin.close()
        gone.wait(20)

        with locked(lock):
            check("locked(): held inside the body", held(), True)
        check("locked(): free after it", held(), False)

        counter = os.path.join(d, "counter")
        with open(counter, "w") as f:
            f.write("0")
        bump = ("import sys; sys.argv = ['x']; import importlib.util as u; s = u.spec_from_file_location('ll', r'%s'); m = u.module_from_spec(s); s.loader.exec_module(m)\n"
                "for _ in range(25):\n"
                "    with m.locked(r'%s'):\n"
                "        n = int(open(r'%s').read()); open(r'%s', 'w').write(str(n + 1))\n") % (os.path.abspath(__file__), lock, counter, counter)
        workers = [subprocess.Popen([sys.executable, "-c", bump]) for _ in range(4)]
        codes = [w.wait(120) for w in workers]
        check("four processes taking turns lose no update", (codes, open(counter).read()), ([0, 0, 0, 0], "100"))

    print("[land-lock] all passed" if not fails else f"[land-lock] {fails} failed")
    return 1 if fails else 0


def main(argv):
    if argv[1:] == ["--selftest"]:
        return selftest()
    commands = {"hold": cmd_hold, "run": cmd_run, "held": cmd_held}
    if len(argv) < 2 or argv[1] not in commands:
        return usage()
    return commands[argv[1]](argv[2:])


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):      # LF on every platform: bash reads this output
        _stream.reconfigure(newline="\n")
    sys.exit(main(sys.argv))
