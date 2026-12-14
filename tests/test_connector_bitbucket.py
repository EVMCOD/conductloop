"""Bitbucket connector (user name + app password): the credential lives only
in the keychain and travels in the ``Authorization: Basic`` header, the
connection is tested against ``/2.0/user``, the repositories become clean
untrusted vault documents, and nothing is ever written to Bitbucket. The
credential never leaks. Recorded responses, no network."""
from __future__ import annotations

import base64
import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, bitbucket  # noqa: E402

USER = "anaexample"
PASSWORD = "bitbucketAppPasswordNotReal01"
CREDENTIAL = USER + ":" + PASSWORD
WRONG = USER + ":bitbucketWrongPassword02"
NO_SCOPE = USER + ":bitbucketNoScopePassword03"

USER_URL = "https://api.bitbucket.org/2.0/user"
REPOS_URL = "https://api.bitbucket.org/2.0/repositories?role=member&pagelen=25"


def _auth(password: str) -> str:
    return "Basic " + base64.b64encode((USER + ":" + password).encode()).decode("ascii")


AUTH = _auth(PASSWORD)


@pytest.fixture
def bb(tmp_path):
    rec = Recorded.load("bitbucket/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(bitbucket.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'bitbucket'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_credential_is_kept_in_the_keychain_only(bb):
    from ops_dashboard import db
    base.connect("bitbucket", token=CREDENTIAL)
    assert store.get_account("bitbucket")["status"] == "connected"
    assert store.get_account("bitbucket")["account_label"] == "Ana Example (@anaexample)"
    assert bb["kc"].items and any(CREDENTIAL in v for v in bb["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The credential goes in one header and nowhere else.
    assert bb["rec"].calls[0]["url"] == USER_URL
    assert bb["rec"].calls[0]["auth"] == AUTH
    assert all(CREDENTIAL not in c["url"] for c in bb["rec"].calls)


def test_the_user_endpoint_is_the_connection_test(bb):
    base.connect("bitbucket", token=CREDENTIAL)
    assert [c["url"] for c in bb["rec"].calls] == [USER_URL]


def test_a_wrong_credential_is_refused_with_a_clear_message(bb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("bitbucket", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "bitbucket" in str(e.value)
    assert PASSWORD not in str(e.value)                     # the credential is not echoed back
    assert bb["kc"].items == {}                             # a refused credential is not stored
    assert store.get_account("bitbucket")["status"] != "connected"
    assert store.get_account("bitbucket")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_that_may_not_read_is_refused_with_a_clear_message(bb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("bitbucket", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "bitbucket" in str(e.value)
    assert PASSWORD not in str(e.value)
    assert bb["kc"].items == {}
    assert store.get_account("bitbucket")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_a_password_is_refused(bb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("bitbucket", token=USER)
    assert e.value.code == "bad_token" and e.value.status == 400
    assert "bitbucket" in str(e.value)
    assert PASSWORD not in str(e.value)
    assert bb["kc"].items == {}
    assert _docs(db) == {}
    assert bb["rec"].calls == []                            # nothing was even asked


def test_an_empty_credential_is_refused(bb):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("bitbucket", token="")
    assert e.value.code == "bad_token"
    assert bb["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_repositories(bb):
    from ops_dashboard import db
    base.connect("bitbucket", token=CREDENTIAL)
    assert base.run_sync("bitbucket") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "bitbucket/repository/acme-web",
        "bitbucket/repository/acme-ops",
        "bitbucket/repository/acme-handbook",
    }

    title, content, meta = docs["bitbucket/repository/acme-web"]
    assert title == "acme/web"
    assert "Bitbucket repository: acme/web" in content
    assert "full name: acme/web" in content
    assert "description: The public web front-end and the marketing site." in content
    assert "language: TypeScript" in content
    assert "updated: 2024-05-02 09:15 UTC" in content
    assert meta["url"] == "https://bitbucket.org/acme/web"
    assert meta["untrusted"] is True
    assert "bitbucket" in meta["tags"] and "repository" in meta["tags"]

    title, content, meta = docs["bitbucket/repository/acme-ops"]
    assert title == "acme/ops"
    assert "language: Python" in content
    assert "visibility: private" in content
    assert "updated: 2024-04-30 11:05 UTC" in content

    title, content, _meta = docs["bitbucket/repository/acme-handbook"]
    assert title == "acme/handbook"
    assert "description:" not in content                     # an empty description is not kept
    assert "language:" not in content                        # neither is an empty language

    # Only the user and the repositories were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in bb["rec"].calls] == [USER_URL, REPOS_URL]
    assert bb["rec"].writes() == []
    assert base.run_sync("bitbucket")["unchanged"] == 3


def test_the_reads_are_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More repositories than the cap allows: the read stops at the cap and
    the sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    repos = [dict(full_name="team/repo-" + str(i), language="Python") for i in range(bitbucket.MAX_REPOS + 1)]

    def _fake_get(_c, path, _params=None):
        assert path == "/repositories"
        return dict(values=repos, next="https://api.bitbucket.org/2.0/repositories?page=2")

    monkeypatch.setattr(bitbucket, "_get", _fake_get)
    items = list(bitbucket.sync(None, {}))
    assert len([i for i in items if i.kind == "repository"]) == bitbucket.MAX_REPOS
    assert items[-1] is base.PARTIAL


def test_a_page_behind_is_reported_as_incomplete(monkeypatch):
    """A ``next`` link means there is another page: the sync says so."""
    monkeypatch.setattr(bitbucket, "_get",
                        lambda _c, _path, _params=None: dict(
                            values=[dict(full_name="acme/web", language="Python")],
                            next="https://api.bitbucket.org/2.0/repositories?page=2"))
    items = list(bitbucket.sync(None, {}))
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(bb):
    from ops_dashboard import db
    base.connect("bitbucket", token=CREDENTIAL)
    base.run_sync("bitbucket")
    docs = _docs(db)
    assert PASSWORD not in json.dumps(docs, ensure_ascii=False)
    assert PASSWORD not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert PASSWORD not in json.dumps(base.load_state("bitbucket"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(PASSWORD not in c["url"] for c in bb["rec"].calls)
    assert all("app_password" not in c["url"] for c in bb["rec"].calls)
    assert all(PASSWORD not in str(c["body"]) for c in bb["rec"].calls)
    assert all(c["auth"] == AUTH for c in bb["rec"].calls)
    # The header is Basic, not the credential itself.
    assert all(not c["auth"].endswith(PASSWORD) for c in bb["rec"].calls)


def test_bitbucket_is_read_only(bb):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("bitbucket")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("bitbucket")["has_writes"] is False
    base.connect("bitbucket", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("bitbucket", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("bitbucket")["permission"] == "read"


def test_the_connector_is_in_the_catalog(bb):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("bitbucket")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#0052CC"
    assert "bitbucket" in [c.id for c in base.all_connectors()]
