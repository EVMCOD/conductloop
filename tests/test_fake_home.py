"""The home of the test is the home of the platform.

Windows reads ``USERPROFILE`` to know where the home of the user is, and
macOS and Linux read ``HOME``. A test that fakes the home of the user has
to fake the variable the platform reads, or the product looks in the real
home of the person (or of the runner of the CI) while the test believes
it is somewhere else.

These tests run on every platform: they check the answer of the platform
that is running them.
"""
from __future__ import annotations

from pathlib import Path

from fake_home import fake_home


def test_the_home_of_the_test_is_the_home_of_the_platform(tmp_path, monkeypatch):
    """``Path.home()`` says where the home is, and it is the one of the test."""
    home = fake_home(monkeypatch, tmp_path / "home")
    assert Path.home() == home


def test_the_home_of_the_test_is_a_real_folder(tmp_path, monkeypatch):
    """The folder exists: the product reads it, and a folder that is not
    there is a different answer than one that is."""
    home = fake_home(monkeypatch, tmp_path / "home")
    home.mkdir()
    assert Path.home().is_dir()


def test_the_home_of_the_test_is_restored_afterwards(tmp_path, monkeypatch):
    """The variables of the machine are restored when the test ends."""
    import os

    before = os.environ.get("HOME")
    fake_home(monkeypatch, tmp_path / "home")
    assert os.environ["HOME"] == str(tmp_path / "home")
    monkeypatch.undo()
    assert os.environ.get("HOME") == before
