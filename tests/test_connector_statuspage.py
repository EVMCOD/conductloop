"""Statuspage connector (API token): the token lives only in the keychain and
travels in the ``Authorization: OAuth`` header, the connection is tested
against ``/pages``, the status pages, their components and the recent
incidents become clean untrusted vault documents, and nothing is ever
written to Statuspage. The token never leaks. Recorded responses, no
network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, statuspage  # noqa: E402

TOKEN = "statuspageDummyTokenForTests01"
WRONG = "statuspageWrongTokenForTests01"
NO_SCOPE = "statuspageNoScopeTokenForTests01"


@pytest.fixture
def sp(tmp_path):
    rec = Recorded.load("statuspage/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(statuspage.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'statuspage'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(sp):
    from ops_dashboard import db
    base.connect("statuspage", token=TOKEN)
    assert store.get_account("statuspage")["status"] == "connected"
    assert store.get_account("statuspage")["account_label"] == "Statuspage (2 pages)"
    assert sp["kc"].items and any(TOKEN in v for v in sp["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header, with the word Statuspage wants in front
    # of it, and nowhere else.
    assert sp["rec"].calls[0]["url"] == "https://api.statuspage.io/v1/pages"
    assert sp["rec"].calls[0]["auth"] == f"OAuth {TOKEN}"
    assert all(TOKEN not in c["url"] for c in sp["rec"].calls)


def test_the_pages_endpoint_is_the_connection_test(sp):
    base.connect("statuspage", token=TOKEN)
    assert [c["url"] for c in sp["rec"].calls] == [
        "https://api.statuspage.io/v1/pages"]


def test_a_wrong_token_is_refused_with_a_clear_message(sp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("statuspage", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "statuspage" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert sp["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("statuspage")["status"] != "connected"
    assert store.get_account("statuspage")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(sp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("statuspage", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "statuspage" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert sp["kc"].items == {}
    assert store.get_account("statuspage")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(sp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("statuspage", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert sp["kc"].items == {}
    assert sp["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(sp):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("statuspage", token="")
    assert e.value.code == "bad_token"
    assert sp["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_pages_their_components_and_the_incidents(sp):
    from ops_dashboard import db
    base.connect("statuspage", token=TOKEN)
    assert base.run_sync("statuspage") == {"fetched": 8, "inserted_or_updated": 8, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "statuspage/page/abc123",
        "statuspage/page/def456",
        "statuspage/component/abc123_c1",
        "statuspage/component/abc123_c2",
        "statuspage/component/def456_c3",
        "statuspage/incident/abc123_i1",
        "statuspage/incident/abc123_i2",
        "statuspage/incident/def456_i3",
    }

    title, content, meta = docs["statuspage/page/abc123"]
    assert title == "Acme Status"
    assert "Statuspage page Acme Status" in content
    assert "id: abc123" in content
    assert "name: Acme Status" in content
    assert "subdomain: acme" in content
    assert "description: Status of the Acme services" in content
    assert "updated at: 2024-02-05 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "statuspage" in meta["tags"] and "page" in meta["tags"]

    _title, content, _meta = docs["statuspage/page/def456"]
    assert "name: Acme API Status" in content
    assert "subdomain: api-acme" in content

    title, content, meta = docs["statuspage/component/abc123_c1"]
    assert title == "Website · operational"
    assert "Statuspage component Website" in content
    assert "id: c1" in content
    assert "page: Acme Status" in content
    assert "status: operational" in content
    assert "description: The public website" in content
    assert "group: Core" in content
    assert meta["untrusted"] is True
    assert "statuspage" in meta["tags"] and "component" in meta["tags"]

    title, content, _meta = docs["statuspage/component/abc123_c2"]
    assert title == "API · degraded performance"
    assert "status: degraded performance" in content

    title, content, meta = docs["statuspage/incident/abc123_i1"]
    assert title == "Elevated error rates · investigating"
    assert "Statuspage incident Elevated error rates" in content
    assert "id: i1" in content
    assert "page: Acme Status" in content
    assert "status: investigating" in content
    assert "impact: minor" in content
    assert "created at: 2024-02-05 08:40 UTC" in content
    assert "update: investigating (2024-02-05 08:45 UTC)" in content
    assert "update: identified (2024-02-05 09:05 UTC)" in content
    assert meta["untrusted"] is True
    assert "statuspage" in meta["tags"] and "incident" in meta["tags"]

    _title, content, _meta = docs["statuspage/incident/abc123_i2"]
    assert "status: resolved" in content
    assert "impact: maintenance" in content
    assert "resolved at: 2024-01-28 14:12 UTC" in content

    _title, content, _meta = docs["statuspage/component/def456_c3"]
    assert "name: Edge" in content
    assert "page: Acme API Status" in content

    _title, content, _meta = docs["statuspage/incident/def456_i3"]
    assert "Statuspage incident Cache outage" in content
    assert "impact: major" in content

    # Only the pages and their resources were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in sp["rec"].calls] == [
        "https://api.statuspage.io/v1/pages",
        "https://api.statuspage.io/v1/pages",
        "https://api.statuspage.io/v1/pages/abc123/components",
        "https://api.statuspage.io/v1/pages/abc123/incidents",
        "https://api.statuspage.io/v1/pages/def456/components",
        "https://api.statuspage.io/v1/pages/def456/incidents",
    ]
    assert sp["rec"].writes() == []
    assert base.run_sync("statuspage")["unchanged"] == 8


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/pages":
            return [{"id": str(i), "name": f"Page {i}"} for i in range(30)]
        if path.endswith("/components"):
            return [{"id": f"c{i}", "name": f"Component {i}"} for i in range(30)]
        return [{"id": f"i{i}", "name": f"Incident {i}"} for i in range(30)]

    monkeypatch.setattr(statuspage, "_get", fake_get)
    items = list(statuspage.sync(None, {}))
    assert len([i for i in items if i.kind == "page"]) == statuspage.PAGES_LIMIT
    assert len([i for i in items if i.kind == "component"]) == statuspage.COMPONENTS_LIMIT ** 2
    assert len([i for i in items if i.kind == "incident"]) == statuspage.INCIDENTS_LIMIT ** 2
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(sp):
    from ops_dashboard import db
    base.connect("statuspage", token=TOKEN)
    base.run_sync("statuspage")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("statuspage"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in sp["rec"].calls)
    assert all("token=" not in c["url"] for c in sp["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in sp["rec"].calls)
    assert all(c["auth"] == f"OAuth {TOKEN}" for c in sp["rec"].calls)


def test_statuspage_is_read_only(sp):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("statuspage")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("statuspage")["has_writes"] is False
    base.connect("statuspage", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("statuspage", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("statuspage")["permission"] == "read"


def test_the_connector_is_in_the_catalog(sp):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("statuspage")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1B6AC9"
    assert "statuspage" in [c.id for c in base.all_connectors()]
