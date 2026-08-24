"""Console-free entry point for the Windows scheduled tasks.

Task Scheduler has no per-task environment, so the tasks used to run

    powershell.exe -Command "$env:AIASSISTANT_HOME=...; $env:PATH=...; & python.exe -m act.actd"

purely to set two variables. That works, but powershell.exe and python.exe are
both CONSOLE-subsystem programs, so every fire pops a black window on the
user's desktop. With the radars repeating every 3/5/30 minutes that is a
window flashing several times an hour, forever — the single most visible thing
about running this on Windows, and the reason the tasks felt like malware.

``pythonw.exe`` is the same interpreter built against the GUI subsystem: no
console is ever allocated, so nothing can flash. It cannot run the powershell
one-liner though, so the environment setup moves here — the two assignments
the wrapper existed for, done in Python before the real module starts.

Usage (what act/tasksched/*.xml renders):

    pythonw.exe -m act.lib.winlaunch <home> <claude_bin_dir> <module> [args...]

``<claude_bin_dir>`` is prepended to PATH exactly as the powershell wrapper
did — the "an outdated claude shadowed the new one" guard the launchd plists
and systemd units also carry.

THE OTHER HALF: pythonw has no console, so CPython gives it no standard
streams at all — ``sys.stdout`` and ``sys.stderr`` are literally ``None``, and
the first ``print()`` anywhere in the target dies with

    AttributeError: 'NoneType' object has no attribute 'write'

That is not theoretical: act.webui prints its URL between ``make_server()``
and ``serve_forever()``, so the first pythonw build of this launcher left port
8787 in LISTEN with nothing behind it — the socket was bound, then the process
died before it ever served a request. So the streams are re-pointed at a log
file here, mirroring what launchd does natively for macOS with
StandardOutPath/StandardErrorPath (``state/<name>.launchd.log``). Windows gets
``state/<name>.tasksched.log``, and the daemons finally have the logs Task
Scheduler never gave them.

Deliberately dependency-free (stdlib only, no act.lib.config import) so that a
failure in this module can never be a failure to configure: if the target
cannot start, the traceback lands in the log and the task's Last Run Result is
nonzero, rather than the task silently doing nothing.
"""
from __future__ import annotations

import os
import runpy
import sys
from typing import List, Optional

# One generation of rotation, then overwrite. launchd/systemd logs grow
# unbounded on the other two platforms, but the Windows keepalive retries a
# dead daemon every minute (MultipleInstancesPolicy=IgnoreNew makes that a
# no-op while it is alive), so a crash-looping target here writes a traceback
# a minute — unbounded growth with a pump attached. 4MB of tracebacks is far
# more history than anyone reads, and the .1 file keeps the FIRST failure
# around after the rotation, which is the one that explains the rest.
LOG_MAX_BYTES = 4 * 1024 * 1024


def log_name(module: str) -> str:
    """``act.radar_gmail`` -> ``radar_gmail.tasksched.log``.

    Derived from the module rather than the task leaf so the file says which
    code actually ran; the two differ (task ``gmail-radar`` runs
    ``act.radar_gmail``).
    """
    leaf = module.rsplit(".", 1)[-1] or module
    return leaf + ".tasksched.log"


def _rotate(path: str) -> None:
    try:
        if os.path.getsize(path) < LOG_MAX_BYTES:
            return
        prev = path + ".1"
        if os.path.exists(prev):
            os.remove(prev)
        os.replace(path, prev)
    except OSError:
        pass  # a log we cannot rotate is still a log we can append to


def redirect_streams(home: str, module: str):
    """Point sys.stdout/stderr at the task log; stdin at the null device.

    Returns the opened log stream (or None if even the fallback failed). Also
    dup2s the real fds where possible so a child process that is NOT fully
    redirected still has somewhere to write instead of inheriting an invalid
    handle.
    """
    path = os.path.join(home, "state", log_name(module))
    stream = None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _rotate(path)
        # line-buffered: a hard crash must not swallow the tail that explains it
        stream = open(path, "a", buffering=1, encoding="utf-8", errors="replace")
    except OSError:
        try:
            stream = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            return None

    sys.stdout = stream
    sys.stderr = stream
    try:
        sys.stdin = open(os.devnull, "r", encoding="utf-8")
    except OSError:
        pass

    # Best-effort: give fds 1/2 a real destination too. Under pythonw they are
    # invalid handles, and os.dup2 onto them raises on some Windows builds —
    # the sys.* rebinding above is what actually matters, this is a bonus.
    try:
        fd = stream.fileno()
        os.dup2(fd, 1)
        os.dup2(fd, 2)
    except (OSError, ValueError, AttributeError):
        pass
    return stream


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 3:
        msg = ("usage: pythonw -m act.lib.winlaunch <home> <claude_bin_dir> "
               "<module> [args...]\n")
        if sys.stderr is not None:      # None under pythonw — see the docstring
            sys.stderr.write(msg)
        return 2
    home, claude_bin_dir, module = args[0], args[1], args[2]
    rest = args[3:]

    os.environ["AIASSISTANT_HOME"] = home
    if claude_bin_dir:
        current = os.environ.get("PATH", "")
        os.environ["PATH"] = (claude_bin_dir.rstrip(os.pathsep) + os.pathsep
                              + current) if current else claude_bin_dir

    redirect_streams(home, module)

    # the target parses sys.argv itself (radars take --once); argv[0] is
    # conventionally the program name, so hand it the module.
    sys.argv = [module] + rest
    runpy.run_module(module, run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
