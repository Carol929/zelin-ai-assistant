# Windows support — v1 (beta)

This is the concrete "what actually runs on Windows today" doc, the mirror of
[LINUX.md](LINUX.md). The general port map lives in [PORTING.md](PORTING.md);
this page is the honest v1 scope for a Windows box, what is deferred, and
exactly which parts still need a real Windows machine to validate (friends test
+ PR — this was built and CI-checked on macOS, and the items under **Needs a
real Windows machine** carry their current status one by one).

> **Setting one up right now?** Walk
> [WINDOWS_CHECKLIST.md](WINDOWS_CHECKLIST.md) instead — the same ground as a
> tick-box list, one command and one "what you should see" per line, with the
> known traps and their fixes in a symptom table. This page is the reference;
> that page is the procedure.

## What v1 Windows does

A headless-first port of the Act pipeline, exactly like Linux v1. No Mac app, no
screen capture — but the full card lifecycle works end to end: radar → approve →
executor → draft PR.

| Piece | On Windows v1 | How |
|---|---|---|
| **Core pipeline** (actd, executor, registry, dashboard, inbox, failures, health, analytics) | **Works** — pure Python 3.9+ + PyYAML; runs on the `windows-latest` CI job | `\ZelinAIAssistant\actd` scheduled task (LogonTrigger + a 1-minute TimeTrigger keepalive) |
| **UI** | **Web dashboard** (`act/webui.py`, shipped v0.24.0) — this IS the Windows UI | `\ZelinAIAssistant\webui` task, `http://127.0.0.1:<port>` in a browser |
| **Obsidian radar** | **Works** — scans notes already in the vault (no TCC on Windows, so it runs as a normal user task) | `\ZelinAIAssistant\obsidian-radar` (repeat 30 min) |
| **Gmail radar** | **Works** — IMAP, read-only | `\ZelinAIAssistant\gmail-radar` (repeat 5 min) |
| **Slack radar + self-DM quick capture** | **Works** — network only; self-DM is the phone / always-on channel | `\ZelinAIAssistant\slack-radar` (repeat 3 min) |
| **Weekly digest** | **Works** | `\ZelinAIAssistant\weekly-digest` (hourly wake, module gates to Mon 09:xx) |
| **Desktop notifications** | **Works** via a native WinRT toast fired through PowerShell — no pip dependency; falls back to False (Slack self-DM + the web dashboard badge cover it) if WinRT is unavailable | `act/lib/platform.notify_user()` |
| **Approval** | **Works** — web dashboard writes `state\inbox\<uuid>.json`, or write the inbox JSON directly (CONTRACT §3/§10) | — |

## Install

**Option A — download the release bundle (no git).** On the
[latest Release](https://github.com/Wan-ZL/zelin-ai-assistant/releases/latest),
grab `ZelinAIAssistant-<tag>-windows.zip`, extract it (right-click → Extract
All, or `Expand-Archive`), and run the installer from the extracted folder:

```powershell
Expand-Archive ZelinAIAssistant-*-windows.zip -DestinationPath .
cd ZelinAIAssistant-*\
powershell -ExecutionPolicy Bypass -File install.ps1          # renders + registers the tasks, runs the doctor
powershell -ExecutionPolicy Bypass -File install.ps1 --check  # re-run diagnostics anytime (python -m act.doctor)
```

**Option B — clone the repo** (for contributors / to track `main`):

```powershell
git clone https://github.com/Wan-ZL/zelin-ai-assistant
cd zelin-ai-assistant
powershell -ExecutionPolicy Bypass -File install.ps1          # renders + registers the tasks, runs the doctor
powershell -ExecutionPolicy Bypass -File install.ps1 --check  # re-run diagnostics anytime (python -m act.doctor)
```

`install.ps1` mirrors `install.sh` / `install-linux.sh`: it creates
`config.yaml` + `config\runtime.json`, sets up `config\secrets\`, renders the
task templates, and registers them. A Task Scheduler session has no Keychain, so
the Anthropic key must be a file: `config\secrets\anthropic-api-key.txt`.

**Secrets on NTFS.** There is no POSIX `chmod 0600` on NTFS, so `install.ps1`
locks `config\secrets\` down with an ACL instead (`icacls /inheritance:r
/grant:r <you>`) — best-effort. `act.doctor` therefore reports the key as
"NTFS ACL; no POSIX 0600" rather than checking mode bits (which are meaningless
on NTFS). Keep the folder private.

The Anthropic key file is required (same as launchd/systemd — a daemon session
cannot read a subscription-auth token).

### The Task Scheduler task set (`act/tasksched/`)

XML templates carry `@PYTHON@` / `@REPO_ROOT@` / `@CLAUDE_BIN_DIR@` placeholders,
rendered by `python -m act.lib.taskscheduler` (the single source of truth for the
substitution — unit-tested in `tests/test_taskscheduler_render.py`, no drift
between what install registers and what CI validated), then registered under the
`\ZelinAIAssistant\` folder with `Register-ScheduledTask`.

```
\ZelinAIAssistant\actd            resident daemon, LogonTrigger + 1-min TimeTrigger keepalive
\ZelinAIAssistant\webui           resident web dashboard (the UI), same shape
\ZelinAIAssistant\obsidian-radar  act.radar --once, repeat 30 min
\ZelinAIAssistant\gmail-radar     act.radar_gmail --once, repeat 5 min
\ZelinAIAssistant\slack-radar     act.radar_slack --once, repeat 3 min
\ZelinAIAssistant\weekly-digest   act.weekly_digest, hourly wake
```

Task Scheduler has **no per-task environment**, so every task's action runs
`@PYTHONW@ -m act.lib.winlaunch "<repo>" "<claude bin dir>" <module>`:
`act/lib/winlaunch.py` sets `AIASSISTANT_HOME` and **prepends the claude dir to
`PATH`** in Python before handing off to the real module — so the daemon
resolves the same `claude` the login shell does (the "outdated claude shadowed
the new one" guard the launchd plists / systemd units carry). This PATH guard
is the #3 port risk; it now checks out on a real box (`act.doctor` reports
`daemon claude: ... - same as your login shell`).

It used to be a `powershell -Command` one-liner doing those two assignments.
`powershell.exe` and `python.exe` are both console-subsystem programs, so every
single task fire popped a black window on the desktop; `pythonw.exe` is the
same interpreter built against the GUI subsystem and never allocates one.
`winlaunch` also re-points `sys.stdout`/`sys.stderr` at
`state/<module>.tasksched.log`, since a process with no console has no standard
streams at all — the Windows equivalent of launchd's `StandardOutPath`.

**Keepalive.** Each task carries a `<LogonTrigger>` *and* a `<TimeTrigger>`
whose `StartBoundary` is in the past, repeating every minute for the residents.
The logon trigger only arms when a logon event actually happens, so a task
registered inside an already-open session would otherwise never schedule
anything. The repetition plus `MultipleInstancesPolicy=IgnoreNew` is also what
actually restarts a dead daemon: alive, the fire is refused; dead, it starts
again. See the `RestartOnFailure` bullet below.

Overlapping runs are prevented by `MultipleInstancesPolicy=IgnoreNew` on every
task — this is the Windows substitute for the radars' POSIX `fcntl` pass-lock
(`fcntl` does not exist on Windows), so a long Obsidian backfill makes the
scheduler skip the next fire rather than let two passes interleave.

Manage the tasks:

```powershell
Get-ScheduledTask -TaskPath '\ZelinAIAssistant\'
Start-ScheduledTask -TaskPath '\ZelinAIAssistant\' -TaskName actd
schtasks /Query /TN \ZelinAIAssistant\actd /V /FO LIST
```

## Deferred on v1

- **Screen ingest (screenpipe glue).** The `ingest/screenpipe-export.sh` chain
  is bash + cron + macOS-shaped; on Windows it needs a full **`.ps1` rewrite**
  plus DXGI screen capture. This is **out of scope for Windows v1**. The
  Obsidian radar still processes notes that already exist in the vault; only the
  "turn screen captures into vault notes" step is missing.
- **Full Settings write-through** and the update-check UI surfaces.
- **The macOS SwiftUI menu-bar app** — platform-exclusive; the web dashboard is
  the Windows UI by design.
- **`os.startfile` reveal** (`platform.open_path`) is wired but unproven here.

## Needs a real Windows machine (friend test + PR)

Everything below was written to spec and is CI-validated only for its
pure-Python / XML-rendering parts. Most of it has since been exercised on one
real Windows 11 box (zh-CN, Python 3.13) — the per-item notes say which — but
that is one machine, so please test and PR fixes.

[WINDOWS_CHECKLIST.md](WINDOWS_CHECKLIST.md) turns every item below into a
tick-box with a command, and its Appendix B records which ones have since been
confirmed on a real box and which are still open.

- **`Register-ScheduledTask` actually loading the XML**, and the `LogonTrigger`
  firing `actd`/`webui` at logon, the `Repetition` interval firing the radars.
  *(Registration and `Repetition` confirmed on a real box; the `LogonTrigger`
  half still needs a reboot to prove — checklist 4.7.)*
- **`RestartOnFailure` really restarting `actd`/`webui` after a crash.** Task
  Scheduler only restarts a task it considers *failed* (nonzero exit), which
  would be a **weaker guarantee** than launchd `KeepAlive` / systemd
  `Restart=always`. **Measured on a real box, and the answer is better than
  that**: the keepalive is not `RestartOnFailure` at all, it is the 1-minute
  `<TimeTrigger>` plus `MultipleInstancesPolicy=IgnoreNew` — alive, the fire is
  skipped (it records `0x800710E0`, "the operator or administrator has refused
  the request"); dead, it starts again, regardless of exit code. A killed `actd`
  came back in 11 seconds. Checklist 4.6 reproduces it.
- **The toast really firing** (the WinRT `ToastNotificationManager` path via
  PowerShell), including on Windows versions where it needs a registered AppID.
  *(`notify_user()` returned `True` and the toast appeared on the box above;
  the registered-AppID versions are still untested — checklist 6.1.)*
- **The daemon resolving `claude` under the Task Scheduler minimal env/PATH**
  (the #3 risk — the PATH-prepend guard above). This class of bug bit macOS
  twice; the first real install may show "radar no output / dispatch failed"
  until the PATH is right. *(Confirmed on a real box: `act.doctor` reports
  `daemon claude: ... - same as your login shell` — checklist 4.3.)*
- **The web dashboard** in a real browser (the API layer + token/Origin defense
  are unit-tested; the end-to-end click-through is not). *(The page serves
  HTTP 200 on the box above; the click-through is still unproven —
  checklist 5.1–5.3.)*
- **`os.startfile`** behavior for `open_path()`. *(Still unproven.)*
- **`install.ps1` end to end** — it was syntactically sane and statically
  checked long before it was ever executed. *(Since run end to end on a real
  box; the five blockers that surfaced are fixed — checklist 3.1.)*

## What is CI-validated (no Windows machine needed)

- The pure-Python suite on **windows-latest** (Python 3.9 + current) in
  `.github/workflows/ci.yml` — POSIX-only checks (file modes, launchd/cron,
  `fcntl` flock) guard themselves with `sys.platform` / `os.name` / `try: import
  fcntl` and are skipped there, never deleted. **Caveat**: that job is still
  `continue-on-error: true` (informational until it is reliably green), so a red
  Windows run blocks nothing. The tests below are *enforced* by the ubuntu /
  macOS jobs — they are pure-string / pure-Python and platform-independent, so
  what they pin holds everywhere; the Windows-specific *runtime* behavior is
  what the section above needs a real box for.
- `act/lib/platform.py` seam: `service_list_text()` drives `Get-ScheduledTask`
  (cmdlets return objects, so property names are API rather than UI text — bare
  `schtasks` localizes its field names and broke the parser on a zh-CN box) and
  emits it as the `TaskName:` / `Status:` blocks doctor parses, with `schtasks`
  kept as the fallback; `notify_user()` builds the `powershell` WinRT-toast argv
  with title/body escaped for a PowerShell single-quoted string
  (`tests/test_platform_seam.py`).
- Task XML rendering — every placeholder substituted, every file well-formed
  XML, resident tasks carry `RestartOnFailure` + a 1-minute `Repetition`, periodic tasks
  carry `Repetition` at the right interval, `MultipleInstancesPolicy=IgnoreNew`
  everywhere, claude dir first on the task PATH
  (`tests/test_taskscheduler_render.py`).
- `act.doctor`'s schtasks branch parsing a `schtasks /query` fixture, and the
  macOS/Linux-only checks (launchd/cron/systemd/screenpipe/npx) being
  conditioned out on Windows
  (`tests/test_doctor.py::WindowsScheduledTasksDoctorTestCase`).
- **Pure-Python Windows bugs fixed** so the `windows-latest` job goes greener:
  `import fcntl` (POSIX-only) is now guarded in `act/radar.py` and
  `act/lib/health.py` (it crashed the import on Windows); the doctor key-mode
  check no longer false-WARNs on NTFS.
