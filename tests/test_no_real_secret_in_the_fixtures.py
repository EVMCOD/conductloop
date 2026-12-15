"""The credentials of the tests are placeholders, and this keeps them that way.

The secret scan is blocking and it covers the whole published history. Four
files hold credentials that are not credentials — the hexadecimal placeholder
of the Trello key, the fake personal access token of GitLab — and they are in
the allowlist of the scan (``.gitleaks.toml``).

That allowlist is by path, so it cannot tell a placeholder from a key that
works. This test is what tells them apart: every value in those files that
has the shape of a credential has to be one of the placeholders that were
reviewed, and the moment one of them stops being one, the run fails.

The placeholders are known by their SHA-256 and not written here: a test that
wrote them out would be, itself, a file with credentials in it — and the
scan would flag it. A hash of a placeholder is not a secret.
"""
from __future__ import annotations

import hashlib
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

# The placeholders that were looked at and accepted, by their hash.
KNOWN_PLACEHOLDERS = {
    "3eb1bd439947eb762998e566ccc2e099c791118b2f40579cc4f7da2b5061b7f9": "la clave del test de Trello",
    "80824d566ec2e4be402fce054c4df1d2c759fc09d1d802a5da336e4a9ca63e76": "el token del test de Trello",
    "16570048baba503b4f712607e4fea6ba63d77f8b8b9c50e7b49868527ce807af": "el token del test de GitLab",
    "37601048b939f09c62e18c45e491d2fc3c50f9dc83334474541a03f116265672": "el token que debe fallar",
    "289862b5976fa97878fe0fa2070f8c4c2798d38039d2d96a8dd5c23de71885a4": "el token sin alcance",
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


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_the_fixtures_of_the_allowlist_hold_no_credential():
    """Every value that has the shape of a key in the allowed files is one of
    the placeholders that were reviewed."""
    bad: list[str] = []
    for name in FIXTURES:
        path = ROOT / name
        assert path.exists(), name
        for value in _candidates(path):
            if _digest(value) not in KNOWN_PLACEHOLDERS:
                bad.append(f"{name}: {_digest(value)[:12]}…")
    assert not bad, ("a value in the allowlist of the secret scan has the shape of "
                     "a real key:\n" + "\n".join(bad))


def test_the_placeholders_are_still_the_ones_the_files_use():
    """The list is not a list of things that are no longer there: a placeholder
    that disappeared is removed, so the list stays short and reviewed."""
    used: set[str] = set()
    for name in FIXTURES:
        used |= {_digest(v) for v in _candidates(ROOT / name)}
    assert used == set(KNOWN_PLACEHOLDERS), used ^ set(KNOWN_PLACEHOLDERS)


def test_the_guard_does_not_write_a_credential():
    """The guard knows the placeholders by their hash: a test that wrote them
    out would be a file with credentials in it, and the scan would flag it."""
    src = (ROOT / "tests" / "test_no_real_secret_in_the_fixtures.py").read_text(encoding="utf-8")
    for name in FIXTURES:
        for value in _candidates(ROOT / name):
            assert value not in src, "the guard writes a placeholder out: it knows them by hash"


def test_the_allowlist_covers_exactly_those_files():
    """The allowlist is a list of paths: a file that is not here is not
    allowed, and a file that is here is allowed on purpose."""
    config = (ROOT / ".gitleaks.toml").read_text(encoding="utf-8")
    assert "[extend]" in config and "useDefault = true" in config
    for name in FIXTURES:
        assert name.replace(".", r"\.") in config, name
    paths = re.findall(r"'''([^']+)'''", config)
    assert len(paths) == len(FIXTURES), paths
    # The placeholders named in prose are allowed by the word that says they
    # are not real — and the allowlist itself never writes a credential.
    assert "not_real" in config
    assert "glpat-" not in config, "the allowlist must not write a credential out"
    assert "ghp_" not in config and "sk-" not in config


def test_the_scan_still_covers_the_whole_history():
    """The allowlist is a path list; the scan is not narrowed down."""
    workflow = (ROOT / ".github" / "workflows" / "secret-scan.yml").read_text(encoding="utf-8")
    assert "--remotes=origin HEAD" in workflow
    assert "--exit-code 1" in workflow
    # and no .gitleaksignore hides a finding behind the back of the allowlist
    assert not (ROOT / ".gitleaksignore").exists()
