"""Resend connector (API key): the key lives only in the keychain and travels
in the ``Authorization: Bearer`` header, the connection is tested against
``/domains``, the domains and the audiences become clean untrusted vault
documents, and nothing is ever written to Resend. The key never leaks.
Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, resend  # noqa: E402

TOKEN = "re_TEST_api_key_not_real_0123456789"
WRONG = "re_WRONG_api_key_not_real"
NO_SCOPE = "re_NOSCOPE_api_key_not_real"


@pytest.fixture
def rs(tmp_path):
    rec = Recorded.load("resend/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(resend.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'resend'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_key_is_kept_in_the_keychain_only(rs):
    from ops_dashboard import db
    base.connect("resend", token=TOKEN)
    assert store.get_account("resend")["status"] == "connected"
    assert store.get_account("resend")["account_label"] == "Resend (2 domains)"
    assert rs["kc"].items and any(TOKEN in v for v in rs["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert rs["rec"].calls[0]["url"] == "https://api.resend.com/domains"
    assert rs["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in rs["rec"].calls)


def test_the_domains_endpoint_is_the_connection_test(rs):
    base.connect("resend", token=TOKEN)
    assert [c["url"] for c in rs["rec"].calls] == [
        "https://api.resend.com/domains"]


def test_a_wrong_key_is_refused_with_a_clear_message(rs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("resend", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "resend" in str(e.value)
    assert WRONG not in str(e.value)                        # the key is not echoed back
    assert rs["kc"].items == {}                            # a refused key is not stored
    assert store.get_account("resend")["status"] != "connected"
    assert store.get_account("resend")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(rs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("resend", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "resend" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert rs["kc"].items == {}
    assert store.get_account("resend")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_key_is_refused(rs):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("resend", token="")
    assert e.value.code == "bad_token"
    assert rs["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_domains_and_the_audiences(rs):
    from ops_dashboard import db
    base.connect("resend", token=TOKEN)
    assert base.run_sync("resend") == {"fetched": 4, "inserted_or_updated": 4, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "resend/domain/d91cd9bd-1176-453e-8fc1-35364d380206",
        "resend/domain/b2f1c8d4-3a77-4c8e-9f2a-1d0e5b6c7a89",
        "resend/audience/78261eea-8f8b-4381-83c6-79fa7120f1cf",
        "resend/audience/3f8a1c22-9d4e-4f2a-8b77-6c1d2e3f4a5b",
    }

    title, content, meta = docs["resend/domain/d91cd9bd-1176-453e-8fc1-35364d380206"]
    assert title == "acme.example.com"
    assert "Resend domain: acme.example.com" in content
    assert "domain: acme.example.com" in content
    assert "domain id: d91cd9bd-1176-453e-8fc1-35364d380206" in content
    assert "status: verified" in content
    assert "region: us-east-1" in content
    assert "created: 2024-02-11 10:05 UTC" in content
    assert "record: SPF (verified)" in content
    assert "record: DKIM (verified)" in content
    assert "record: MX (verified)" in content
    assert "v=spf1" not in content                          # the DNS values are not copied
    assert meta["untrusted"] is True
    assert "resend" in meta["tags"] and "domain" in meta["tags"] and "verified" in meta["tags"]

    title, content, meta = docs["resend/domain/b2f1c8d4-3a77-4c8e-9f2a-1d0e5b6c7a89"]
    assert title == "news.acme.example.com"
    assert "status: pending" in content
    assert "region: eu-west-1" in content
    assert "record: SPF (pending)" in content
    assert meta["untrusted"] is True

    title, content, meta = docs["resend/audience/78261eea-8f8b-4381-83c6-79fa7120f1cf"]
    assert title == "Registered Users"
    assert "Resend audience: Registered Users" in content
    assert "audience: Registered Users" in content
    assert "audience id: 78261eea-8f8b-4381-83c6-79fa7120f1cf" in content
    assert "created: 2024-01-15 09:00 UTC" in content
    assert meta["untrusted"] is True
    assert "resend" in meta["tags"] and "audience" in meta["tags"]

    title, content, _meta = docs["resend/audience/3f8a1c22-9d4e-4f2a-8b77-6c1d2e3f4a5b"]
    assert title == "Weekly Newsletter"
    assert "created: 2024-03-22 16:45 UTC" in content

    # Only the domains and the audiences were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in rs["rec"].calls] == [
        "https://api.resend.com/domains",
        "https://api.resend.com/domains",
        "https://api.resend.com/audiences",
    ]
    assert rs["rec"].writes() == []
    assert base.run_sync("resend")["unchanged"] == 4


def test_the_most_recent_audience_comes_first(rs):
    """The audiences are read from the most recent one to the oldest."""
    from ops_dashboard import db
    base.connect("resend", token=TOKEN)
    base.run_sync("resend")
    with db.db() as conn:
        paths = [r[0] for r in conn.execute(
            "SELECT path FROM documents WHERE source = 'resend' "
            "AND substr(path, 1, 16) = 'resend/audience/' ORDER BY rowid").fetchall()]
    assert paths == ["resend/audience/3f8a1c22-9d4e-4f2a-8b77-6c1d2e3f4a5b",
                     "resend/audience/78261eea-8f8b-4381-83c6-79fa7120f1cf"]


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More domains and audiences than the caps allow: the read stops at the
    cap and the sync says it did not finish, so nothing is pruned as if the
    set were complete."""
    domains = [dict(id=f"d{i:04d}", name=f"domain{i}.example.com", status="verified")
               for i in range(resend.DOMAINS_LIMIT + 1)]
    audiences = [dict(id=f"a{i:04d}", name=f"Audience {i}", created_at="2024-01-01T00:00:00Z")
                 for i in range(resend.AUDIENCES_LIMIT + 1)]

    monkeypatch.setattr(resend, "_domains", lambda _c: (domains, True))
    monkeypatch.setattr(resend, "_audiences", lambda _c: (audiences, True))
    items = list(resend.sync(None, {}))
    assert len([i for i in items if i.kind == "domain"]) == resend.DOMAINS_LIMIT
    assert len([i for i in items if i.kind == "audience"]) == resend.AUDIENCES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(rs):
    from ops_dashboard import db
    base.connect("resend", token=TOKEN)
    base.run_sync("resend")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("resend"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in rs["rec"].calls)
    assert all("token=" not in c["url"] for c in rs["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in rs["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in rs["rec"].calls)


def test_resend_is_read_only(rs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("resend")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("resend")["has_writes"] is False
    base.connect("resend", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("resend", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("resend")["permission"] == "read"


def test_the_connector_is_in_the_catalog(rs):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("resend")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#000000"
    assert "resend" in [c.id for c in base.all_connectors()]
