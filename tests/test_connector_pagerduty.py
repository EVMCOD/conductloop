"""PagerDuty connector (API token): the token lives only in the keychain and
travels in the ``Authorization: Token token=<token>`` header, the connection
is tested against ``/users/me``, the incidents and the services become clean
untrusted vault documents, and nothing is ever written to PagerDuty. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, pagerduty  # noqa: E402

TOKEN = "pagerdutyTestTokenNotReal01"
WRONG = "pagerdutyWrongTokenNotReal02"
NO_SCOPE = "pagerdutyNoScopeTokenNotReal03"

AUTH = "Token token=" + TOKEN
ACCEPT = "application/vnd.pagerduty+json;version=2"

ME_URL = "https://api.pagerduty.com/users/me"
INCIDENTS_URL = "https://api.pagerduty.com/incidents?limit=25&sort_by=created_at%3Adesc"
SERVICES_URL = "https://api.pagerduty.com/services?limit=25"


@pytest.fixture
def pd(tmp_path):
    rec = Recorded.load("pagerduty/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(pagerduty.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'pagerduty'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(pd):
    from ops_dashboard import db
    base.connect("pagerduty", token=TOKEN)
    assert store.get_account("pagerduty")["status"] == "connected"
    assert store.get_account("pagerduty")["account_label"] == "Ana Example (ana@example.com)"
    assert pd["kc"].items and any(TOKEN in v for v in pd["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert pd["rec"].calls[0]["url"] == ME_URL
    assert pd["rec"].calls[0]["auth"] == AUTH
    assert all(TOKEN not in c["url"] for c in pd["rec"].calls)


def test_the_users_me_endpoint_is_the_connection_test(pd):
    base.connect("pagerduty", token=TOKEN)
    assert [c["url"] for c in pd["rec"].calls] == [ME_URL]


def test_the_api_version_is_asked_for_in_the_accept_header(pd):
    base.connect("pagerduty", token=TOKEN)
    assert all(c["headers"].get("accept") == ACCEPT for c in pd["rec"].calls)


def test_a_wrong_token_is_refused_with_a_clear_message(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("pagerduty", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "pagerduty" in str(e.value)
    assert TOKEN not in str(e.value)                        # the token is not echoed back
    assert pd["kc"].items == {}                             # a refused token is not stored
    assert store.get_account("pagerduty")["status"] != "connected"
    assert store.get_account("pagerduty")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_that_may_not_read_is_refused_with_a_clear_message(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("pagerduty", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "pagerduty" in str(e.value)
    assert TOKEN not in str(e.value)
    assert pd["kc"].items == {}
    assert store.get_account("pagerduty")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("pagerduty", token="")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert pd["kc"].items == {}
    assert _docs(db) == {}
    assert pd["rec"].calls == []                            # nothing was even asked


def test_a_token_with_spaces_is_refused(pd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("pagerduty", token=TOKEN + " oops")
    assert e.value.code == "bad_token"
    assert TOKEN not in str(e.value)
    assert pd["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_incidents_and_the_services(pd):
    from ops_dashboard import db
    base.connect("pagerduty", token=TOKEN)
    assert base.run_sync("pagerduty") == {"fetched": 5, "inserted_or_updated": 5, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "pagerduty/incident/PINC1",
        "pagerduty/incident/PINC2",
        "pagerduty/incident/PINC3",
        "pagerduty/service/PSRV1",
        "pagerduty/service/PSRV2",
    }

    title, content, meta = docs["pagerduty/incident/PINC1"]
    assert title == "Checkout API returning 500s"
    assert "PagerDuty incident: Checkout API returning 500s" in content
    assert "id: PINC1" in content
    assert "service: Payments API" in content
    assert "status: triggered" in content
    assert "urgency: high" in content
    assert "priority: P1" in content
    assert "created: 2024-05-02 09:15 UTC" in content
    assert "updated: 2024-05-02 10:02 UTC" in content
    assert "summary: Error rate above 5% on the checkout endpoint since the last deploy." in content
    assert "link: https://acme.pagerduty.com/incidents/PINC1" in content
    assert meta["url"] == "https://acme.pagerduty.com/incidents/PINC1"
    assert meta["untrusted"] is True
    assert "pagerduty" in meta["tags"] and "incident" in meta["tags"]

    _title, content, _meta = docs["pagerduty/incident/PINC2"]
    assert "status: acknowledged" in content
    assert "urgency: low" in content
    assert "summary:" not in content                         # an empty summary is not kept

    _title, content, _meta = docs["pagerduty/incident/PINC3"]
    assert "status: resolved" in content
    assert "priority:" not in content                        # neither is an empty priority

    title, content, meta = docs["pagerduty/service/PSRV1"]
    assert title == "Payments API"
    assert "PagerDuty service: Payments API" in content
    assert "id: PSRV1" in content
    assert "status: active" in content
    assert "description: Card payments, refunds and settlements." in content
    assert "created: 2022-03-01 10:00 UTC" in content
    assert "updated: 2024-04-30 08:15 UTC" in content
    assert meta["url"] == "https://acme.pagerduty.com/services/PSRV1"
    assert meta["untrusted"] is True
    assert "pagerduty" in meta["tags"] and "service" in meta["tags"]

    _title, content, _meta = docs["pagerduty/service/PSRV2"]
    assert "description:" not in content                     # an empty description is not kept

    # Only the user, the incidents and the services were asked for, and
    # nothing was written upstream.
    assert [c["url"] for c in pd["rec"].calls] == [ME_URL, INCIDENTS_URL, SERVICES_URL]
    assert pd["rec"].writes() == []
    assert base.run_sync("pagerduty")["unchanged"] == 5


def test_the_reads_are_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More incidents than the cap allows: the read stops at the cap and the
    sync says it did not finish, so nothing is pruned as if the set were
    complete."""
    incidents = [dict(id="PINC" + str(i), title="Incident " + str(i), status="triggered")
                 for i in range(pagerduty.MAX_INCIDENTS + 1)]

    def _fake_get(_c, path, _params=None):
        if path == "/incidents":
            return dict(incidents=incidents, more=True)
        return dict(services=[], more=False)

    monkeypatch.setattr(pagerduty, "_get", _fake_get)
    items = list(pagerduty.sync(None, {}))
    assert len([i for i in items if i.kind == "incident"]) == pagerduty.MAX_INCIDENTS
    assert items[-1] is base.PARTIAL


def test_a_page_behind_is_reported_as_incomplete(monkeypatch):
    """PagerDuty says with ``more`` that another page is behind: the sync
    says so."""
    monkeypatch.setattr(pagerduty, "_get",
                        lambda _c, path, _params=None: (
                            dict(incidents=[dict(id="PINC1", title="Checkout down", status="triggered")],
                                 more=True)
                            if path == "/incidents" else dict(services=[], more=False)))
    items = list(pagerduty.sync(None, {}))
    assert items[-1] is base.PARTIAL


def test_the_token_never_leaks(pd):
    from ops_dashboard import db
    base.connect("pagerduty", token=TOKEN)
    base.run_sync("pagerduty")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("pagerduty"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in pd["rec"].calls)
    assert all("token=" not in c["url"] for c in pd["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in pd["rec"].calls)
    assert all(c["auth"] == AUTH for c in pd["rec"].calls)
    # The header carries the token the way PagerDuty wants it, and nothing
    # else does.
    assert all(c["auth"] == "Token token=" + TOKEN for c in pd["rec"].calls)


def test_pagerduty_is_read_only(pd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("pagerduty")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("pagerduty")["has_writes"] is False
    base.connect("pagerduty", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("pagerduty", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("pagerduty")["permission"] == "read"


def test_the_connector_is_in_the_catalog(pd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("pagerduty")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#06AC38"
    assert "pagerduty" in [c.id for c in base.all_connectors()]
