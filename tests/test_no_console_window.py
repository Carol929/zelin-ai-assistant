"""No subprocess call in act/ may pop a console window on Windows.

The symptom this pins is the one a user notices before any feature: black
windows flashing on the desktop, several times an hour, forever. The cause is
structural rather than local — on Windows a console window appears because of
the CHILD's PE subsystem, not because of anything the parent asked for. The
scheduled tasks run under ``pythonw.exe`` (GUI subsystem, no console by
design, see act/lib/winlaunch.py), so every ``claude.exe`` / ``git.exe`` /
``gh.exe`` they spawn made Windows allocate a fresh console *for that child* —
and an allocated console is a visible window. Redirecting the child's output
does not suppress it; only CREATE_NO_WINDOW does.

Two invariants, checked by AST over the real tree so a new call site cannot
quietly reintroduce the flashing:

  1. every ``subprocess.run`` / ``subprocess.Popen`` in act/ passes
     ``**platform.no_window()``;
  2. every one of them is fully redirected (``capture_output=True``, or
     explicit ``stdout=``/``stderr=``).

(2) is what makes (1) safe to apply blindly: since no caller in this tree reads
a child's output off an inherited terminal, suppressing the console window can
never hide something a human would otherwise have seen. If a future call site
genuinely needs to hand a terminal to a child, (2) fails first and forces the
decision to be made explicitly rather than discovered on someone's desktop.
"""
import ast
import unittest
from pathlib import Path
from unittest import mock

from tests import TMP_HOME  # noqa: F401 - ensures the sandbox env is set first

from act.lib import platform

ACT_DIR = Path(__file__).resolve().parent.parent / "act"

SPAWNERS = ("run", "Popen", "call", "check_call", "check_output")


def _subprocess_calls():
    """Yield (relpath, lineno, ast.Call) for every subprocess spawn in act/."""
    for path in sorted(ACT_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(ACT_DIR.parent).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if (isinstance(fn, ast.Attribute)
                    and isinstance(fn.value, ast.Name)
                    and fn.value.id == "subprocess"
                    and fn.attr in SPAWNERS):
                yield rel, node.lineno, node


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _has_no_window(call):
    """True if the call passes ``**platform.no_window()`` (or **no_window())."""
    for k in call.keywords:
        if k.arg is not None:
            continue
        v = k.value
        if isinstance(v, ast.Call):
            f = v.func
            if isinstance(f, ast.Attribute) and f.attr == "no_window":
                return True
            if isinstance(f, ast.Name) and f.id == "no_window":
                return True
    return False


class NoWindowKwargEverywhereTestCase(unittest.TestCase):
    def test_at_least_one_call_site_is_scanned(self):
        # a refactor that renames the module or the import style must not make
        # this whole file silently vacuous
        self.assertGreater(len(list(_subprocess_calls())), 20)

    def test_every_subprocess_call_suppresses_the_console_window(self):
        missing = ["%s:%d" % (rel, ln)
                   for rel, ln, call in _subprocess_calls()
                   if not _has_no_window(call)]
        self.assertEqual(
            missing, [],
            "these subprocess calls will flash a console window when the "
            "Windows tasks run them; add **platform.no_window():\n  "
            + "\n  ".join(missing))

    def test_every_subprocess_call_is_fully_redirected(self):
        """The precondition that makes no_window() safe to apply blindly."""
        leaky = []
        for rel, ln, call in _subprocess_calls():
            cap = _kw(call, "capture_output")
            if isinstance(cap, ast.Constant) and cap.value is True:
                continue
            if _kw(call, "stdout") is not None and _kw(call, "stderr") is not None:
                continue
            leaky.append("%s:%d" % (rel, ln))
        self.assertEqual(
            leaky, [],
            "these subprocess calls inherit the parent's stdio, so "
            "**platform.no_window() would hide output a human might read. "
            "Redirect them, or justify the exception here:\n  "
            + "\n  ".join(leaky))


class NoWindowHelperTestCase(unittest.TestCase):
    def test_windows_gets_create_no_window(self):
        with mock.patch.object(platform, "is_windows", lambda: True):
            self.assertEqual(platform.no_window(),
                             {"creationflags": platform.CREATE_NO_WINDOW})

    def test_posix_gets_nothing(self):
        # creationflags is Windows-only: a non-zero value raises ValueError on
        # POSIX, so the mac/linux answer has to be an EMPTY dict, not 0.
        with mock.patch.object(platform, "is_windows", lambda: False):
            self.assertEqual(platform.no_window(), {})

    def test_flag_value_is_the_documented_win32_constant(self):
        self.assertEqual(platform.CREATE_NO_WINDOW, 0x08000000)

    def test_kwargs_are_accepted_by_a_real_subprocess_call(self):
        """Cheap end-to-end: whatever this platform returns must actually be
        passable to subprocess, on every platform."""
        import subprocess
        import sys
        proc = subprocess.run([sys.executable, "-c", "print('ok')"],
                              capture_output=True, text=True, timeout=60,
                              **platform.no_window())
        self.assertEqual(proc.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
