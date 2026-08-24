"""act/lib/taskscheduler.py — rendering the Windows Task Scheduler XML templates.

install.ps1 renders act/tasksched/*.xml by calling this module, so the
substitution is a single pure-string source of truth (no drift between "what
install registers" and "what CI validated"). These tests are pure string ops —
green on every CI runner (macOS / ubuntu / windows) — and are the CI-validated
proof that the Windows task set is well-formed; the REAL Register-ScheduledTask
load + AtLogOn/repetition/restart behavior is friend-tested on a Windows box
(docs/WINDOWS.md).

Pinned facts the port depends on:
  * every @TOKEN@ placeholder is substituted (no leftovers);
  * every rendered file is well-formed XML in the Task Scheduler namespace;
  * the resident actd/webui tasks carry LogonTrigger + RestartOnFailure and no
    repetition (KeepAlive/Restart=always equivalent);
  * the periodic radars/digest carry LogonTrigger + Repetition (no restart);
  * the login-shell claude dir is prepended FIRST on the task PATH (the guard);
  * AIASSISTANT_HOME + WorkingDirectory point at the repo root.
"""
import xml.etree.ElementTree as ET

import unittest

from tests import TMP_HOME  # noqa: F401 - ensures the sandbox env is set first

from act.lib import taskscheduler as ts

# Windows-shaped fixture paths (the mirror of the Linux paths in test_systemd_render).
PY = r"C:\Program Files\Python312\python.exe"
REPO = r"C:\Users\Friend\Projects\zelin-ai-assistant"
CLAUDE_DIR = r"C:\Users\Friend\.local\bin"
USER_ID = r"LAPTOP-FRIEND\Friend"

NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"

RESIDENT = ("zelin-actd.xml", "zelin-webui.xml")
PERIODIC = {
    "zelin-gmail-radar.xml": ("act.radar_gmail", "PT5M"),
    "zelin-slack-radar.xml": ("act.radar_slack", "PT3M"),
    "zelin-obsidian-radar.xml": ("act.radar", "PT30M"),
    "zelin-weekly-digest.xml": ("act.weekly_digest", "PT1H"),
}


def _args(text: str) -> str:
    root = ET.fromstring(text)
    return root.find(f"{NS}Actions/{NS}Exec/{NS}Arguments").text


class RenderPrimitiveTestCase(unittest.TestCase):
    def test_all_tokens_substituted(self):
        tmpl = ("<Arguments>&amp; '@PYTHON@' -m act.actd</Arguments>"
                "<WorkingDirectory>@REPO_ROOT@</WorkingDirectory>"
                "<X>@CLAUDE_BIN_DIR@;</X>"
                "<UserId>@USER_ID@</UserId>")
        out = ts.render(tmpl, PY, REPO, CLAUDE_DIR, USER_ID)
        self.assertIn(PY, out)
        self.assertIn(REPO, out)
        self.assertIn(CLAUDE_DIR, out)
        self.assertIn(USER_ID, out)
        for token in ts._TOKENS:
            self.assertNotIn(token, out)

    def test_task_name_helpers(self):
        self.assertEqual(ts.task_leaf("zelin-gmail-radar.xml"), "gmail-radar")
        self.assertEqual(ts.task_leaf("zelin-actd.xml"), "actd")
        self.assertEqual(ts.full_task_name("zelin-actd.xml"),
                         "\\ZelinAIAssistant\\actd")


class RenderTemplatesTestCase(unittest.TestCase):
    """Render the real on-disk templates and assert the task contract."""

    def setUp(self):
        self.rendered = ts.render_all(PY, REPO, CLAUDE_DIR, USER_ID)

    def test_expected_task_set_present(self):
        names = set(self.rendered)
        self.assertIn("zelin-actd.xml", names)
        self.assertIn("zelin-webui.xml", names)
        for base in PERIODIC:
            self.assertIn(base, names)

    def test_no_placeholder_survives_any_task(self):
        for name, text in self.rendered.items():
            for token in ts._TOKENS:
                self.assertNotIn(token, text, "%s in %s" % (token, name))
            self.assertNotIn("YOURUSERNAME", text, name)

    def test_every_rendered_file_is_well_formed_xml(self):
        for name, text in self.rendered.items():
            try:
                root = ET.fromstring(text)
            except ET.ParseError as exc:
                self.fail("%s is not well-formed XML: %s" % (name, exc))
            self.assertTrue(root.tag.endswith("}Task") or root.tag == "Task", name)

    def test_resident_tasks_have_logon_trigger_restart_and_keepalive(self):
        """This used to assert resident tasks carry NO repetition. A real box
        disproved it: both exited (actd 0xC000013A, webui 1) and Task Scheduler
        had still not restarted either 17 minutes later, so RestartOnFailure is
        not the KeepAlive equivalent docs/WINDOWS.md hoped it was. The minute
        repetition is, because MultipleInstancesPolicy=IgnoreNew makes retrying
        a no-op while the daemon is alive."""
        for name in RESIDENT:
            root = ET.fromstring(self.rendered[name])
            trig = root.find(f"{NS}Triggers/{NS}LogonTrigger")
            self.assertIsNotNone(trig, name)
            tt = root.find(f"{NS}Triggers/{NS}TimeTrigger")
            self.assertIsNotNone(tt, name)   # armed at registration
            rep = tt.find(f"{NS}Repetition")
            self.assertIsNotNone(rep, name)
            self.assertEqual(rep.find(f"{NS}Interval").text, "PT1M", name)
            # belt and braces: the keepalive only stays idempotent while
            # overlapping instances are dropped
            self.assertEqual(
                root.find(f"{NS}Settings/{NS}MultipleInstancesPolicy").text,
                "IgnoreNew", name)
            self.assertIsNotNone(root.find(f"{NS}Settings/{NS}RestartOnFailure"),
                                 name)
            # no execution time limit on a resident daemon
            etl = root.find(f"{NS}Settings/{NS}ExecutionTimeLimit")
            self.assertEqual(etl.text, "PT0S", name)

    def test_resident_tasks_exec_the_right_modules(self):
        # the module is winlaunch's TARGET now, not python's -m argument
        self.assertTrue(_args(self.rendered["zelin-actd.xml"]).endswith("act.actd"))
        self.assertTrue(_args(self.rendered["zelin-webui.xml"]).endswith("act.webui"))

    def test_periodic_tasks_repeat_at_the_right_interval_no_restart(self):
        for name, (module, interval) in PERIODIC.items():
            root = ET.fromstring(self.rendered[name])
            # on the TimeTrigger, not the LogonTrigger: a LogonTrigger only
            # arms on an actual logon, so a task registered mid-session had
            # an empty NextRunTime and never fired at all.
            rep = root.find(f"{NS}Triggers/{NS}TimeTrigger/{NS}Repetition")
            self.assertIsNotNone(rep, name)
            self.assertEqual(rep.find(f"{NS}Interval").text, interval, name)
            self.assertIsNone(root.find(f"{NS}Settings/{NS}RestartOnFailure"),
                              name)
            self.assertIn(" %s" % module, _args(self.rendered[name]), name)

    def test_periodic_radars_pass_once(self):
        for name in ("zelin-gmail-radar.xml", "zelin-slack-radar.xml",
                     "zelin-obsidian-radar.xml"):
            self.assertIn("--once", _args(self.rendered[name]), name)

    def test_multiple_instances_ignore_new_everywhere(self):
        # the Windows substitute for the radar fcntl pass-lock + resident dedup
        for name, text in self.rendered.items():
            root = ET.fromstring(text)
            mip = root.find(f"{NS}Settings/{NS}MultipleInstancesPolicy")
            self.assertEqual(mip.text, "IgnoreNew", name)

    def test_claude_dir_prepended_first_on_every_task_path(self):
        # act.lib.winlaunch takes it as argv[2] and prepends it to PATH there,
        # exactly as the old powershell one-liner did with $env:PATH.
        for name, text in self.rendered.items():
            args = _args(text)
            self.assertIn('"%s"' % CLAUDE_DIR, args, name)
            self.assertIn("-m act.lib.winlaunch", args, name)

    def test_every_task_sets_home_and_workdir(self):
        for name, text in self.rendered.items():
            root = ET.fromstring(text)
            args = _args(text)
            self.assertIn('"%s"' % REPO, args, name)
            wd = root.find(f"{NS}Actions/{NS}Exec/{NS}WorkingDirectory").text
            self.assertEqual(wd, REPO, name)

    def test_tasks_run_console_free_pythonw(self):
        """Every fire used to pop a black console window on the desktop:
        powershell.exe and python.exe are both console-subsystem programs, and
        the radars repeat every 3/5/30 minutes. pythonw.exe is the same
        interpreter built against the GUI subsystem — no console is ever
        allocated, so nothing can flash."""
        for name, text in self.rendered.items():
            root = ET.fromstring(text)
            cmd = root.find(f"{NS}Actions/{NS}Exec/{NS}Command").text
            self.assertTrue(cmd.endswith("pythonw.exe"), "%s: %s" % (name, cmd))
            self.assertNotIn("powershell", _args(text).lower(), name)

    def test_pythonw_is_derived_never_invented(self):
        self.assertEqual(ts.pythonw_for(PY), PY[:-len("python.exe")] + "pythonw.exe")
        self.assertEqual(ts.pythonw_for(r"C:\Py\python3.exe"), r"C:\Py\pythonw3.exe")
        # anything that is not a python.exe falls through unchanged, so the
        # renderer can never point a task at a file that does not exist
        self.assertEqual(ts.pythonw_for("/usr/bin/python3"), "/usr/bin/python3")
        self.assertEqual(ts.pythonw_for(r"C:\x\py.exe"), r"C:\x\py.exe")


class RenderCliTestCase(unittest.TestCase):
    def test_main_writes_rendered_xml_into_out_dir(self):
        import tempfile
        from pathlib import Path
        out = Path(tempfile.mkdtemp(prefix="tasksched-out-"))
        rc = ts.main(["--python", PY, "--repo-root", REPO,
                      "--claude-bin-dir", CLAUDE_DIR, "--user-id", USER_ID,
                      "--out", str(out)])
        self.assertEqual(rc, 0)
        written = sorted(p.name for p in out.glob("*.xml"))
        self.assertEqual(written, sorted(ts.render_all(PY, REPO, CLAUDE_DIR, USER_ID)))
        # and each written file is well-formed with no leftover tokens
        for p in out.glob("*.xml"):
            # written as UTF-16 (Task Scheduler's own format): `schtasks
            # /create /xml` rejects a UTF-8 file with "(1,40)::Error: cannot
            # switch encoding", so the bytes on disk and the declaration
            # inside must both say UTF-16.
            raw = p.read_bytes()
            self.assertEqual(raw[:2], b"\xff\xfe", p.name)   # UTF-16 LE BOM
            text = raw.decode("utf-16")
            self.assertIn('encoding="UTF-16"', text.splitlines()[0], p.name)
            ET.fromstring(text)
            for token in ts._TOKENS:
                self.assertNotIn(token, text, p.name)


class TriggersAreArmedTestCase(unittest.TestCase):
    """Regression for the emptiest possible symptom: NextRunTime = "".

    Every task needs a LogonTrigger (start me at logon) AND a TimeTrigger whose
    StartBoundary is in the past (arm me NOW, even though this session's logon
    already happened). With only the former, registering inside an open session
    schedules nothing at all.
    """

    def setUp(self):
        self.rendered = ts.render_all(PY, REPO, CLAUDE_DIR, USER_ID)

    def test_every_task_has_both_triggers_and_a_past_start(self):
        for name, text in self.rendered.items():
            root = ET.fromstring(text)
            self.assertIsNotNone(
                root.find(f"{NS}Triggers/{NS}LogonTrigger"), name)
            tt = root.find(f"{NS}Triggers/{NS}TimeTrigger")
            self.assertIsNotNone(tt, name)
            start = tt.find(f"{NS}StartBoundary").text
            self.assertLess(start, "2021-01-01T00:00:00", name)
            rep = tt.find(f"{NS}Repetition")
            self.assertIsNotNone(rep, name)
            self.assertEqual(rep.find(f"{NS}StopAtDurationEnd").text, "false", name)


if __name__ == "__main__":
    unittest.main()
