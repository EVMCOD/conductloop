"""Discord (bot token) - read-only: the profile of the bot, the guilds it is
in and their channels land in the vault as clean, searchable documents.

The credential is a **Discord bot token** (Discord -> Developer Portal -> My
Applications -> your app -> Bot -> Reset Token). It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

Discord wants the word ``Bot`` in front of the token, so the header is
``Authorization: Bot <token>``, and the token travels nowhere else: not in
the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the profile of the bot (``GET /users/@me``), the guilds it is in
(``GET /users/@me/guilds``) and the channels of every guild
(``GET /guilds/{id}/channels``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .. import connector_registry as registry
from . import base

API = "https://discord.com/api/v10"
GUILDS_LIMIT = 25               # how many guilds are read
CHANNELS_LIMIT = 25             # how many channels of a guild are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("discord: the bot token was rejected (401). Paste a valid "
            "Discord bot token (Discord -> Developer Portal -> My "
            "Applications -> your app -> Bot -> Reset Token) and make sure "
            "it has not been revoked.")
AUTH_403 = ("discord: the token was accepted but may not read this (403). "
            "Check that the bot was invited to the guild and that it has the "
            "permissions it needs to read it.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}

# The kinds of channel Discord knows, by the number it answers with.
CHANNEL_TYPES = {0: "text", 1: "voice", 2: "category", 3: "news",
                 4: "store", 5: "news thread", 13: "stage", 15: "forum",
                 16: "media"}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Discord resource and map its failures to the kit's errors.

    Discord answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "discord: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "discord: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"discord: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"discord: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "discord: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Discord sends ISO timestamps (``2024-02-05T09:00:00.000Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = _text(value)
    if not s:
        return 0
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _moment(value: Any) -> str:
    """A timestamp, as a readable moment in UTC."""
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Discord list, whatever shape the answer comes in.

    Discord answers with a plain list; a dict with the rows under ``data`` is
    read too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        rows = answer.get("data")
        if rows is None:
            rows = answer.get(what)
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"discord: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def _yes(value: Any) -> str:
    """A flag, as a word a document can be searched for."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _text(value)


def _channel_type(value: Any) -> str:
    """The kind of a channel, as a word."""
    number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if number is not None:
        return CHANNEL_TYPES.get(int(number), f"type {int(number)}")
    return _text(value)


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the bot answers."""
    me = _get(c, "/users/@me")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "discord: the answer is not a profile", 502)
    name = _text(me.get("global_name")) or _text(me.get("username"))
    return f"Discord ({name})" if name else "Discord"


def _bot_item(me: dict) -> base.Item | None:
    """The profile of the bot, as a vault document."""
    bid = _text(me.get("id"))
    name = _text(me.get("global_name")) or _text(me.get("username"))
    if not bid and not name:
        return None
    lines = [f"Discord bot {name or bid}"]
    for label, value in (("id", bid),
                         ("username", _text(me.get("username"))),
                         ("name", name),
                         ("discriminator", _text(me.get("discriminator"))),
                         ("bot", _yes(me.get("bot"))),
                         ("verified", _yes(me.get("verified"))),
                         ("two factor", _yes(me.get("mfa_enabled")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="bot", key=bid or name, title=name or f"Bot {bid}",
                     content="\n".join(lines),
                     url=f"https://discord.com/users/{quote(bid)}" if bid else "",
                     tags=tuple(t for t in ("discord", "bot") if t)[:10])


def _guild_item(row: dict) -> base.Item | None:
    """One guild, as a vault document."""
    gid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not gid and not name:
        return None
    lines = [f"Discord guild {name or gid}"]
    for label, value in (("id", gid),
                         ("name", name),
                         ("description", _text(row.get("description"))),
                         ("owner", _yes(row.get("owner"))),
                         ("members", _text(row.get("approximate_member_count"))),
                         ("permissions", _text(row.get("permissions")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="guild", key=gid or name, title=name or f"Guild {gid}",
                     content="\n".join(lines),
                     url=f"https://discord.com/channels/{quote(gid)}" if gid else "",
                     tags=tuple(t for t in ("discord", "guild") if t)[:10])


def _channel_item(row: dict, guild: dict) -> base.Item | None:
    """One channel, as a vault document."""
    cid = _text(row.get("id"))
    name = _text(row.get("name"))
    if not cid and not name:
        return None
    guild_id = _text(row.get("guild_id")) or _text(guild.get("id"))
    guild_name = _text(guild.get("name"))
    lines = [f"Discord channel {name or cid}"]
    for label, value in (("id", cid),
                         ("name", name),
                         ("guild", guild_name or guild_id),
                         ("type", _channel_type(row.get("type"))),
                         ("topic", _text(row.get("topic"))),
                         ("position", _text(row.get("position"))),
                         ("nsfw", _yes(row.get("nsfw")))):
        if value:
            lines.append(f"{label}: {value}")
    key = f"{guild_id}/{cid}" if guild_id and cid else (cid or name)
    url = (f"https://discord.com/channels/{quote(guild_id)}/{quote(cid)}"
           if guild_id and cid else "")
    return base.Item(kind="channel", key=key, title=name or f"Channel {cid}",
                     content="\n".join(lines),
                     url=url,
                     tags=tuple(t for t in ("discord", "channel") if t)[:10])


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the profile of the bot, its guilds and their channels, as
    vault documents."""
    me = _get(c, "/users/@me")
    item = _bot_item(me) if isinstance(me, dict) else None
    if item is not None:
        yield item

    rows = _rows(_get(c, "/users/@me/guilds"), "guilds")
    for row in rows[:GUILDS_LIMIT]:
        item = _guild_item(row)
        if item is not None:
            yield item
    if len(rows) >= GUILDS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    for row in rows[:GUILDS_LIMIT]:
        gid = _text(row.get("id"))
        if not gid:
            continue
        channels = _rows(_get(c, f"/guilds/{quote(gid)}/channels"), "channels")
        for channel in channels[:CHANNELS_LIMIT]:
            item = _channel_item(channel, row)
            if item is not None:
                yield item
        if len(channels) >= CHANNELS_LIMIT:
            yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the profile of the bot, its guilds and their channels into the vault",
                             base.sync_action("discord"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="discord", name="Discord", auth="token", allowed_hosts=("discord.com",),
        description="Your Discord bot profile, the guilds it is in and their channels",
        description_es="El perfil de tu bot de Discord, los servidores donde está y sus canales",
        category="work", brand="#5865F2",
        docs_url="https://discord.com/developers/docs/intro",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bot <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bot", whoami=whoami, sync=sync,
    token_help_es="Pega el token de tu bot de Discord (Discord -> Portal de desarrolladores -> Mis aplicaciones -> tu app -> Bot -> Restablecer token). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Discord.",
    token_help_en="Paste your Discord bot token (Discord -> Developer Portal -> My Applications -> your app -> Bot -> Reset Token). It is stored only in the system keychain. Read-only: nothing is ever written to Discord.",
))
