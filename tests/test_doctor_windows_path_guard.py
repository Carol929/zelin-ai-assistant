"""act.doctor's Windows PATH guard — which `claude` does the daemon resolve?

docs/WINDOWS.md calls the PATH prepend the #3 port risk: if an outdated
`claude` earlier on the task's PATH shadows the current one, every dispatch
runs the wrong binary and nothing says so. The guard reads the PATH out of the
INSTALLED task (not the repo template — what the installer rendered is what
Task Scheduler actually runs) and compares the resolved binary against the
login shell's.

Task Scheduler has no per-task environment, so on Windows the PATH is not a
stanza to read: it is an ARGUMENT. It used to live inside a
`powershell -Command` action as `$env:PATH='<dir>;'+$env:PATH`; it now lives
as the second argument to act.lib.winlaunch, because powershell.exe turned out
to be the thing flashing a console window on every task fire. Both shapes are
readable, and the guard has to keep up with whichever one act/tasksched
renders — when it does not, it reports "actd scheduled task not installed" on
a box where actd is provably running, contradicting the actd check three lines
below it in the same report.
"""
import os
import unittest
from unittest import mock

from tests import TMP_HOME  # noqa: F401 - ensures the sandbox env is set first

from act import doctor
from act.lib import platform, taskscheduler

CLAUDE_DIR = r"C:\Users\Friend\.local\bin"
REPO = r"C:\Users\Friend\Projects\zelin-ai-assistant"

# what `schtasks /query /tn ... /xml` returns for the rendered actd task
TASK_XML = (
    '<?xml version="1.0" encoding="UTF-16"?>\n'
    '<Task><Actions><Exec>\n'
    '  <Command>C:\\Py\\pythonw.exe</Command>\n'
    '  <Arguments>-m act.lib.winlaunch "%s" "%s" act.actd</Arguments>\n'
    '  <WorkingDirectory>%s</WorkingDirectory>\n'
    '</Exec></Actions></Task>\n' % (REPO, CLAUDE_DIR, REPO)
)


class WindowsPathGuardTestCase(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(platform, "is_windows", lambda: True)
        p.start()
        self.addCleanup(p.stop)
        d = mock.patch.object(platform, "is_darwin", lambda: False)
        d.start()
        self.addCleanup(d.stop)
        e = mock.patch.dict(os.environ, {"PATH": r"C:\inherited"})
        e.start()
        self.addCleanup(e.stop)

    def _with_xml(self, rc, out):
        return mock.patch.object(doctor, "_run", return_value=(rc, out))

    def test_reads_the_claude_dir_out_of_the_winlaunch_arguments(self):
        with self._with_xml(0, TASK_XML):
            got = doctor._installed_actd_path_env()
        # rendered prefix FIRST, then whatever the session already had: the
        # search order winlaunch actually produces
        self.assertEqual(got, CLAUDE_DIR + os.pathsep + r"C:\inherited")

    def test_queries_the_installed_task_not_the_repo_template(self):
        with self._with_xml(0, TASK_XML) as run:
            doctor._installed_actd_path_env()
        argv = run.call_args[0][0]
        self.assertEqual(argv[:2], ["schtasks", "/query"])
        self.assertIn("/xml", argv)
        self.assertIn(doctor.ACTD_TASK, argv)

    def test_empty_claude_dir_reports_the_inherited_path_not_none(self):
        """A task rendered with no claude dir prepends nothing. That is a real
        answer (the daemon searches the inherited PATH), not a failure to
        read the task — reporting None would make doctor claim actd is not
        installed."""
        xml = TASK_XML.replace('"%s" act.actd' % CLAUDE_DIR, '"" act.actd')
        with self._with_xml(0, xml):
            self.assertEqual(doctor._installed_actd_path_env(), r"C:\inherited")

    def test_task_not_registered_reads_as_none(self):
        with self._with_xml(1, ""):
            self.assertIsNone(doctor._installed_actd_path_env())
        with self._with_xml(0, ""):
            self.assertIsNone(doctor._installed_actd_path_env())

    def test_unrecognised_action_shape_reads_as_none(self):
        with self._with_xml(0, "<Task><Actions><Exec><Command>x</Command>"
                               "</Exec></Actions></Task>"):
            self.assertIsNone(doctor._installed_actd_path_env())


class GuardMatchesWhatIsActuallyRenderedTestCase(unittest.TestCase):
    """The drift check. The guard's regex and act/tasksched/*.xml are two
    independent statements about the same argument list; this is the one place
    they are compared, so a template edit cannot silently blind the guard."""

    def setUp(self):
        p = mock.patch.object(platform, "is_windows", lambda: True)
        p.start()
        self.addCleanup(p.stop)
        d = mock.patch.object(platform, "is_darwin", lambda: False)
        d.start()
        self.addCleanup(d.stop)
        e = mock.patch.dict(os.environ, {"PATH": r"C:\inherited"})
        e.start()
        self.addCleanup(e.stop)

    def test_guard_parses_the_real_rendered_actd_task(self):
        rendered = taskscheduler.render_all(
            r"C:\Py\python.exe", REPO, CLAUDE_DIR, r"HOST\Friend")
        xml = rendered["zelin-actd.xml"]
        with mock.patch.object(doctor, "_run", return_value=(0, xml)):
            got = doctor._installed_actd_path_env()
        self.assertEqual(got, CLAUDE_DIR + os.pathsep + r"C:\inherited")


if __name__ == "__main__":
    unittest.main()
