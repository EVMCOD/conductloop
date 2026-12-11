"""The home of the user, faked the way the platform reads it.

macOS and Linux read ``HOME``; Windows reads ``USERPROFILE`` (and, without
it, ``HOMEDRIVE`` + ``HOMEPATH``) — ``ntpath.expanduser`` never looks at
``HOME``. A test that points the product at a throwaway home has to fake
the variable the platform reads: on Windows a test that only sets ``HOME``
leaves the product looking in the real home of the person (or of the CI
runner), which is both a wrong test and a dirty machine.

The helper does not change what macOS and Linux do: it sets ``HOME``
there too, exactly as the tests did before.
"""
from __future__ import annotations

import sys
from pathlib import Path


def fake_home(monkeypatch, path: Path | str) -> Path:
    """Point the home of this platform at ``path`` and return it.

    ``monkeypatch`` is the fixture of pytest: the variables are restored
    when the test ends.
    """
    home = Path(path)
    monkeypatch.setenv("HOME", str(home))
    if sys.platform == "win32":
        # The order of ntpath.expanduser: USERPROFILE first, then
        # HOMEDRIVE + HOMEPATH. Both are set, so the home of the test is
        # the home of the platform whichever way it is resolved.
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.setenv("HOMEDRIVE", "")
        monkeypatch.setenv("HOMEPATH", str(home))
    return home
