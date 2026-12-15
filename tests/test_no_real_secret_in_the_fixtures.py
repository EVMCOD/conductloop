"""The credentials of the tests are placeholders, and this keeps them that way.

The secret scan is blocking and it covers the whole published history. Four
files hold credentials that are not credentials — the hexadecimal placeholder
of the Trello key, the ``glpat-TEST_gitlab_not_real`` of GitLab — and they
are in the allowlist of the scan (``.gitleaks.toml``).

That allowlist is by path, so it cannot tell a placeholder from a key that
works. This test is what tells them apart: every value in those files that
has the shape of a credential has to be one of the placeholders that were
reviewed, and the moment one of them stops being one, the run fails.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The files the allowlist of the scan covers.
FIXTURES = (
    "tests/test_connector_trello.py",
    "tests/test_connector_gitlab.py",
    "tests/fixtures/token/gitlab/recorded.json",
    "docs/evals/token-gitlab.json",
)

# The placeholders that were looked at and accepted. A new value that has
# the shape of a credential is not added here until somebody has read it:
# that is the whole point of the list.
KNOWN_PLACEHOLDERS = {
    # Trello: the key and the token of the test, written by hand.
    "0123456789abcdef0123456789abcdef",
    "aa11bb22cc33dd44ee55ff6600778899aabbccddeeff00112233445566778899",
    # GitLab: the token of the test and the two that must fail.
    "glpat-TEST_gitlab_not_real",
    "glpat-WRONG_gitlab_test",
    "glpat-NOSCOPE_gitlab_test",
}

# The prefixes of the credentials of the services the app talks to. A value
# that starts with one of them is a credential whatever it looks like.
PREFIXES = (
    "glpat-", "glcbt-", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_",
    "sk-", "sk_ant-", "xoxb-", "xoxp-", "xoxa-", "shpat_", "npm_", "dop_v1_",
    "lin_api_", "AKIA", "ASIA", "AIza", "eyJ", "glsa-",
)

# A value that looks like a credential: it starts with the prefix of a
# service, or it is long enough and opaque enough to be one.
_PREFIXED = re.compile(r"^[A-Za-z0-9_.-]+$")
_OPAQUE = re.compile(r"^[A-Za-z0-9]{32,}$")
_QUOTED = re.compile(r"""["']([^"'\s]{16,})["']""")


def _candidates(path: Path) -> list[str]:
    """The values of the file that have the shape of a credential."""
    out: list[str] = []
    for m in _QUOTED.finditer(path.read_text(encoding="utf-8")):
        value = m.group(1)
        if value.startswith(PREFIXES) or _OPAQUE.match(value):
            if _PREFIXED.match(value) and value not in out:
                out.append(value)
    return out


def test_the_fixtures_of_the_allowlist_hold_no_credential():
    """Every value that has the shape of a key in the allowed files is one of
    the placeholders that were reviewed."""
    bad: list[str] = []
    for name in FIXTURES:
        path = ROOT / name
        assert path.exists(), name
        for value in _candidates(path):
            if value not in KNOWN_PLACEHOLDERS:
                bad.append(f"{name}: {value[:12]}…")
    assert not bad, ("a value in the allowlist of the secret scan has the shape of "
                     "a real key:\n" + "\n".join(bad))


def test_the_placeholders_are_still_the_ones_the_files_use():
    """The list is not a list of things that are no longer there: a placeholder
    that disappeared is removed, so the list stays short and reviewed."""
    used: set[str] = set()
    for name in FIXTURES:
        used |= set(_candidates(ROOT / name))
    assert used == KNOWN_PLACEHOLDERS, used ^ KNOWN_PLACEHOLDERS


def test_the_allowlist_covers_exactly_those_files():
    """The allowlist is a list of paths: a file that is not here is not
    allowed, and a file that is here is allowed on purpose."""
    config = (ROOT / ".gitleaks.toml").read_text(encoding="utf-8")
    assert "[extend]" in config and "useDefault = true" in config
    for name in FIXTURES:
        assert name.replace(".", r"\.") in config, name
    paths = re.findall(r"'''([^']+)'''", config)
    assert len(paths) == len(FIXTURES), paths


def test_the_scan_still_covers_the_whole_history():
    """The allowlist is a path list; the scan is not narrowed down."""
    workflow = (ROOT / ".github" / "workflows" / "secret-scan.yml").read_text(encoding="utf-8")
    assert "--remotes=origin HEAD" in workflow
    assert "--exit-code 1" in workflow
    # and no .gitleaksignore hides a finding behind the back of the allowlist
    assert not (ROOT / ".gitleaksignore").exists()
