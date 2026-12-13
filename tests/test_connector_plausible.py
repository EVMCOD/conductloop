"""Plausible connector (site domain + API key): the credential lives only in
the keychain and travels in the ``Authorization: Bearer`` header, the
connection is tested against ``/api/v1/stats/aggregate``, the 30-day stats
and the top pages become clean untrusted vault documents, and nothing is ever
written to Plausible. The key never leaks. Recorded responses, no network."""
from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, plausible  # noqa: E402

SITE = "acme.example.com"
KEY = "plausiBLE_test_key_not_real_0123456789"
WRONG = "plausiBLE_wrong_key_not_real_0123456789"
NO_SCOPE = "plausiBLE_noscope_key_not_real_0123456789"
CREDENTIAL = SITE + "|" + KEY

AGGREGATE = "/api/v1/stats/aggregate"
BREAKDOWN = "/api/v1/stats/breakdown"


@pytest.fixture
def pl(tmp_path):
    rec = Recorded.load("plausible/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(plausible.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'plausible'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def _calls(env):
    """The recorded calls, as (path, query) pairs."""
    out = []
    for call in env["rec"].calls:
        u = urlsplit(call["url"])
        out.append((u.path, dict(parse_qsl(u.query))))
    return out


def test_the_credential_is_kept_in_the_keychain_only(pl):
    from ops_dashboard import db
    base.connect("plausible", token=CREDENTIAL)
    assert store.get_account("plausible")["status"] == "connected"
    assert store.get_account("plausible")["account_label"] == "acme.example.com (12345 visitors)"
    assert pl["kc"].items and any(KEY in v for v in pl["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The key goes in one header and nowhere else.
    assert pl["rec"].calls[0]["auth"] == f"Bearer {KEY}"
    assert all(KEY not in c["url"] for c in pl["rec"].calls)


def test_the_aggregate_endpoint_is_the_connection_test(pl):
    base.connect("plausible", token=CREDENTIAL)
    assert _calls(pl) == [
        (AGGREGATE, {"site_id": SITE, "period": "30d",
                     "metrics": "visitors,pageviews,bounce_rate,visit_duration"})]


def test_a_wrong_key_is_refused_with_a_clear_message(pl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("plausible", token=SITE + "|" + WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "plausible" in str(e.value)
    assert WRONG not in str(e.value)                      # the key is not echoed back
    assert pl["kc"].items == {}                            # a refused key is not stored
    assert store.get_account("plausible")["status"] != "connected"
    assert store.get_account("plausible")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_key_without_permission_is_refused_with_a_clear_message(pl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("plausible", token=SITE + "|" + NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "plausible" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert pl["kc"].items == {}
    assert store.get_account("plausible")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_the_connector_cannot_read_is_refused(pl):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("plausible", token=KEY)                # no site in the paste
    assert e.value.code == "bad_token"
    assert KEY not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("plausible", token="not a domain|" + KEY)
    assert e.value.code == "bad_token"                     # not a site domain
    assert KEY not in str(e.value)
    with pytest.raises(actions.ActionError) as e:
        base.connect("plausible", token=SITE + "|" + KEY + "|extra")
    assert e.value.code == "bad_token"                     # two separators
    assert pl["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_stats_and_the_top_pages(pl):
    from ops_dashboard import db
    base.connect("plausible", token=CREDENTIAL)
    assert base.run_sync("plausible") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "plausible/stats/acme.example.com",
        "plausible/page/pricing",
        "plausible/page/blog-hello-world",
    }

    title, content, meta = docs["plausible/stats/acme.example.com"]
    assert title == "acme.example.com (last 30 days)"
    assert "Plausible stats: acme.example.com" in content
    assert "site: acme.example.com" in content
    assert "period: 30 days" in content
    assert "visitors: 12345" in content
    assert "pageviews: 54321" in content
    assert "bounce rate: 38.5" in content
    assert "visit duration: 112.4" in content
    assert meta["untrusted"] is True
    assert "plausible" in meta["tags"] and "stats" in meta["tags"]

    title, content, meta = docs["plausible/page/pricing"]
    assert title == "/pricing"
    assert "Plausible page: /pricing" in content
    assert "site: acme.example.com" in content
    assert "visitors: 1234" in content
    assert "pageviews: 4321" in content
    assert "bounce rate: 25.0" in content
    assert "visit duration: 96.3" in content
    assert meta["untrusted"] is True
    assert "plausible" in meta["tags"] and "page" in meta["tags"]

    title, content, meta = docs["plausible/page/blog-hello-world"]
    assert title == "/blog/hello-world"
    assert "Plausible page: /blog/hello-world" in content
    assert "visitors: 890" in content
    assert meta["untrusted"] is True

    # Only the aggregate stats and the top pages were asked for, and nothing
    # was written upstream.
    assert _calls(pl)[1:] == [
        (AGGREGATE, {"site_id": SITE, "period": "30d",
                     "metrics": "visitors,pageviews,bounce_rate,visit_duration"}),
        (BREAKDOWN, {"site_id": SITE, "period": "30d",
                     "property": "event:page", "limit": "25"}),
    ]
    assert pl["rec"].writes() == []
    assert base.run_sync("plausible")["unchanged"] == 3


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More pages than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    pages = [{"page": f"/page-{i}", "visitors": i} for i in range(plausible.PAGES_LIMIT + 1)]

    monkeypatch.setattr(plausible, "_aggregate", lambda _c: {"visitors": {"value": 1}})
    monkeypatch.setattr(plausible, "_pages", lambda _c: pages)
    client = SimpleNamespace(parts={"site": SITE})
    items = list(plausible.sync(client, {}))
    assert len([i for i in items if i.kind == "page"]) == plausible.PAGES_LIMIT
    assert items[-1] is base.PARTIAL


def test_the_key_never_leaks(pl):
    from ops_dashboard import db
    base.connect("plausible", token=CREDENTIAL)
    base.run_sync("plausible")
    docs = _docs(db)
    assert KEY not in json.dumps(docs, ensure_ascii=False)
    assert KEY not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert KEY not in json.dumps(base.load_state("plausible"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(KEY not in c["url"] for c in pl["rec"].calls)
    assert all("key=" not in c["url"] and "token=" not in c["url"] for c in pl["rec"].calls)
    assert all(KEY not in str(c["body"]) for c in pl["rec"].calls)
    assert all(c["auth"] == f"Bearer {KEY}" for c in pl["rec"].calls)


def test_plausible_is_read_only(pl):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("plausible")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("plausible")["has_writes"] is False
    base.connect("plausible", token=CREDENTIAL)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("plausible", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("plausible")["permission"] == "read"


def test_the_connector_is_in_the_catalog(pl):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("plausible")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#5856D6"
    assert "plausible" in [c.id for c in base.all_connectors()]
