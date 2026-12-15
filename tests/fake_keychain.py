"""A keychain that is a dict in memory.

The tests of the credentials must not touch the keychain of the machine
that runs them: on a Mac the ``security`` CLI of the login keychain would
answer for the real one, on Windows there is none at all and the test would
wait for a store that is not there, and on Linux the Secret Service can be
locked and prompt nobody.

This is the keychain of the tests: the same API of
``ops_dashboard.secrets_store`` — enabled or not, and the items in a dict —
installed with ``install(monkeypatch)``.
"""
from __future__ import annotations

from ops_dashboard import secrets_store


class FakeKeychain:
    """The OS keychain, in memory."""

    def __init__(self, enabled: bool = True, corrupt_reads: bool = False):
        self.enabled = enabled
        self.corrupt_reads = corrupt_reads
        self.items: dict[str, str] = {}
        self.reads = 0

    def install(self, monkeypatch):
        monkeypatch.setattr(secrets_store, "_keychain_enabled", lambda: self.enabled)
        monkeypatch.setattr(secrets_store, "_kc_get", self._get)
        monkeypatch.setattr(secrets_store, "_kc_set", self._set)
        return self

    def _get(self, name):
        self.reads += 1
        v = self.items.get(name)
        return (v + "x") if (v is not None and self.corrupt_reads) else v

    def _set(self, name, value):
        self.items[name] = value
        return True
