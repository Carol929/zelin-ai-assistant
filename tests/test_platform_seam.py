"""act/lib/platform.py — the Linux + Windows service-manager + notification seam.

Companion to tests/test_platform.py; this file focuses on the parts a Linux /
Windows port hangs off (docs/LINUX.md, docs/WINDOWS.md):

  * service_list_text() shells `systemctl --user list-units` (Linux) /
    `Get-ScheduledTask` (Windows, with a `schtasks /query /fo LIST /v`
    fallback) — the text act.doctor's systemd / schtasks branch parses;
    argv shape + robustness + LOCALE independence pinned here;
  * notify_user() builds the exact `notify-send` argv (Linux) / a
    `powershell` WinRT-toast argv (Windows), and never raises when the binary
    is missing / the runner fails.

All via an injected fake runner — nothing is ever actually spawned, so this is
green on the macOS / ubuntu / windows CI runners alike; the REAL loading of
units/tasks and REAL notify-send/toast firing are friend-tested on a real box
(see the "needs a real machine" sections in docs/LINUX.md, docs/WINDOWS.md).
"""
import subprocess
import unittest
from unittest import mock

from tests import TMP_HOME  # noqa: F401 - ensures the sandbox env is set first

from act.lib import platform


class _FakeRunner:
    """Injectable subprocess runner: records (argv, timeout)."""

    def __init__(self, returncode=0, stdout="", stderr="", raises=None):
        self.calls = []
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.raises = raises

    def __call__(self, argv, timeout):
        self.calls.append((list(argv), timeout))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(args=argv, returncode=self.returncode,
                                           stdout=self.stdout, stderr=self.stderr)


class _ScriptedRunner:
    """Injectable runner that answers per program name.

    service_list_text() on Windows now tries two different commands, so a
    single fixed stdout cannot express "the cmdlet is missing but schtasks
    works" — the exact case the fallback exists for.
    """

    def __init__(self, stdout_by_prog, stderr=None, raises=None):
        self.calls = []
        self._stdout = stdout_by_prog
        self._stderr = stderr or {}
        self._raises = raises or {}

    def __call__(self, argv, timeout):
        self.calls.append((argv, timeout))
        prog = argv[0]
        if prog in self._raises:
            raise self._raises[prog]
        return subprocess.CompletedProcess(
            argv, 0, self._stdout.get(prog, ""), self._stderr.get(prog, ""))


class LinuxServiceListTestCase(unittest.TestCase):
    def setUp(self):
        p = mock.patch("sys.platform", "linux")
        p.start()
        self.addCleanup(p.stop)

    def test_argv_is_systemctl_user_list_units(self):
        runner = _FakeRunner(stdout="unit line\n")
        platform.service_list_text(runner=runner)
        (argv, timeout), = runner.calls
        self.assertEqual(argv, [
            "systemctl", "--user", "list-units", "--type=service,timer",
            "--all", "--no-legend", "--no-pager"])
        self.assertEqual(timeout, 10)

    def test_combines_stdout_and_stderr(self):
        # doctor parses line by line, so both streams must survive
        runner = _FakeRunner(stdout="zelin-actd.service ...\n",
                             stderr="Failed to connect to bus\n")
        out = platform.service_list_text(runner=runner)
        self.assertIn("zelin-actd.service", out)
        self.assertIn("Failed to connect to bus", out)

    def test_missing_systemctl_returns_empty_never_raises(self):
        self.assertEqual(platform.service_list_text(
            runner=_FakeRunner(raises=FileNotFoundError())), "")
        self.assertEqual(platform.service_list_text(
            runner=_FakeRunner(raises=subprocess.TimeoutExpired(
                cmd="systemctl", timeout=10))), "")


class LinuxNotifyTestCase(unittest.TestCase):
    def setUp(self):
        p = mock.patch("sys.platform", "linux")
        p.start()
        self.addCleanup(p.stop)

    def test_notify_send_argv_without_subtitle(self):
        runner = _FakeRunner()
        self.assertTrue(platform.notify_user("标题", "正文", runner=runner))
        (argv, timeout), = runner.calls
        self.assertEqual(argv, ["notify-send", "标题", "正文"])
        self.assertEqual(timeout, 10)

    def test_notify_send_argv_folds_subtitle_into_body(self):
        runner = _FakeRunner()
        platform.notify_user("t", "b", subtitle="s", runner=runner)
        (argv, _), = runner.calls
        self.assertEqual(argv, ["notify-send", "t", "s\nb"])

    def test_missing_notify_send_returns_false_never_raises(self):
        self.assertFalse(platform.notify_user(
            "t", "b", runner=_FakeRunner(raises=FileNotFoundError())))
        self.assertFalse(platform.notify_user(
            "t", "b", runner=_FakeRunner(returncode=1)))


class WindowsServiceListTestCase(unittest.TestCase):
    def setUp(self):
        p = mock.patch("sys.platform", "win32")
        p.start()
        self.addCleanup(p.stop)

    def test_is_windows_true(self):
        self.assertTrue(platform.is_windows())
        self.assertFalse(platform.is_darwin())

    def test_primary_listing_is_get_scheduledtask_not_schtasks(self):
        """schtasks LOCALIZES its field names, and that silently blinded the
        whole Windows service check. On a Chinese box the blocks come back as
        "任务名: \\ZelinAIAssistant\\actd" — right values, translated keys — so
        act.doctor's parser built an empty table and reported all six tasks
        "not registered with Task Scheduler" while they were demonstrably
        running. Nothing on an en-US CI runner can reproduce it.
        Get-ScheduledTask returns objects: property names are API, not UI
        text, and State's members (Ready/Running/Disabled) read the same in
        every UI language."""
        runner = _ScriptedRunner({"powershell": "TaskName: \\ZelinAIAssistant\\actd\n"})
        platform.service_list_text(runner=runner)
        (argv, timeout), = runner.calls
        self.assertEqual(argv[:4],
                         ["powershell", "-NoProfile", "-NonInteractive", "-Command"])
        self.assertIn("Get-ScheduledTask", argv[4])
        self.assertEqual(timeout, 30)

    def test_emitted_blocks_keep_the_schtasks_vocabulary_doctor_parses(self):
        script = platform._WINDOWS_TASKS_PS
        self.assertIn("'TaskName: '", script)
        self.assertIn("'Status: '", script)
        # TaskPath ends in a backslash, so the concatenation is the full task
        # name act.doctor matches on (\\ZelinAIAssistant\\actd)
        self.assertIn("$_.TaskPath + $_.TaskName", script)
        self.assertIn("$_.State", script)

    def test_falls_back_to_schtasks_when_the_cmdlet_is_unavailable(self):
        """Server Core / very old builds have no ScheduledTasks module.
        Localized keys beat no listing at all, and on an English box the
        fallback is exactly right."""
        runner = _ScriptedRunner({
            "powershell": "",       # cmdlet missing: nothing usable
            "schtasks": "TaskName: \\ZelinAIAssistant\\actd\n",
        })
        out = platform.service_list_text(runner=runner)
        self.assertIn("ZelinAIAssistant", out)
        self.assertEqual([c[0][0] for c in runner.calls], ["powershell", "schtasks"])

    def test_falls_back_when_powershell_itself_raises(self):
        runner = _ScriptedRunner(
            {"schtasks": "TaskName: \\ZelinAIAssistant\\actd\n"},
            raises={"powershell": FileNotFoundError()})
        self.assertIn("ZelinAIAssistant", platform.service_list_text(runner=runner))

    def test_combines_stdout_and_stderr_in_the_fallback(self):
        runner = _ScriptedRunner(
            {"powershell": "", "schtasks": "TaskName: \\ZelinAIAssistant\\actd\n"},
            stderr={"schtasks": "WARNING: something\n"})
        out = platform.service_list_text(runner=runner)
        self.assertIn("ZelinAIAssistant", out)
        self.assertIn("WARNING", out)

    def test_both_routes_failing_returns_empty_never_raises(self):
        self.assertEqual(platform.service_list_text(
            runner=_FakeRunner(raises=FileNotFoundError())), "")
        self.assertEqual(platform.service_list_text(
            runner=_FakeRunner(raises=subprocess.TimeoutExpired(
                cmd="schtasks", timeout=10))), "")


class WindowsNotifyTestCase(unittest.TestCase):
    def setUp(self):
        p = mock.patch("sys.platform", "win32")
        p.start()
        self.addCleanup(p.stop)

    def test_powershell_toast_argv_and_payload(self):
        runner = _FakeRunner()
        self.assertTrue(platform.notify_user("标题", "正文", runner=runner))
        (argv, timeout), = runner.calls
        self.assertEqual(argv[:4],
                         ["powershell", "-NoProfile", "-NonInteractive", "-Command"])
        script = argv[4]
        # the WinRT toast API is present, and title/body were injected
        self.assertIn("ToastNotificationManager", script)
        self.assertIn("标题", script)
        self.assertIn("正文", script)
        self.assertEqual(timeout, 10)

    def test_subtitle_folded_into_body(self):
        runner = _FakeRunner()
        platform.notify_user("t", "b", subtitle="s", runner=runner)
        (argv, _), = runner.calls
        self.assertIn("s\nb", argv[4])

    def test_single_quotes_are_escaped_for_powershell(self):
        # a title with a quote must not break out of the PS single-quoted string
        runner = _FakeRunner()
        platform.notify_user("it's", "o'clock", runner=runner)
        (argv, _), = runner.calls
        self.assertIn("it''s", argv[4])
        self.assertIn("o''clock", argv[4])

    def test_toast_failure_returns_false_never_raises(self):
        self.assertFalse(platform.notify_user(
            "t", "b", runner=_FakeRunner(raises=FileNotFoundError())))
        self.assertFalse(platform.notify_user(
            "t", "b", runner=_FakeRunner(returncode=1)))


class _FlakyReplace:
    """os.replace stand-in: raises `exc` for the first `fail_times` calls."""

    def __init__(self, fail_times, exc=None):
        self.calls = []
        self.fail_times = fail_times
        self.exc = exc or PermissionError(13, "Permission denied")

    def __call__(self, src, dst):
        self.calls.append((src, dst))
        if len(self.calls) <= self.fail_times:
            raise self.exc


class AtomicReplaceTestCase(unittest.TestCase):
    """The commit step of every .tmp + rename write in the tree.

    Windows MoveFileEx needs DELETE access to the destination, so it raises
    PermissionError whenever anything else holds it open (a second writer, a
    reader, an antivirus). POSIX rename(2) has no such window. backoff=0
    keeps these instant — the sleep schedule is not what is under test.
    """

    def _win(self):
        p = mock.patch("sys.platform", "win32")
        p.start()
        self.addCleanup(p.stop)

    def test_windows_retries_the_sharing_race_then_succeeds(self):
        self._win()
        fake = _FlakyReplace(fail_times=4)
        with mock.patch("os.replace", fake):
            platform.atomic_replace("a.tmp", "a.json", backoff=0)
        self.assertEqual(len(fake.calls), 5)          # 4 denials, 5th wins
        self.assertEqual(fake.calls[-1], ("a.tmp", "a.json"))

    def test_windows_reraises_unchanged_once_the_budget_is_spent(self):
        # an atomic write that quietly gave up would be silent data loss
        self._win()
        boom = PermissionError(13, "Permission denied")
        fake = _FlakyReplace(fail_times=99, exc=boom)
        with mock.patch("os.replace", fake):
            with self.assertRaises(PermissionError) as caught:
                platform.atomic_replace("a.tmp", "a.json", attempts=6, backoff=0)
        self.assertIs(caught.exception, boom)         # not wrapped, not masked
        self.assertEqual(len(fake.calls), 6)

    def test_only_the_sharing_race_is_retried(self):
        # a missing tmp is a real bug, not a race — surface it immediately
        self._win()
        fake = _FlakyReplace(fail_times=99, exc=FileNotFoundError(2, "nope"))
        with mock.patch("os.replace", fake):
            with self.assertRaises(FileNotFoundError):
                platform.atomic_replace("a.tmp", "a.json", backoff=0)
        self.assertEqual(len(fake.calls), 1)

    def test_posix_never_retries(self):
        # EACCES from rename(2) is a real permission problem no retry fixes;
        # POSIX behavior must stay byte-identical to the plain os.replace call
        with mock.patch("sys.platform", "linux"):
            fake = _FlakyReplace(fail_times=1)
            with mock.patch("os.replace", fake):
                with self.assertRaises(PermissionError):
                    platform.atomic_replace("a.tmp", "a.json", backoff=0)
            self.assertEqual(len(fake.calls), 1)

    def test_posix_happy_path_is_a_single_plain_replace(self):
        with mock.patch("sys.platform", "darwin"):
            fake = _FlakyReplace(fail_times=0)
            with mock.patch("os.replace", fake):
                platform.atomic_replace("a.tmp", "a.json")
            self.assertEqual(fake.calls, [("a.tmp", "a.json")])


if __name__ == "__main__":
    unittest.main()
