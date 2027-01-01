"""The CLI of a coding session stays in its worktree.

On 1 Jan 2027 the agent of a session (the CLI of Claude Code driven by
MiniMax) wrote a file into the repository its worktree was copied from, with
``../../…``: the permissions of the tools had no path, and the CLI had no OS
sandbox. Now the tools of the files are scoped to the worktree, and on macOS
the CLI runs inside ``sandbox-exec``: writes only in the worktree and its own
folders, no reads of the credential dirs, and the network kept (the CLI needs
it to reach the model).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from ops_dashboard.sessions import agent_cli, sandbox


def test_the_tools_of_the_files_only_reach_the_worktree():
    allowed = set(agent_cli.ALLOWED_TOOLS)
    assert {"Read(./**)", "Edit(./**)", "MultiEdit(./**)", "Write(./**)"} <= allowed
    assert not {"Read", "Edit", "MultiEdit", "Write"} & allowed


def test_the_profile_keeps_the_network_and_takes_the_rest_of_the_disk(tmp_path):
    wt, cfg = tmp_path / "wt", tmp_path / "cfg"
    profile = sandbox.cli_seatbelt_profile(worktree=wt, writable=[cfg])
    assert "(deny network" not in profile                  # the CLI talks to the model
    assert "(deny file-write* (require-not (require-any" in profile
    assert f'(subpath "{wt}")' in profile and f'(subpath "{cfg}")' in profile
    home = sandbox._home()
    assert f'(subpath "{home / ".ssh"}")' in profile       # the credentials are not read
    assert f'(subpath "{home / "Library/Keychains"}")' in profile


def test_the_cli_is_wrapped_when_the_sandbox_works(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "detect_backend", lambda: "sandbox-exec")
    settings = tmp_path / "private" / "settings.json"
    cmd = ["claude", "--settings", str(settings), "-p", "hi"]
    out = agent_cli._jailed(cmd, cwd=str(tmp_path / "wt"), env={"CLAUDE_CONFIG_DIR": str(tmp_path / "cfg")})
    assert out[:2] == ["/usr/bin/sandbox-exec", "-p"]
    assert out[3:] == cmd
    assert str((tmp_path / "cfg").resolve()) in out[2]
    assert str((tmp_path / "private").resolve()) in out[2]


def test_without_a_working_sandbox_the_command_is_unchanged(monkeypatch):
    for backend in (None, "bwrap"):
        monkeypatch.setattr(sandbox, "detect_backend", lambda b=backend: b)
        cmd = ["claude", "-p", "hi"]
        assert agent_cli._jailed(cmd, cwd="/tmp", env={}) == cmd


@pytest.mark.skipif(sys.platform != "darwin" or sandbox.detect_backend() != "sandbox-exec",
                    reason="the OS sandbox of the CLI is macOS only")
def test_inside_the_sandbox_a_command_writes_in_the_worktree_and_not_next_to_it():
    # The files live under the home of the person, like the repository the
    # worktree is copied from (the temp dir is writable on purpose).
    root = Path.home() / f".cl-sandbox-test-{id(object())}"
    wt = root / "wt"
    wt.mkdir(parents=True)
    try:
        cmd = agent_cli._jailed(["/bin/sh", "-c", "echo in > inside.txt; echo out > ../outside.txt"],
                                cwd=str(wt), env={})
        subprocess.run(cmd, cwd=wt, capture_output=True, timeout=30)
        assert (wt / "inside.txt").read_text() == "in\n"
        assert not (root / "outside.txt").exists()
    finally:
        for p in (wt / "inside.txt", root / "outside.txt"):
            p.unlink(missing_ok=True)
        wt.rmdir()
        root.rmdir()
