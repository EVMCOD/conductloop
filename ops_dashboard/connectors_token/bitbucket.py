"""Bitbucket Cloud (username + app password) - read-only: the repositories
the account can reach land in the vault as clean, searchable documents.

The credential is a **Bitbucket app password** and the user name it belongs
to: a pair that identifies one person. The two travel in a single paste -
``<user>:<app_password>`` - and the whole thing lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

The pair travels as HTTP Basic credentials (``Authorization: Basic
base64(<user>:<app_password>)``), which is how Bitbucket Cloud accepts an
app password. The other way - the user name and the app password in the
query string - is not used here: a URL ends up in logs, in error messages
and in the proxy history, and a secret that lives there is a secret that
leaks.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the repositories the account is a member of (name, description,
language and when they were last updated).
"""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.bitbucket.org/2.0"
MAX_REPOS = 25                   # how many repositories are read
MAX_DESC = 600                   # how much of a description is kept

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_HELP = {
    401: ("bitbucket: the user name or the app password was rejected (401). "
          "Paste a valid Bitbucket user name and app password "
          "(Bitbucket -> Settings -> App passwords -> Create app password)."),
    403: ("bitbucket: the credential was accepted but may not read this (403). "
          "Check that the app password belongs to this account, that it has "
          "not been revoked and that it can read the repositories."),
}


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<user>:<app_password>``.

    What the kit gets is the Authorization header Bitbucket accepts (Basic,
    with the user name and the app password) and nothing else. The
    credential itself stays in the keychain: only the header travels.

    The user name is everything before the first colon and the app password
    everything after it, so a user name that is an email address works. A
    paste the connector cannot read is refused before anything is stored,
    and nothing from the paste is echoed back - the message says what is
    wrong, never what was pasted.
    """
    user, sep, password = (paste or "").strip().partition(":")
    user = user.strip()
    password = password.strip()
    if not sep or not user or not password:
        raise ValueError("bitbucket: the credential must be in the form "
                         "user:app_password (for example ana:AAAAbbbb1111)")
    if len(user) > 256 or len(password) > 256:
        raise ValueError("bitbucket: the credential is too long")
    if any(ch.isspace() for ch in user) or any(ch.isspace() for ch in password):
        raise ValueError("bitbucket: paste the credential without spaces")
    raw = (user + ":" + password).encode()
    return dict(header="Basic " + base64.b64encode(raw).decode("ascii"), hosts=())


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Bitbucket resource and map its failures to the kit's errors.

    Bitbucket answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "bitbucket: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", "bitbucket: HTTP " + str(r.status_code), 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", "bitbucket: HTTP " + str(r.status_code), 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "bitbucket: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _flat(value: Any, limit: int = MAX_DESC) -> str:
    """A description, in one line and bounded: a repository description can
    be a whole page, and a vault document is not a page."""
    return " ".join(str(value or "").split())[:limit]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Bitbucket sends ISO timestamps (``2024-05-02T09:15:00.000000+00:00``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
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


def _url(value: Any, fallback: str = "") -> str:
    """Only an https URL is kept; anything else is dropped."""
    url = _text(value)
    return url if url.startswith("https://") else fallback


def _html_url(repo: dict) -> str:
    """The page of the repository: ``links.html.href``."""
    links = repo.get("links")
    links = links if isinstance(links, dict) else {}
    html = links.get("html")
    html = html if isinstance(html, dict) else {}
    return _url(html.get("href"))


def whoami(c: base.TokenClient) -> str:
    """The connection test: the credential is accepted and the account answers."""
    me = _get(c, "/user")
    if not isinstance(me, dict):
        raise base.TokenError("bad_response", "bitbucket: the answer is not a user", 502)
    name = _text(me.get("display_name"))
    nick = _text(me.get("nickname")) or _text(me.get("username"))
    if name and nick:
        return name + " (@" + nick + ")"
    return name or ("@" + nick if nick else "Bitbucket")


def _repositories(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The repositories the account is a member of, and whether there were
    more than we read.

    Bitbucket answers with the rows under ``values`` and a ``next`` link
    when another page is behind: the link says so, so nothing is pruned as
    if the set were complete.
    """
    answer = _get(c, "/repositories", {"role": "member", "pagelen": MAX_REPOS})
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "bitbucket: the answer is not a page", 502)
    values = answer.get("values")
    if not isinstance(values, list):
        raise base.TokenError("bad_response", "bitbucket: the answer has no repositories", 502)
    repos = [r for r in values if isinstance(r, dict)]
    more = bool(_text(answer.get("next")))
    return repos[:MAX_REPOS], more or len(repos) >= MAX_REPOS


def _repo_item(repo: dict) -> base.Item | None:
    """One repository, as a vault document."""
    full_name = _text(repo.get("full_name"))
    name = _text(repo.get("name"))
    if not full_name and not name:
        return None
    title = full_name or name
    language = _text(repo.get("language"))
    updated = _text(repo.get("updated_on"))

    lines = ["Bitbucket repository: " + title]
    if full_name:
        lines.append("full name: " + full_name)
    desc = _flat(repo.get("description"))
    if desc:
        lines.append("description: " + desc)
    if language:
        lines.append("language: " + language)
    if repo.get("is_private") is True:
        lines.append("visibility: private")
    moment = _moment(updated)
    if moment:
        lines.append("updated: " + moment)

    tags = ["bitbucket", "repository"]
    if language:
        tags.append(_slug(language))
    if full_name:
        tags.append(_slug(full_name))
    return base.Item(kind="repository", key=title.replace("/", "-"),
                     title=title,
                     content="\n".join(lines),
                     url=_html_url(repo),
                     updated=_ts(updated),
                     tags=tuple(t for t in tags if t))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the repositories of the account, as vault documents."""
    repos, truncated = _repositories(c)
    for repo in repos:
        item = _repo_item(repo)
        if item is not None:
            yield item
    if truncated:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="bitbucket", name="Bitbucket", auth="token", allowed_hosts=("api.bitbucket.org",),
        description="Repositories you can reach, with their language and last update",
        description_es="Repositorios a los que puedes acceder, con su lenguaje y ultima actualizacion",
        category="work", brand="#0052CC",
        docs_url="https://support.atlassian.com/bitbucket-cloud/docs/app-passwords/",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import repositories into the vault",
                                        base.sync_action("bitbucket"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one secret (the user name + the app
    # password): the connector reads the paste and the kit sends only the
    # Basic header Bitbucket accepts, so the app password never appears in a
    # URL.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Bitbucket con este formato: «user:app_password» (por ejemplo «ana:AAAAbbbbCCCCddddEEEEffff1111»). La app password se crea en Bitbucket -> Settings -> App passwords. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Bitbucket.",
    token_help_en="Paste your Bitbucket credential like this: «username:app_password» (for example «ana:AAAAbbbbCCCCddddEEEEffff1111»). Create the app password in Bitbucket -> Settings -> App passwords. It is stored only in the system keychain. Read-only: nothing is ever written to Bitbucket.",
))
