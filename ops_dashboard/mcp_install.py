"""Installing a server of the MCP catalogue in the local configuration.

The catalogue (``mcp_catalog``) says how a server is started and which keys
it needs. This module writes one of those servers into the local MCP store
(``mcp_hub``), so the person does not have to copy a JSON and paste it into
the form of the page.

What is written is the configuration: the transport, the command, the
address and the variables that are not secrets. The secrets are not
written: their *names* are recorded (so the page can say "missing") and
their values are typed by the person, who puts them in the keychain of the
system.

Installing a server that is already there does not destroy what the person
configured: the entry that exists is kept as it is, and only the names of
the secrets it still lacks are recorded. Adding it twice is therefore the
same as adding it once.

Removing a server is the other half of the same promise: what was added
with one click is taken away with one click, and what goes with it (its
secrets, its policies, its place among the connectors) goes completely.
Removing a server that is not there is not a failure: the answer says
that it was not there.
"""
from __future__ import annotations

from typing import Any

from . import db, mcp_catalog
from . import mcp_hub as hub


def _is_placeholder(value: Any) -> bool:
    """A value that is not a value yet.

    The catalogue writes what the person has to type ("<your MySQL user>")
    instead of a value that would only be wrong.
    """
    text = str(value or "").strip()
    return text.startswith("<") and text.endswith(">")


def plan(server: mcp_catalog.McpServer) -> dict:
    """How the server of the catalogue is written in the local store.

    ``secret_vars`` are the variables whose values only the person knows:
    they are named, never filled. ``needs_values`` are the variables that
    are there but still hold a placeholder.
    """
    http = server.transport == "http" and bool(server.url)
    env: dict[str, str] = {}
    secrets: list[str] = []
    needs: list[str] = []
    for key, value in server.env:
        if hub.SECRETISH_KEY.search(key):
            # The store refuses a secret-looking variable outside the
            # keychain: it is recorded as a secret that is still missing.
            secrets.append(key)
            continue
        env[key] = value
        if _is_placeholder(value):
            needs.append(key)
    for key, _value in server.secret_env:
        secrets.append(key)
    return {
        "transport": "http" if http else "stdio",
        "command": None if http else [server.command, *server.args],
        "url": server.url if http else None,
        "env": env,
        "secret_vars": sorted(set(secrets)),
        "needs_values": sorted(set(needs)),
    }


def _stored(name: str) -> dict | None:
    """The entry of the server in the local store, or nothing.

    A store that cannot be read is a store that has nothing: the install
    answers with the truth of what it could read.
    """
    try:
        return db.get_mcp_server(name)
    except Exception:
        return None


def install(server: mcp_catalog.McpServer) -> dict:
    """Add the server of the catalogue to the local MCP store.

    Returns what the API answers with: the id of the server, whether it was
    already there, and what the person still has to type.
    """
    how = plan(server)
    name = server.id
    already = _stored(name) is not None
    if not already:
        hub.save_server(name, how["transport"], command=how["command"],
                        url=how["url"], env=how["env"])
    if how["secret_vars"] and how["transport"] == "stdio":
        # The names of the secrets the server needs are recorded: the card
        # of the server says "missing" and the person types the values.
        hub.note_secret_vars(name, how["secret_vars"])
    return {
        "id": name,
        "name": server.name,
        "transport": how["transport"],
        "already_installed": already,
        "needs_secrets": how["secret_vars"],
        "needs_values": how["needs_values"],
    }


def uninstall_mcp_server(catalog_id: str) -> dict:
    """Take a server of the catalogue out of the local MCP configuration.

    The other half of the one click: the server that was added with one
    click is taken away with one click too. The entry of the person goes
    with it — its secrets leave the keychain, its policies go with it and
    it stops being one of the connectors.

    Removing a server that is not there is not a failure: the button can
    be pressed twice, and the page can be out of date. The answer says
    whether the server was there (``was_installed``), so the person is
    told the truth either way.
    """
    name = str(catalog_id or "").strip()
    if not name:
        raise hub.HubError("missing_id", "the id of a server is needed")
    was_installed = _stored(name) is not None
    if was_installed:
        hub.remove_server(name)
    return {"id": name, "was_installed": was_installed}
