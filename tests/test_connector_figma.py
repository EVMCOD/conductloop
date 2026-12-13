"""Figma connector (personal access token): the credential lives only in the
keychain and travels in Figma's own ``X-Figma-Token`` header, the connection
is tested against ``/v1/me``, the projects of the team and their files become
clean untrusted vault documents, and nothing is ever written to Figma. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, figma  # noqa: E402

TOKEN = "figd_TESTfigmanotreal0123456789"
WRONG = "figd_WRONGfigmatoken0123456789"
NO_SCOPE = "figd_NOSCOPEfigmatoken0123456789"
TEAM = "1234567890"


@pytest.fixture
def fg(tmp_path):
    rec = Recorded.load("figma/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(figma.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'figma'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_credential_is_kept_in_the_keychain_only(fg):
    from ops_dashboard import db
    base.connect("figma", token=TOKEN)
    assert store.get_account("figma")["status"] == "connected"
    assert store.get_account("figma")["account_label"] == "ana (ana@example.test)"
    assert fg["kc"].items and any(TOKEN in v for v in fg["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The token goes in Figma's own header and nowhere else.
    assert fg["rec"].calls[0]["url"] == "https://api.figma.com/v1/me"
    assert fg["rec"].calls[0]["auth"] is None          # never in Authorization
    assert fg["rec"].calls[0]["headers"]["x-figma-token"] == TOKEN
    assert fg["rec"].calls[0]["headers"]["accept"] == "application/json"
    assert all(TOKEN not in c["url"] for c in fg["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(fg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("figma", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "figma" in str(e.value)
    assert WRONG not in str(e.value)                    # the token is not echoed back
    assert fg["kc"].items == {}                        # a refused token is not stored
    assert store.get_account("figma")["status"] != "connected"
    assert store.get_account("figma")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(fg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("figma", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "figma" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert fg["kc"].items == {}
    assert store.get_account("figma")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_the_connector_cannot_read_is_refused(fg):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("figma", token="not-a-figma-token")     # no «figd_» prefix
    assert e.value.code == "bad_token"
    assert "not-a-figma-token" not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("figma", token="figd_short")            # too short to be a PAT
    assert e.value.code == "bad_token"
    assert fg["kc"].items == {}
    assert _docs(db) == {}


def test_the_me_endpoint_is_the_connection_test(fg):
    base.connect("figma", token=TOKEN)
    assert [c["url"] for c in fg["rec"].calls] == ["https://api.figma.com/v1/me"]


def test_sync_ingests_the_projects_and_their_files(fg):
    from ops_dashboard import db
    base.connect("figma", token=TOKEN)
    base.save_config("figma", {"team_id": TEAM})
    assert base.run_sync("figma") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"figma/project/9001", "figma/project/9002",
                         "figma/file/AbCdEfGhIjKlMnOpQrStUv",
                         "figma/file/ZyXwVuTsRqPoNmLkJiHgFe",
                         "figma/file/MnBvCxZxAsQwErTyUiOpLk"}

    title, content, meta = docs["figma/project/9001"]
    assert title == "Website Redesign"
    assert "Figma project 9001" in content
    assert "name: Website Redesign" in content
    assert "team: 1234567890" in content
    assert "files: 2" in content
    assert meta["untrusted"] is True
    assert "figma" in meta["tags"] and "project" in meta["tags"]
    assert meta["url"] == "https://www.figma.com/team/1234567890/project/9001"

    title, content, meta = docs["figma/project/9002"]
    assert title == "Mobile App"
    assert "files: 1" in content
    assert meta["untrusted"] is True and "project" in meta["tags"]

    title, content, meta = docs["figma/file/AbCdEfGhIjKlMnOpQrStUv"]
    assert title == "Homepage wireframes · Website Redesign"
    assert "Figma file AbCdEfGhIjKlMnOpQrStUv" in content
    assert "name: Homepage wireframes" in content
    assert "project: Website Redesign" in content
    assert "version: 120" in content
    assert "role: owner" in content
    assert "updated: 2024-05-02" in content
    assert meta["untrusted"] is True
    assert "figma" in meta["tags"] and "file" in meta["tags"]
    assert "website-redesign" in meta["tags"] and "owner" in meta["tags"]
    assert meta["url"] == "https://www.figma.com/file/AbCdEfGhIjKlMnOpQrStUv"

    title, content, meta = docs["figma/file/ZyXwVuTsRqPoNmLkJiHgFe"]
    assert title == "Design tokens · Website Redesign"
    assert "role: editor" in content
    assert "updated: 2024-04-28" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["figma/file/MnBvCxZxAsQwErTyUiOpLk"]
    assert title == "Onboarding flow · Mobile App"
    assert "project: Mobile App" in content
    assert "updated: 2024-05-01" in content
    assert meta["untrusted"] is True and "file" in meta["tags"]

    # Only the projects and the files were asked for, and nothing was written.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in fg["rec"].calls]
    paths = [u.path for (u, _q) in calls]
    assert "/v1/teams/1234567890/projects" in paths
    assert "/v1/projects/9001/files" in paths
    assert "/v1/projects/9002/files" in paths
    assert fg["rec"].writes() == []
    assert base.run_sync("figma")["unchanged"] == 5


def test_sync_reads_the_files_the_user_named(fg):
    from ops_dashboard import db
    base.connect("figma", token=TOKEN)
    base.save_config("figma", {"file_keys": ["QaWsEdRfTgHyUjIkMlPnBv"]})
    assert base.run_sync("figma") == {"fetched": 1, "inserted_or_updated": 1, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {"figma/file/QaWsEdRfTgHyUjIkMlPnBv"}
    title, content, meta = docs["figma/file/QaWsEdRfTgHyUjIkMlPnBv"]
    assert title == "Design system"
    assert "Figma file QaWsEdRfTgHyUjIkMlPnBv" in content
    assert "name: Design system" in content
    assert "version: 77" in content
    assert "updated: 2024-05-03" in content
    assert "project:" not in content                     # not in a project
    assert meta["untrusted"] is True and "file" in meta["tags"]
    assert fg["rec"].writes() == []


def test_a_sync_without_a_scope_says_what_to_set(fg):
    from ops_dashboard import db
    base.connect("figma", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.run_sync("figma")
    assert e.value.code == "bad_config"
    assert "team id" in str(e.value) and "file keys" in str(e.value)
    assert _docs(db) == {}


def test_the_token_never_leaks(fg):
    from ops_dashboard import db
    base.connect("figma", token=TOKEN)
    base.save_config("figma", {"team_id": TEAM})
    base.run_sync("figma")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("figma"), ensure_ascii=False)
    for call in fg["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] is None                     # never in Authorization
        assert call["headers"]["x-figma-token"] == TOKEN


def test_figma_is_read_only(fg):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("figma")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("figma")["has_writes"] is False
    base.connect("figma", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("figma", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("figma")["permission"] == "read"


def test_the_connector_is_in_the_catalog(fg):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("figma")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#F24E1E"
    assert spec.allowed_hosts == ("api.figma.com",)
    assert "figma" in [c.id for c in base.all_connectors()]
