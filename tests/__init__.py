"""Test bootstrap: point AIASSISTANT_HOME at a throwaway tmp dir BEFORE any
``act.*`` import, so module-level path constants (config.HOME, STATE_DIR,
REGISTRY_DIR, secrets.SECRETS_DIR, analytics dirs, ...) all resolve inside the
sandbox and no test ever touches the real repo/state or Zelin's real keys.

Run the suite from the repo root:
    python3 -m unittest discover -s tests -v
"""
import os
import tempfile
from unittest import mock

TMP_HOME = tempfile.mkdtemp(prefix="aiassistant-test-home-")
os.environ["AIASSISTANT_HOME"] = TMP_HOME


def patch_home(home):
    """``mock.patch.dict`` pointing ``~`` at ``home`` — on every platform.

    A second, separate sandbox from AIASSISTANT_HOME above: the transcript
    lookups (``executor._transcript_info``, ``extract_question``,
    ``harvest_delivery``, dashboard's tinfo cache) resolve
    ``Path("~/.claude/projects").expanduser()``, which is NOT under
    AIASSISTANT_HOME, so those tests fence it off with a fake ``$HOME``.

    Setting only ``HOME`` silently does nothing on Windows: ``posixpath``
    reads ``$HOME``, but ``ntpath.expanduser`` consults ``USERPROFILE`` first
    and never looks at ``HOME`` at all. The tests kept passing their fake
    home and the code kept globbing the developer's REAL
    ``C:\\Users\\<you>\\.claude\\projects`` — finding no fixture, every
    harvest/question/search-index assertion came back None. Setting both keys
    (unconditionally — ``USERPROFILE`` is inert on POSIX) makes the sandbox
    mean the same thing on all three platforms.
    """
    home = str(home)
    return mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home})
