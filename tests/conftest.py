"""Keep the test suite away from the developer's real data.

ops_dashboard picks its data directory when it is imported (``db.DB_PATH``).
In a dev checkout that is ``<repo>/data``: the same ops.db that ``make serve``
and the desktop app use. Tests that did not isolate themselves wrote demo rows,
test users and duplicate team members into it, and anything resolved through
``app_paths`` could reach ``~/ops-dashboard`` (config.json with API keys,
backups, plugins...). Point every default at a throwaway directory before any
test module imports ops_dashboard. Tests that need their own paths still set
them, as before.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_SANDBOX = Path(tempfile.mkdtemp(prefix="conductloop-tests-"))
atexit.register(shutil.rmtree, _SANDBOX, ignore_errors=True)

os.environ["OPS_DATA_DIR"] = str(_SANDBOX / "data")
os.environ["OPS_CONFIG_PATH"] = str(_SANDBOX / "config.json")
# Code sessions run with Claude Code when a ``claude`` binary is found
# (sessions/agent_cli.py). The tests drive sessions with scripted providers, so
# a ``claude`` installed on the developer's machine must not take over: no
# binary unless a test points at its own stand-in (test_sessions_agent_cli.py).
os.environ["CONDUCTLOOP_CLAUDE_BIN"] = str(_SANDBOX / "no-claude-here")
# Pin the vault/file-secrets dir too: a leftover OPS_SECRETS_DIR from a
# packaged stranger-run (or any other shell) would point unlock() at a vault
# encrypted with a different passphrase, leave the session locked, and make
# every BYOK-into-vault test fall back to plaintext.
os.environ["OPS_SECRETS_DIR"] = str(_SANDBOX / "secrets")
# An empty registry, so a local projects.local.json in the checkout is not read.
(_SANDBOX / "projects.local.json").write_text("[]")
os.environ["OPS_PROJECTS_FILE"] = str(_SANDBOX / "projects.local.json")
os.environ.pop("CONDUCTLOOP_DB_PATH", None)
# No test writes to the keychain of the machine that runs it. A key typed
# into a test would end up in the login keychain of whoever is developing,
# and the keychain of a CI runner is nobody's business. The tests that
# need a keychain patch one in (or turn this off on purpose).
os.environ["OPS_DISABLE_KEYCHAIN"] = "1"

from ops_dashboard import app_paths  # noqa: E402  (must run after the env above)

app_paths.LEGACY_HOME = _SANDBOX / "legacy-home"

# The passphrase every test opens the vault with. There is no keychain in a
# test (see above), so the vault is the encrypted file, and a test that
# stores a key needs it open. The passphrase is a constant of the test
# suite and lands in a throwaway directory.
TEST_PASSPHRASE = "conductloop-tests"


_SANDBOX_CONFIG = _SANDBOX / "config.json"


@pytest.fixture(autouse=True)
def _sandbox_config_restored():
    """Each test leaves the shared sandbox config.json as it found it.

    It is one file for the whole session, and a test that chose a language
    (i18n.set_locale writes it there, as the app does) left "locale": "en"
    for every test after it: the connector cards, which expect the language
    of the browser (es-ES) because nobody has chosen one, then answered in
    English and failed — in the full suite only, never on their own."""
    before = _SANDBOX_CONFIG.read_bytes() if _SANDBOX_CONFIG.exists() else None
    yield
    if before is None:
        _SANDBOX_CONFIG.unlink(missing_ok=True)
    else:
        _SANDBOX_CONFIG.write_bytes(before)


@pytest.fixture(autouse=True)
def _vault_open():
    """Open the vault for every test, and close it afterwards.

    The vault is one file for the whole session, so a secret that a test
    leaves in it was still there for the tests that came after: the first
    of them found a key it never put there (the bot token of the Telegram
    channel, left by the tests of the routes of the channels) and failed
    for a reason that had nothing to do with it. Each test starts with an
    empty vault, so the file is removed before the vault is opened.
    """
    from ops_dashboard import secret_vault

    secret_vault.lock()
    try:
        secret_vault.vault_path().unlink(missing_ok=True)
    except OSError:
        pass
    secret_vault.unlock(TEST_PASSPHRASE)
    yield
    secret_vault.lock()


def pytest_collection_modifyitems(config, items):
    """On Windows, skip what cannot exist there, each with its reason.

    * the files and tests of tests/windows_skips.py;
    * every test marked ``posix_perms`` (asserts POSIX permission bits).
    """
    import sys

    if sys.platform != "win32":
        return
    from posix_perms import REASON as PERMS_REASON
    from windows_skips import SKIPPED_ON_WINDOWS

    for item in items:
        name = Path(str(item.fspath)).name
        test = getattr(item, "originalname", None) or item.name
        reason = SKIPPED_ON_WINDOWS.get(name) or SKIPPED_ON_WINDOWS.get(f"{name}::{test}")
        if reason:
            item.add_marker(pytest.mark.skip(reason=f"not on Windows: {reason}"))
        elif item.get_closest_marker("posix_perms"):
            item.add_marker(pytest.mark.skip(reason=f"not on Windows: {PERMS_REASON}"))
