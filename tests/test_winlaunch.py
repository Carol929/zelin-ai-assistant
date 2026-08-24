"""act/lib/winlaunch.py — the console-free entry point the Windows tasks use.

Pure stdlib string/file work, so these run green on every CI runner, not just
Windows. What they pin is the pair of things the launcher exists for:

  * the environment the powershell wrapper used to set (AIASSISTANT_HOME, and
    the login-shell claude dir FIRST on PATH — the "an outdated claude
    shadowed the new one" guard);
  * the standard streams, which under pythonw.exe are ``None`` rather than
    closed. The regression that motivated the whole file: act.webui prints its
    URL between make_server() and serve_forever(), so under the first pythonw
    build port 8787 sat in LISTEN with a dead process behind it. Nothing in
    the log, nothing on screen, "the port is listening but the page won't
    open".
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import TMP_HOME  # noqa: F401 - ensures the sandbox env is set first

from act.lib import winlaunch


class _Streams:
    """Save/restore the real streams around a redirect_streams() call.

    Both layers, because redirect_streams touches both: the sys.* objects AND
    file descriptors 1/2 (it dup2s the log over them so a child process that
    is not fully redirected still has somewhere to write). Restoring only the
    sys.* objects is not enough — the runner's own sys.stderr keeps writing to
    fd 2, which now points at the fixture log, and the whole run reports two
    dots and nothing else. Learned the hard way.
    """

    def __enter__(self):
        self._saved = (sys.stdout, sys.stderr, sys.stdin)
        self._fds = {}
        for fd in (1, 2):
            try:
                self._fds[fd] = os.dup(fd)
            except OSError:      # already invalid (a real pythonw run)
                pass
        return self

    def __exit__(self, *exc):
        for s in (sys.stdout, sys.stderr, sys.stdin):
            if s not in self._saved:
                try:
                    s.close()
                except Exception:  # noqa: BLE001 - teardown must never mask a failure
                    pass
        sys.stdout, sys.stderr, sys.stdin = self._saved
        for fd, saved in self._fds.items():
            try:
                os.dup2(saved, fd)
            finally:
                os.close(saved)
        return False


class LogNameTestCase(unittest.TestCase):
    def test_module_tail_becomes_the_log_name(self):
        self.assertEqual(winlaunch.log_name("act.actd"), "actd.tasksched.log")
        self.assertEqual(winlaunch.log_name("act.webui"), "webui.tasksched.log")
        # the task leaf is gmail-radar; the MODULE is what actually ran
        self.assertEqual(winlaunch.log_name("act.radar_gmail"),
                         "radar_gmail.tasksched.log")

    def test_dotless_module_survives(self):
        self.assertEqual(winlaunch.log_name("actd"), "actd.tasksched.log")


class RedirectStreamsTestCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir=TMP_HOME, prefix="winlaunch-")

    def _log(self, module="act.webui"):
        return Path(self.home) / "state" / winlaunch.log_name(module)

    def test_stdout_and_stderr_both_land_in_the_task_log(self):
        with _Streams():
            winlaunch.redirect_streams(self.home, "act.webui")
            print("to stdout")
            print("to stderr", file=sys.stderr)
        text = self._log().read_text(encoding="utf-8")
        self.assertIn("to stdout", text)
        self.assertIn("to stderr", text)

    def test_print_works_when_the_streams_started_out_none(self):
        """The exact pythonw state: sys.stdout IS None, and the first print()
        in the target raises AttributeError before it can serve anything."""
        with _Streams():
            sys.stdout = None
            sys.stderr = None
            winlaunch.redirect_streams(self.home, "act.webui")
            self.assertIsNotNone(sys.stdout)
            print("http://127.0.0.1:8787")     # this used to kill the daemon
        self.assertIn("8787", self._log().read_text(encoding="utf-8"))

    def test_state_dir_is_created_when_missing(self):
        self.assertFalse((Path(self.home) / "state").exists())
        with _Streams():
            winlaunch.redirect_streams(self.home, "act.actd")
            print("x")
        self.assertTrue(self._log("act.actd").is_file())

    def test_appends_rather_than_truncating(self):
        for line in ("first run", "second run"):
            with _Streams():
                winlaunch.redirect_streams(self.home, "act.actd")
                print(line)
        text = self._log("act.actd").read_text(encoding="utf-8")
        self.assertIn("first run", text)
        self.assertIn("second run", text)

    def test_stdin_reads_eof_instead_of_raising(self):
        with _Streams():
            winlaunch.redirect_streams(self.home, "act.actd")
            self.assertEqual(sys.stdin.read(), "")

    def test_unwritable_home_falls_back_instead_of_killing_the_task(self):
        with _Streams():
            with mock.patch.object(winlaunch.os, "makedirs",
                                   side_effect=OSError("denied")):
                stream = winlaunch.redirect_streams(self.home, "act.actd")
            self.assertIsNotNone(stream)
            print("swallowed, but nothing raised")

    def test_rotates_one_generation_past_the_cap(self):
        log = self._log("act.actd")
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("O" * (winlaunch.LOG_MAX_BYTES + 1), encoding="utf-8")
        with _Streams():
            winlaunch.redirect_streams(self.home, "act.actd")
            print("after rotation")
        # the FIRST failure is the one that explains the rest, so it is kept
        self.assertTrue(Path(str(log) + ".1").is_file())
        self.assertEqual(log.read_text(encoding="utf-8").strip(), "after rotation")

    def test_does_not_rotate_below_the_cap(self):
        log = self._log("act.actd")
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("small\n", encoding="utf-8")
        with _Streams():
            winlaunch.redirect_streams(self.home, "act.actd")
            print("more")
        self.assertFalse(Path(str(log) + ".1").exists())
        self.assertIn("small", log.read_text(encoding="utf-8"))


class MainTestCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir=TMP_HOME, prefix="winlaunch-main-")
        self.env = mock.patch.dict(os.environ, {"PATH": "/pre-existing"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.ran = []
        self.run_module = mock.patch.object(
            winlaunch.runpy, "run_module",
            side_effect=lambda m, run_name=None: self.ran.append((m, list(sys.argv))))
        self.run_module.start()
        self.addCleanup(self.run_module.stop)

    def _main(self, *args):
        with _Streams():
            return winlaunch.main([self.home, r"C:\Users\Friend\.local\bin", *args])

    def test_sets_home_and_prepends_claude_dir_to_path(self):
        self.assertEqual(self._main("act.actd"), 0)
        self.assertEqual(os.environ["AIASSISTANT_HOME"], self.home)
        self.assertTrue(os.environ["PATH"].startswith(
            r"C:\Users\Friend\.local\bin" + os.pathsep))
        self.assertIn("/pre-existing", os.environ["PATH"])

    def test_target_module_is_run_as_main_with_its_own_argv(self):
        self._main("act.radar_gmail", "--once")
        self.assertEqual(self.ran, [("act.radar_gmail",
                                     ["act.radar_gmail", "--once"])])

    def test_empty_claude_dir_leaves_path_alone(self):
        with _Streams():
            winlaunch.main([self.home, "", "act.actd"])
        self.assertEqual(os.environ["PATH"], "/pre-existing")

    def test_too_few_arguments_is_a_nonzero_exit_not_a_crash(self):
        with _Streams():
            sys.stderr = None            # pythonw: writing usage must not raise
            self.assertEqual(winlaunch.main([self.home, ""]), 2)
        self.assertEqual(self.ran, [])

    def test_streams_are_redirected_before_the_target_starts(self):
        """Ordering matters: a target that prints on its first line (act.webui)
        must already have somewhere to print to."""
        seen = {}
        with mock.patch.object(
                winlaunch.runpy, "run_module",
                side_effect=lambda m, run_name=None: seen.update(
                    out=sys.stdout, none=sys.stdout is None)):
            with _Streams():
                sys.stdout = None
                winlaunch.main([self.home, "", "act.webui"])
        self.assertFalse(seen["none"])
        self.assertEqual(Path(seen["out"].name).name, "webui.tasksched.log")


if __name__ == "__main__":
    unittest.main()
