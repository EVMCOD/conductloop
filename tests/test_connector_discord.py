"""Discord connector (bot token): the token lives only in the keychain and
travels in the ``Authorization: Bot`` header, the connection is tested against
``/users/@me``, the profile of the bot, its guilds and their channels become
clean untrusted vault documents, and nothing is ever written to Discord. The
token never leaks. Recorded responses, no network."""
from __future__ import annotations

import json

import pytest
from token_fake import Recorded, token_env

pytest.importorskip("cryptography")

from ops_dashboard import connector_actions as actions  # noqa: E402
from ops_dashboard import connector_store as store  # noqa: E402
from ops_dashboard.connectors_token import base, discord  # noqa: E402

TOKEN = "discordDummyTokenForTests01"
WRONG = "discordWrongTokenForTests01"
NO_SCOPE = "discordNoScopeTokenForTests01"


@pytest.fixture
def dc(tmp_path):
    rec = Recorded.load("discord/recorded.json")
    with token_env(tmp_path, rec) as env:
        base.register_connector(discord.CONNECTOR)
        yield env


def _docs(db):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT path, title, content, metadata FROM documents "
            "WHERE source = 'discord'").fetchall()
    return {r[0]: (r[1], r[2], json.loads(r[3])) for r in rows}


def test_the_token_is_kept_in_the_keychain_only(dc):
    from ops_dashboard import db
    base.connect("discord", token=TOKEN)
    assert store.get_account("discord")["status"] == "connected"
    assert store.get_account("discord")["account_label"] == "Discord (Ops Bot)"
    assert dc["kc"].items and any(TOKEN in v for v in dc["kc"].items.values())
    assert db.list_connections() == []                   # no plaintext copy in the database
    # The token goes in one header, with the word Discord wants in front of
    # it, and nowhere else.
    assert dc["rec"].calls[0]["url"] == "https://discord.com/api/v10/users/@me"
    assert dc["rec"].calls[0]["auth"] == f"Bot {TOKEN}"
    assert all(TOKEN not in c["url"] for c in dc["rec"].calls)


def test_the_profile_endpoint_is_the_connection_test(dc):
    base.connect("discord", token=TOKEN)
    assert [c["url"] for c in dc["rec"].calls] == [
        "https://discord.com/api/v10/users/@me"]


def test_a_wrong_token_is_refused_with_a_clear_message(dc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("discord", token=WRONG)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "401" in str(e.value) and "discord" in str(e.value)
    assert WRONG not in str(e.value)                     # the token is not echoed back
    assert dc["kc"].items == {}                          # a refused token is not stored
    assert store.get_account("discord")["status"] != "connected"
    assert store.get_account("discord")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_token_without_permission_is_refused_with_a_clear_message(dc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("discord", token=NO_SCOPE)
    assert e.value.code == "unauthorized" and e.value.status == 401
    assert "403" in str(e.value) and "discord" in str(e.value)
    assert NO_SCOPE not in str(e.value)
    assert dc["kc"].items == {}
    assert store.get_account("discord")["last_error"] == "unauthorized"
    assert _docs(db) == {}


def test_a_paste_with_spaces_is_refused_before_anything_is_stored(dc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("discord", token="this is not a token")
    assert e.value.code == "bad_token"
    assert "this is not a token" not in str(e.value)
    assert dc["kc"].items == {}
    assert dc["rec"].calls == []                         # no request was even made
    assert _docs(db) == {}


def test_an_empty_token_is_refused(dc):
    from ops_dashboard import db
    with pytest.raises(actions.ActionError) as e:
        base.connect("discord", token="")
    assert e.value.code == "bad_token"
    assert dc["kc"].items == {}
    assert _docs(db) == {}


def test_sync_ingests_the_bot_its_guilds_and_their_channels(dc):
    from ops_dashboard import db
    base.connect("discord", token=TOKEN)
    assert base.run_sync("discord") == {"fetched": 6, "inserted_or_updated": 6, "unchanged": 0}
    docs = _docs(db)
    assert set(docs) == {
        "discord/bot/9001",
        "discord/guild/1111",
        "discord/guild/2222",
        "discord/channel/1111_3333",
        "discord/channel/1111_4444",
        "discord/channel/2222_5555",
    }

    title, content, meta = docs["discord/bot/9001"]
    assert title == "Ops Bot"
    assert "Discord bot Ops Bot" in content
    assert "id: 9001" in content
    assert "username: ops-bot" in content
    assert "bot: yes" in content
    assert "verified: yes" in content
    assert meta["untrusted"] is True
    assert "discord" in meta["tags"] and "bot" in meta["tags"]

    title, content, meta = docs["discord/guild/1111"]
    assert title == "Acme HQ"
    assert "Discord guild Acme HQ" in content
    assert "id: 1111" in content
    assert "name: Acme HQ" in content
    assert "description: The main server of the company" in content
    assert "owner: yes" in content
    assert "members: 42" in content
    assert meta["untrusted"] is True
    assert "discord" in meta["tags"] and "guild" in meta["tags"]

    _title, content, _meta = docs["discord/guild/2222"]
    assert "name: Acme Labs" in content
    assert "owner: no" in content

    title, content, meta = docs["discord/channel/1111_3333"]
    assert title == "general"
    assert "Discord channel general" in content
    assert "id: 3333" in content
    assert "guild: Acme HQ" in content
    assert "type: text" in content
    assert "topic: Company-wide announcements" in content
    assert "nsfw: no" in content
    assert meta["untrusted"] is True
    assert "discord" in meta["tags"] and "channel" in meta["tags"]

    _title, content, _meta = docs["discord/channel/1111_4444"]
    assert "name: alerts" in content
    assert "topic: On-call alerts" in content

    _title, content, _meta = docs["discord/channel/2222_5555"]
    assert "name: experiments" in content
    assert "guild: Acme Labs" in content

    # Only the resources that were read were asked for, and nothing was
    # written upstream.
    assert [c["url"] for c in dc["rec"].calls] == [
        "https://discord.com/api/v10/users/@me",
        "https://discord.com/api/v10/users/@me",
        "https://discord.com/api/v10/users/@me/guilds",
        "https://discord.com/api/v10/guilds/1111/channels",
        "https://discord.com/api/v10/guilds/2222/channels",
    ]
    assert dc["rec"].writes() == []
    assert base.run_sync("discord")["unchanged"] == 6


def test_the_read_is_capped_and_the_sync_says_it_is_not_complete(monkeypatch):
    """More rows than the caps allow: the read stops at the cap and the sync
    says it did not finish, so nothing is pruned as if the set were
    complete."""
    def fake_get(_c, path, params=None):
        if path == "/users/@me":
            return {"id": "9001", "username": "ops-bot", "global_name": "Ops Bot"}
        if path == "/users/@me/guilds":
            return [{"id": str(i), "name": f"Guild {i}"} for i in range(30)]
        return [{"id": f"c{i}", "name": f"Channel {i}", "guild_id": "0"} for i in range(30)]

    monkeypatch.setattr(discord, "_get", fake_get)
    items = list(discord.sync(None, {}))
    assert len([i for i in items if i.kind == "guild"]) == discord.GUILDS_LIMIT
    assert len([i for i in items if i.kind == "channel"]) == discord.CHANNELS_LIMIT ** 2
    assert items[-1] is base.PARTIAL


def test_the_credential_never_leaks(dc):
    from ops_dashboard import db
    base.connect("discord", token=TOKEN)
    base.run_sync("discord")
    docs = _docs(db)
    assert TOKEN not in json.dumps(docs, ensure_ascii=False)
    assert TOKEN not in json.dumps(store.list_audit(), ensure_ascii=False)
    assert TOKEN not in json.dumps(base.load_state("discord"), ensure_ascii=False)
    # Not in a URL either: the secret travels in one header and nowhere else.
    assert all(TOKEN not in c["url"] for c in dc["rec"].calls)
    assert all("token=" not in c["url"] for c in dc["rec"].calls)
    assert all(TOKEN not in str(c["body"]) for c in dc["rec"].calls)
    assert all(c["auth"] == f"Bot {TOKEN}" for c in dc["rec"].calls)


def test_discord_is_read_only(dc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("discord")
    assert spec is not None and spec.auth == "token"
    assert [a.kind for a in spec.actions.values()] == ["read"]     # no write action at all
    assert base.view("discord")["has_writes"] is False
    base.connect("discord", token=TOKEN)
    with pytest.raises(actions.ActionError) as e:
        base.set_permission("discord", "write")
    assert e.value.code == "no_write_actions"
    assert store.get_account("discord")["permission"] == "read"


def test_the_connector_is_in_the_catalog(dc):
    from ops_dashboard import connector_registry as registry
    spec = registry.get("discord")
    assert spec is not None
    assert spec.description and spec.description_es             # English and Spanish, both
    assert spec.description != spec.description_es
    assert spec.category == "work" and spec.brand == "#5865F2"
    assert "discord" in [c.id for c in base.all_connectors()]
