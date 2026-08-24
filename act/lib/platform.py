"""OS seam — the generic OS-specific effects behind one thin choke point.

Four concerns in the python tree are generic enough to port (the full audit
lives in docs/PORTING.md): firing a user notification, opening a path with
the system file handler, listing the user's background services, and the
final rename of an atomic write. The darwin implementations delegate to the
exact commands this codebase always ran (osascript / open / launchctl);
linux gets the cheap honest equivalent where one exists (notify-send,
xdg-open) and a truthful empty result where none does yet; windows uses the
OS that is always present (PowerShell toast, schtasks, os.startfile) with no
pip dependency.

NOT here on purpose:
  - anything already portable: claude / git / gh subprocess calls. Their
    ARGUMENTS are portable; the one thing that is not is whether spawning them
    pops a console window on the desktop, which ``no_window()`` below answers
    for every call site in one place.

The three *effect* functions are best-effort and NEVER raise — a failed
notification or reveal must not break the daemon loop (the posture
act/lib/notify.py always had). ``runner`` is the injectable subprocess runner
used by tests.

``atomic_replace`` is the deliberate exception: it is the commit step of a
durable write, so a swallowed failure would mean silent data loss. It
retries the Windows-only sharing race and otherwise re-raises unchanged.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Callable, List, Optional

Runner = Callable[[List[str], float], "subprocess.CompletedProcess"]

# Best-effort native Windows toast with NO pip dependency: drive the built-in
# WinRT ToastNotificationManager through PowerShell (the OS ships it). Attributed
# to PowerShell's registered AppUserModelID so it shows without our own app
# being installed/registered — a BurntToast-free path. If WinRT is unavailable
# (older Windows / Server Core), the script throws, the runner returns nonzero,
# and notify_user honestly returns False (Slack self-DM + the web dashboard
# badge still cover the user). @TITLE@/@BODY@ are filled by string replacement,
# each already escaped for a PowerShell single-quoted string (doubled quotes).
_WINDOWS_TOAST_PS = (
    "$ErrorActionPreference='Stop';"
    "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,"
    "ContentType=WindowsRuntime]|Out-Null;"
    "$AppId='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
    "$tpl=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
    "$n=$tpl.GetElementsByTagName('text');"
    "$n.Item(0).AppendChild($tpl.CreateTextNode('@TITLE@'))|Out-Null;"
    "$n.Item(1).AppendChild($tpl.CreateTextNode('@BODY@'))|Out-Null;"
    "$toast=[Windows.UI.Notifications.ToastNotification]::new($tpl);"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($AppId).Show($toast)"
)


# Windows sharing-race retry budget for atomic_replace: first retry immediate,
# then linear backoff, 2ms * (1..28) ≈ 0.81s of total patience before giving
# up loudly. The contention window is microseconds, so an uncontended call
# retries zero times.
#
# The budget is measured, not guessed. Under the deliberately pathological
# tests/test_install_report.py::ConcurrentWriteTestCase — 3 writer threads,
# 75 replaces of a 20KB payload, against a reader looping with no sleep at all
# (~1800 reads/sec, so the destination is open almost continuously) — the
# worst single call needed 15 attempts and the distribution peaked at 7-9.
# 30 leaves 2x headroom over a load no real caller produces: production
# readers (act.doctor, the web dashboard) poll on a human timescale.
_REPLACE_ATTEMPTS = 30
_REPLACE_BACKOFF_S = 0.002


def is_darwin() -> bool:
    return sys.platform == "darwin"


def is_windows() -> bool:
    return sys.platform.startswith("win")


# CreateProcess dwCreationFlags CREATE_NO_WINDOW (winbase.h). NOT exported by
# CPython's subprocess on every version we support, so it is spelled out here
# rather than imported.
CREATE_NO_WINDOW = 0x08000000


def no_window() -> dict:
    """subprocess kwargs that keep a child from allocating a console window.

    On Windows, "does a console window appear" is decided by the CHILD's PE
    subsystem, not by whether its output is redirected. ``claude.exe``,
    ``git.exe``, ``gh.exe`` and ``python.exe`` are all console-subsystem
    programs, so when a parent that owns no console spawns one, Windows
    allocates a brand-new console *for it* — and a console it allocated is a
    visible window. That is exactly the state the scheduled tasks run in
    (``pythonw.exe``, GUI subsystem, deliberately console-free), so every
    claude/git/gh call the daemons make used to flash a black window on the
    desktop. With the radars repeating every 3/5/30 minutes, forever.

    CREATE_NO_WINDOW says "run it with a console, but do not give that console
    a window". It is safe to apply blindly HERE because every subprocess call
    in this tree is fully redirected (``capture_output=True``, or explicit
    ``stdout=``/``stderr=``/``stdin=DEVNULL``): no caller reads a child's
    output off an inherited terminal, so suppressing the window cannot hide
    anything a human would otherwise have seen. tests/test_no_console_window.py
    enforces both halves of that invariant.

    Returns ``{}`` off Windows: ``creationflags`` is Windows-only and a
    non-zero value raises ValueError on POSIX.
    """
    return {"creationflags": CREATE_NO_WINDOW} if is_windows() else {}


def _run(argv: List[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, errors="replace",
                          timeout=timeout, **no_window())


def atomic_replace(src, dst, attempts: int = _REPLACE_ATTEMPTS,
                   backoff: float = _REPLACE_BACKOFF_S) -> None:
    """The commit step of a ``.tmp`` + rename atomic write. Raises on failure.

    POSIX ``rename(2)`` over an existing destination always succeeds, so every
    atomic writer in this tree was written assuming ``os.replace`` cannot lose
    a race. On Windows it can: ``MoveFileEx`` needs DELETE access to ``dst``,
    and CPython's ``open()`` does not pass ``FILE_SHARE_DELETE``, so the call
    raises PermissionError (ERROR_ACCESS_DENIED / ERROR_SHARING_VIOLATION)
    whenever anything else holds the destination open — a second writer
    mid-replace, a reader that happened to be mid-``read_text``, or Windows
    Defender scanning the file that was just written. Confirmed by
    tests/test_install_report.py::ConcurrentWriteTestCase, where all three
    writer threads died with PermissionError before this retry existed.

    The window is microseconds, so a bounded retry closes it. Only
    PermissionError is retried, and the last one is re-raised UNCHANGED — an
    atomic write that silently gave up would be worse than a crash, so this
    is the one function in this module that is allowed to raise.

    On POSIX this is a straight ``os.replace``: EACCES there is a real
    permission problem no amount of retrying fixes, so the loop is skipped
    and behavior stays byte-identical to before.
    """
    if not is_windows():
        os.replace(src, dst)
        return
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            if i:                     # first retry is immediate: the usual
                time.sleep(backoff * i)   # window is microseconds long


def notify_user(title: str, body: str, subtitle: Optional[str] = None,
                runner: Optional[Runner] = None) -> bool:
    """Fire a native user notification. True on success, never raises.

    darwin: osascript ``display notification``. linux: notify-send when
    present (desktop sessions; headless boxes just return False). windows:
    a WinRT toast via PowerShell (no pip dep; _WINDOWS_TOAST_PS). Other OSes:
    False until a port lands (docs/PORTING.md).
    """
    if is_darwin():
        def esc(s: str) -> str:
            return str(s).replace("\\", "\\\\").replace('"', '\\"')

        script = f'display notification "{esc(body)}" with title "{esc(title)}"'
        if subtitle:
            script += f' subtitle "{esc(subtitle)}"'
        argv = ["osascript", "-e", script]
    elif is_windows():
        # PowerShell single-quoted strings take everything literally; the only
        # metacharacter is the quote itself, escaped by doubling it.
        def psq(s) -> str:
            return str(s).replace("'", "''")

        text = f"{subtitle}\n{body}" if subtitle else str(body)
        script = (_WINDOWS_TOAST_PS
                  .replace("@TITLE@", psq(title))
                  .replace("@BODY@", psq(text)))
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    elif sys.platform.startswith("linux"):
        text = f"{subtitle}\n{body}" if subtitle else str(body)
        argv = ["notify-send", str(title), text]
    else:
        return False
    try:
        return (runner or _run)(argv, 10).returncode == 0
    except Exception:  # noqa: BLE001 - a notification must never break a caller
        return False


def open_path(path, runner: Optional[Runner] = None) -> bool:
    """Open ``path`` with the OS default handler / file manager. Never raises.

    darwin: open(1) — a directory reveals in Finder, a ``.command`` file runs
    in Terminal.app (the act.ai_fix flow). linux: xdg-open. windows:
    os.startfile.
    """
    p = str(path)
    if sys.platform.startswith("win"):
        try:
            os.startfile(p)  # noqa: S606 # nosec B606 - the whole point of this function
            return True
        except Exception:  # noqa: BLE001
            return False
    argv = ["open", p] if is_darwin() else ["xdg-open", p]
    try:
        return (runner or _run)(argv, 15).returncode == 0
    except Exception:  # noqa: BLE001
        return False


# Windows task listing, in the LIST shape act.doctor parses, but built from
# Get-ScheduledTask instead of `schtasks /query /fo LIST /v`.
#
# schtasks LOCALIZES its field names. On this machine (Chinese Windows) the
# blocks come back as "任务名: \ZelinAIAssistant\actd" — the VALUES are right,
# the KEYS are translated — so a parser looking for "TaskName" builds an empty
# table and doctor reports all six tasks "not registered with Task Scheduler"
# while they are demonstrably running. Silent, total, and invisible to any
# en-US CI runner.
#
# The ScheduledTasks cmdlets return objects: property names are part of the
# API, and State is an enum whose member names (Ready/Running/Disabled/
# Queued/Unknown) are identical in every UI language. Emitting the same
# "Field: Value" blocks keeps act.doctor's parser and the schtasks vocabulary
# it already speaks, and buys locale independence underneath.
_WINDOWS_TASKS_PS = (
    "$ErrorActionPreference='Stop';"
    "Get-ScheduledTask | ForEach-Object {"
    "  'TaskName: ' + $_.TaskPath + $_.TaskName;"
    "  'Status: ' + $_.State;"
    "  '' }"
)


def _windows_service_list(runner: Runner) -> str:
    """Get-ScheduledTask rendered as LIST blocks; schtasks if that fails.

    The fallback matters on a box where the ScheduledTasks module is absent
    (Server Core, very old builds): localized keys are still better than no
    listing at all, and on an English box the fallback is exactly correct.
    """
    try:
        proc = runner(["powershell", "-NoProfile", "-NonInteractive",
                       "-Command", _WINDOWS_TASKS_PS], 30)
        out = proc.stdout or ""
        if "TaskName:" in out:
            return out
    except Exception:  # noqa: BLE001 - fall through to schtasks
        pass
    proc = runner(["schtasks", "/query", "/fo", "LIST", "/v"], 10)
    return (proc.stdout or "") + (proc.stderr or "")


def service_list_text(runner: Optional[Runner] = None) -> str:
    """The user-session service table as raw text. Never raises.

    darwin: ``launchctl list`` (columns: PID / last exit status / label).
    linux: ``systemctl --user list-units --type=service,timer`` (columns:
    UNIT / LOAD / ACTIVE / SUB / DESCRIPTION). windows: one ``TaskName:`` /
    ``Status:`` block per task, the shape ``schtasks /query /fo LIST /v``
    produces, built from Get-ScheduledTask so the field names cannot be
    translated out from under the parser (see _WINDOWS_TASKS_PS).
    act.doctor parses whichever format the current OS produces to tell
    "running" from "loaded but crashing/failed" from "not registered", and
    (as on macOS/linux, where launchctl/systemctl list every label/unit) filters
    the full listing down to OUR tasks by their ``\\ZelinAIAssistant\\`` prefix.
    ``--all`` keeps cleanly-stopped units visible (so doctor can tell "inactive"
    from "never installed") and ``--no-legend``/``--no-pager`` keep the output
    to just the unit rows. Other OSes return "" (doctor then honestly reports
    the agents as not registered); see docs/PORTING.md.
    """
    run = runner or _run
    try:
        if is_windows():
            return _windows_service_list(run)
        if is_darwin():
            argv = ["launchctl", "list"]
        elif sys.platform.startswith("linux"):
            argv = ["systemctl", "--user", "list-units", "--type=service,timer",
                    "--all", "--no-legend", "--no-pager"]
        else:
            return ""
        proc = run(argv, 10)
        return (proc.stdout or "") + (proc.stderr or "")
    except Exception:  # noqa: BLE001
        return ""
