"""Typeform connector (personal access token): the token lives only in the
keychain and travels in the ``Authorization: Bearer`` header, the connection
is tested against ``/me``, the forms and their recent responses become clean
untrusted vault documents, and nothing is ever written to Typeform. The token
never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, typeform  # noqa: E402

TOKEN = "typeform_TEST_personal_access_token_not_real"
WRONG = "typeform_WRONG_personal_token_test"
NO_SCOPE = "typeform_NOSCOPE_personal_token_test"


@pytest.fixture
def tf(tmp_path):
    rec = Recorded.load("typeform/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(typeform.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents WHERE source = 'typeform'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(tf):
    from ops_dashboard import db
    base.connect("typeform", token=TOKEN)
    assert store.get_account("typeform")["status"] == "connected"
    assert store.get_account("typeform")["account_label"] == "Ana Ruiz (ana@acme.example.com)"
    assert tf["kc"].items and any(TOKEN in v for v in tf["kc"].items.values())
    assert db.list_connections() == []                     # no plaintext copy in the database
    # The token goes in one header and nowhere else.
    assert tf["rec"].calls[0]["url"] == "https://api.typeform.com/me"
    assert tf["rec"].calls[0]["auth"] == f"Bearer {TOKEN}"
    assert all(TOKEN not in c["url"] for c in tf["rec"].calls)


def test_the_me_endpoint_is_the_connection_test(tf):
    base.connect("typeform", token=TOKEN)
    assert [c["url"] for c in tf["rec"].calls] == [
        "https://api.typeform.com/me"]


def test_a_wrong_token_is_refused_with_a_clear_message(tf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("typeform", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "typeform" in str(e.value)
    assert WRONG not in str(e.value)                        # the token is not echoed back
    assert tf["kc"].items == {}                            # a refused token is not stored
    assert store.get_account("typeform")["status"] != "connected"
    assert store.get_account("typeform")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(tf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("typeform", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "typeform" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert tf["kc"].items == {}
    assert store.get_account("typeform")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_an_empty_token_is_refused(tf):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("typeform", token="")
    assert e.value.code == "bad_token"
    assert tf["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_forms_and_the_recent_responses(tf):
    from ops_dashboard import db
    base.connect("typeform", token=TOKEN)
    assert base.run_sync("typeform") == {"fetched": 6, "inserted_or_updated": 6, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "typeform/form/Fdb1aBcDeFgH",
        "typeform/form/Klm2XyZ1234",
        "typeform/form/Pqr5Tuv6789",
        "typeform/response/Fdb1aBcDeFgH:01HZX8QK3M7P2N",
        "typeform/response/Fdb1aBcDeFgH:01HZX8QK3M7P3O",
        "typeform/response/Klm2XyZ1234:01HZX8R2L9W4K1",
    }

    title, content, meta = docs["typeform/form/Fdb1aBcDeFgH"]
    assert title == "Customer Feedback Survey"
    assert "Typeform form: Customer Feedback Survey" in content
    assert "form id: Fdb1aBcDeFgH" in content
    assert "created: 2024-03-01 10:00 UTC" in content
    assert "last updated: 2024-04-20 09:30 UTC" in content
    assert "fields: 2" in content
    assert "field: How would you rate our support? (rating)" in content
    assert "field: What can we improve? (long_text)" in content
    assert meta["untrusted"] is True
    assert meta["url"] == "https://form.typeform.com/to/Fdb1aBcDeFgH"
    assert "typeform" in meta["tags"] and "form" in meta["tags"]

    title, content, meta = docs["typeform/response/Fdb1aBcDeFgH:01HZX8QK3M7P2N"]
    assert title == "Customer Feedback Survey (2024-04-25 11:30 UTC)"
    assert "Typeform response: Customer Feedback Survey" in content
    assert "form: Customer Feedback Survey (Fdb1aBcDeFgH)" in content
    assert "submitted: 2024-04-25 11:30 UTC" in content
    assert "How would you rate our support?: 5" in content
    assert "What can we improve?: Faster answers, please." in content
    assert meta["untrusted"] is True
    assert "typeform" in meta["tags"] and "response" in meta["tags"]

    _title, content, _meta = docs["typeform/response/Klm2XyZ1234:01HZX8R2L9W4K1"]
    assert "What is your name?: Luis García" in content
    assert "Will you attend?: yes" in content

    # Only the account, the forms and their responses were asked for, and
    # nothing was written upstream.
    assert [c["url"] for c in tf["rec"].calls] == [
        "https://api.typeform.com/me",
        "https://api.typeform.com/forms?page_size=25",
        "https://api.typeform.com/forms/Fdb1aBcDeFgH/responses?page_size=10",
        "https://api.typeform.com/forms/Klm2XyZ1234/responses?page_size=10",
        "https://api.typeform.com/forms/Pqr5Tuv6789/responses?page_size=10",
    ]
    assert tf["rec"].writes() == []
    assert base.run_sync("typeform")["unchanged"] == 6


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More forms and responses than the caps allow: the read stops at the
    cap and the sync says it did not finish, so nothing is pruned as if the
    set were complete."""
    forms = [dict(id=f"F{i:03d}", title=f"Form {i}") for i in range(typeform.FORMS_LIMIT + 1)]
    responses = [dict(response_id=f"R{i:03d}", submitted_at="2024-04-25T11:30:00Z", answers=[])
                 for i in range(typeform.RESPONSES_LIMIT + 1)]

    monkeypatch.setattr(typeform, "_forms", lambda _c: (forms, True))
    monkeypatch.setattr(typeform, "_responses", lambda _c, _form_id: (responses, True))
    items = list(typeform.sync(None, {}))
    assert len([i for i in items if i.kind == "form"]) == typeform.FORMS_LIMIT
    assert len([i for i in items if i.kind == "response"]) == (
        typeform.RESPONSES_LIMIT * typeform.TOP_FORMS_LIMIT)
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(tf):
    from ops_dashboard import db
    base.connect("typeform", token=TOKEN)
    base.run_sync("typeform")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("typeform"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in tf["rec"].calls)
    assert all("token=" not in c["url"] for c in tf["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in tf["rec"].calls)
    assert all(c["auth"] == f"Bearer {TOKEN}" for c in tf["rec"].calls)


def test_typeform_is_read_only(tf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("typeform")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("typeform")["has_writes"] is False
    base.connect("typeform", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("typeform", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("typeform")["permission"] == "read"


def test_the_connector_is_in_the_catalog(tf):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("typeform")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#262627"
    assert "typeform" in [c.id for c in base.all_connectors()]
