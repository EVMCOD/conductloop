"""Datadog connector (API key + application key): the two keys live only in
the keychain and travel in the ``DD-API-KEY`` and ``DD-APPLICATION-KEY``
headers, the connection is tested with ``/api/v1/validate``, the monitors
become clean untrusted vault documents, and nothing is ever written to
Datadog. The keys never leak. Recorded responses, no network.
"""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, datadog  # noqa: E402

# Fake keys: alphanumeric words, long enough to be a key and short enough
# that no secret scanner mistakes them for one.
API_KEY = "datadogApiKeyNotReal01"
APP_KEY = "datadogAppKeyNotReal02"
TOKEN = API_KEY + ":" + APP_KEY
WRONG = "datadogWrongApiKeyNotReal03:datadogWrongAppKeyNotReal04"
NO_SCOPE = "datadogNoScopeApiKeyNotReal05:datadogNoScopeAppKeyNotReal06"
INVALID = "datadogInvalidApiKeyNotReal07:datadogInvalidAppKeyNotReal08"

VALIDATE = "https://api.datadoghq.com/api/v1/validate"
MONITORS = "https://api.datadoghq.com/api/v1/monitor?page_size=25"


@pytest.fixture
def dd(tmp_path):
    rec = Recorded.load("datadog/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(datadog.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'datadog'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_keys_are_kept_in_the_keychain_only(dd):
    from ops_dashboard import db
    base.connect("datadog", token=TOKEN)
    assert store.get_account("datadog")["status"] == "connected"
    assert store.get_account("datadog")["account_label"] == "Datadog"
    assert dd["kc"].items and any(TOKEN in v for v in dd["kc"].items.values())
    assert db.list_connections() == []                      # no plaintext copy in the database
    # The keys go in their own headers and nowhere else.
    assert dd["rec"].calls[0]["url"] == VALIDATE
    assert dd["rec"].calls[0]["headers"]["dd-api-key"] == API_KEY
    assert dd["rec"].calls[0]["headers"]["dd-application-key"] == APP_KEY
    assert dd["rec"].calls[0]["auth"] is None               # no Authorization header at all
    assert all(TOKEN not in c["url"] for c in dd["rec"].calls)


def test_the_validation_is_the_connection_test(dd):
    base.connect("datadog", token=TOKEN)
    assert [c["url"] for c in dd["rec"].calls] == [VALIDATE]
    assert dd["rec"].calls[0]["method"] == "GET"


def test_a_wrong_credential_is_refused_with_a_clear_message(dd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("datadog", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "datadog" in str(e.value)
    assert WRONG not in str(e.value)                        # the keys are not echoed back
    assert API_KEY not in str(e.value) and APP_KEY not in str(e.value)
    assert dd["kc"].items == {}                             # a refused credential is not stored
    assert store.get_account("datadog")["status"] != "connected"
    assert store.get_account("datadog")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_without_permission_is_refused_with_a_clear_message(dd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("datadog", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "datadog" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert dd["kc"].items == {}
    assert store.get_account("datadog")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_credential_that_datadog_rejects_is_refused(dd):
    """Datadog may answer 200 and say the keys are not valid: the credential
    is still refused, and the keys are still not echoed back."""
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("datadog", token=INVALID)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "datadog" in str(e.value)
    assert INVALID not in str(e.value)
    assert dd["kc"].items == {}
    assert _docs(db) == {}


def test_a_credential_that_is_not_two_keys_is_refused(dd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("datadog", token="onlyOneKeyNotReal")
    assert e.value.code == "bad_token"
    assert "onlyOneKeyNotReal" not in str(e.value)
    assert dd["kc"].items == {}
    assert _docs(db) == {}
    with pytest.raises(actions.ActionError) as e:
        base.connect("datadog", token="threePartsNotReal:twoPartsNotReal:more")
    assert e.value.code == "bad_token"
    assert "threePartsNotReal" not in str(e.value)
    assert dd["kc"].items == {}
    assert _docs(db) == {}


def test_an_empty_credential_is_refused(dd):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("datadog", token="")
    assert e.value.code == "bad_token"
    assert dd["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_monitors(dd):
    from ops_dashboard import db
    base.connect("datadog", token=TOKEN)
    assert base.run_sync("datadog") == {"fetched": 3, "inserted_or_updated": 3, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "datadog/monitor/1234567",
        "datadog/monitor/2345678",
        "datadog/monitor/3456789",
    }

    title, content, meta = docs["datadog/monitor/1234567"]
    assert title == "Checkout latency"
    assert "Datadog monitor: Checkout latency" in content
    assert "id: 1234567" in content
    assert "name: Checkout latency" in content
    assert "type: metric alert" in content
    assert "state: OK" in content
    assert "message: Latency under 500ms for 5 minutes" in content
    assert "tags: env:prod, team:payments" in content
    assert "created: 2024-04-01 10:00 UTC" in content
    assert "modified: 2024-05-02 09:15 UTC" in content
    assert "link: https://app.datadoghq.com/monitors/1234567" in content
    assert meta["untrusted"] is True
    assert "datadog" in meta["tags"] and "monitor" in meta["tags"]
    assert "ok" in meta["tags"] and "env-prod" in meta["tags"]

    title, content, meta = docs["datadog/monitor/2345678"]
    assert title == "Database connections"
    assert "type: query alert" in content
    assert "state: WARN" in content
    assert "warn" in meta["tags"]

    title, content, meta = docs["datadog/monitor/3456789"]
    assert title == "Payments API health"
    assert "type: service check" in content
    assert "state: ALERT" in content
    assert "message: The endpoint is not responding" in content
    assert "alert" in meta["tags"]

    # Only the monitors were asked for, and nothing was written upstream.
    assert [c["url"] for c in dd["rec"].calls] == [VALIDATE, MONITORS]
    assert dd["rec"].writes() == []
    assert base.run_sync("datadog")["unchanged"] == 3


def test_the_keys_never_leak(dd):
    from ops_dashboard import db
    base.connect("datadog", token=TOKEN)
    base.run_sync("datadog")
    docs = _docs(db)
    assert API_KEY not in json.dumps(docs, ensure_ascii=False)
    assert APP_KEY not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("datadog"), ensure_ascii=False)
    assert TOKEN not in str(store.get_account("datadog"))
    # Not in a URL either: the keys travel in two headers and nowhere else.
    assert all(API_KEY not in c["url"] for c in dd["rec"].calls)
    assert all(APP_KEY not in c["url"] for c in dd["rec"].calls)
    assert all(c["auth"] is None for c in dd["rec"].calls)
    for call in dd["rec"].calls:
        assert call["headers"]["dd-api-key"] == API_KEY
        assert call["headers"]["dd-application-key"] == APP_KEY
        assert API_KEY not in str(call["body"]) and APP_KEY not in str(call["body"])


def test_datadog_is_read_only(dd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("datadog")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("datadog")["has_writes"] is False
    base.connect("datadog", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("datadog", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("datadog")["permission"] == "read"


def test_the_connector_is_in_the_catalog(dd):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("datadog")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#632CA6"
    assert "datadog" in [c.id for c in base.all_connectors()]
