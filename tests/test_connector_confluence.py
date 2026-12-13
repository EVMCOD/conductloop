"""Confluence connector (site + email + API token): the credential lives only
in the keychain, the connection is tested against ``/wiki/api/v2/spaces``,
the recent pages become clean untrusted vault documents, and nothing is ever
written to Confluence. The credential never leaks. Recorded responses, no
network."""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, confluence  # noqa: E402

SITE = "acme.atlassian.net"
EMAIL = "ana@example.test"
TOKEN = "atlassian-token-not-real"
WRONG = "atlassian-token-wrong"
NO_SCOPE = "atlassian-token-no-scope"
CREDENTIAL = f"{SITE}|{EMAIL}:{TOKEN}"
WRONG_CREDENTIAL = f"{SITE}|{EMAIL}:{WRONG}"
NO_SCOPE_CREDENTIAL = f"{SITE}|{EMAIL}:{NO_SCOPE}"
HEADER = "Basic " + base64.b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()


@pytest.fixture
def cf(tmp_path):
    rec = Recorded.load("confluence/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(confluence.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'confluence'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _split(url):
    return urlsplit(url)


def test_the_credential_is_kept_in_the_keychain_only(cf):
    from ops_dashboard import db
    base.connect("confluence", token=CREDENTIAL)
    assert store.get_account("confluence")["status"] == "connected"
    assert store.get_account("confluence")["account_label"] == "Engineering (acme.atlassian.net)"
    assert cf["kc"].items and any(CREDENTIAL in v for v in cf["kc"].items.values())
    assert db.list_connections() == []                 # no plaintext copy in the database
    # The credential goes in the Authorization header and nowhere else.
    assert cf["rec"].calls[0]["url"] == "https://acme.atlassian.net/wiki/api/v2/spaces?limit=1"
    assert cf["rec"].calls[0]["auth"] == HEADER
    assert all(CREDENTIAL not in c["url"] for c in cf["rec"].calls)


def test_a_wrong_credential_is_refused_with_a_clear_message(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("confluence", token=WRONG_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "confluence" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert cf["kc"].items == {}                          # a refused credential is not stored
    assert store.get_account("confluence")["status"] != "connected"
    assert store.get_account("confluence")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_account_without_permission_is_refused_with_a_clear_message(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("confluence", token=NO_SCOPE_CREDENTIAL)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "confluence" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert cf["kc"].items == {}
    assert store.get_account("confluence")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_a_site_is_refused(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("confluence", token=f"{EMAIL}:{TOKEN}")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)                      # the token is not echoed back
    assert cf["kc"].items == {}
    assert _docs(db) == {}


def test_a_site_that_is_not_a_host_is_refused(cf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("confluence", token=f"confluence|{EMAIL}:{TOKEN}")
    assert e.value.code == "bad_token"
    assert cf["kc"].items == {}
    assert _docs(db) == {}


def test_the_site_may_be_pasted_as_a_url():
    parts = confluence.credential(f"https://{SITE}/wiki|{EMAIL}:{TOKEN}")
    assert parts["site"] == SITE
    assert parts["hosts"] == (SITE,)
    assert parts["header"] == HEADER


def test_the_spaces_endpoint_is_the_connection_test(cf):
    base.connect("confluence", token=CREDENTIAL)
    assert [c["url"] for c in cf["rec"].calls] == [
        "https://acme.atlassian.net/wiki/api/v2/spaces?limit=1"]


def test_sync_ingests_the_recent_pages(cf):
    from ops_dashboard import db
    base.connect("confluence", token=CREDENTIAL)
    result = base.run_sync("confluence")
    assert result["fetched"] == 2 and result["inserted_or_updated"] == 2
    assert result["unchanged"] == 0
    docs = _docs(db)
    assert sorted(docs) == ["confluence/page/2001", "confluence/page/2002"]

    title, content, meta = docs["confluence/page/2001"]
    assert title == "Q3 Roadmap"
    assert "Confluence page 2001" in content
    assert "title: Q3 Roadmap" in content
    assert "space: 1001" in content
    assert "status: current" in content
    assert "version: 7" in content
    assert "updated: 2024-05-01" in content
    assert meta["untrusted"] is True
    assert "confluence" in meta["tags"] and "page" in meta["tags"]
    assert meta["url"] == "https://acme.atlassian.net/wiki/spaces/ENG/pages/2001/Q3+Roadmap"

    title, content, meta = docs["confluence/page/2002"]
    assert title == "Renovación del contrato — Example SL"
    assert "space: 1002" in content
    assert "version: 3" in content
    assert "updated: 2024-04-28" in content
    assert meta["untrusted"] is True
    assert meta["url"] == ("https://acme.atlassian.net/wiki/spaces/OPS/pages/2002/"
                           "Renovaci%C3%B3n+del+contrato")

    # Only the pages were asked for, and nothing was written upstream.
    calls = [(_split(c["url"]), dict(parse_qsl(_split(c["url"]).query)))
             for c in cf["rec"].calls]
    pages = [q for (u, q) in calls if u.path == "/wiki/api/v2/pages"]
    assert pages and pages[0]["limit"] == "25"
    assert pages[0]["sort"] == "-modified-date"
    assert cf["rec"].writes() == []
    assert base.run_sync("confluence")["unchanged"] == 2


def test_the_credential_never_leaks(cf):
    from ops_dashboard import db
    base.connect("confluence", token=CREDENTIAL)
    base.run_sync("confluence")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert CREDENTIAL not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("confluence"), ensure_ascii=False)
    for call in cf["rec"].calls:
        assert TOKEN not in call["url"]
        assert TOKEN not in str(call["body"])
        assert call["auth"] == HEADER                  # only in the Authorization header


def test_confluence_is_read_only(cf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("confluence")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("confluence")["has_writes"] is False
    base.connect("confluence", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("confluence", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("confluence")["permission"] == "read"


def test_the_connector_is_in_the_catalog(cf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("confluence")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#1868DB"
    assert "confluence" in [c.id for c in base.all_connectors()]
