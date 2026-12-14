"""Ghost CMS (site domain + Content API key) — read-only: the most recent
posts of the site land in the vault as clean, searchable documents.

The credential is a **Ghost Content API key** plus the domain of the site it
belongs to. The two travel in a single paste — ``<dominio>|<clave>`` — and the
whole thing lives only in the OS keychain (``connector_tokens``): it is never
written to the database, never logged, never echoed back in an error and never
pasted into a document.

Ghost's Content API does not take the key in a header: it takes it in the
query string (``?key=<clave>``), the way the provider documents it. So the key
travels in the query of the two reads this connector makes and nowhere else:
not in a header, not in a path, not in a body, not in a document and not in a
message the user sees. It never leaves the site the user gave.

The site domain is the one host that is not known in advance, so it travels
with the credential: the kit only talks to it over https and only when it
resolves to a public address, the same rule the RSS connector applies to the
feeds the user configures.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the 25 most recent posts of the site.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

POSTS_LIMIT = 25                      # how many recent posts are read
POST_FIELDS = "id,title,slug,url,excerpt,published_at,updated_at"
CREDENTIAL_FORMAT = "dominio|clave"
NO_ARGUMENTS = dict(type="object", properties={}, required=[])

# A Ghost site answers under its own domain (``acme.com``, ``blog.acme.com``
# or the custom domain of the publication). The value is never echoed back in
# an error: the message says what is wrong, not what was pasted.
DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
                       r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
# A Ghost Content API key is a short alphanumeric string.
KEY_RE = re.compile(r"^[A-Za-z0-9]{16,64}$")

# The two failures a user can fix by themselves. The key is never part of the
# message: a message can end up in a log, in the audit trail or on screen.
AUTH_401 = ("ghost: the Content API key was rejected (401). Paste a valid key "
            "(Ghost → Settings → Integrations → Add Content API key) and make "
            "sure it has not been revoked.")
AUTH_403 = ("ghost: the key was accepted but may not read this (403). Check "
            "that the key belongs to this site, that it has not been revoked "
            "and that the site answers on the domain you gave.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _domain(raw: str) -> str:
    """The domain of the site, from ``acme.com`` or ``https://acme.com``.

    The value is never echoed back in an error: the message says what is
    wrong, not what was pasted.
    """
    host = (raw or "").strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].strip()
    if ":" in host:                    # a port is not part of the domain
        host = host.split(":", 1)[0].strip()
    if not DOMAIN_RE.fullmatch(host):
        raise ValueError("ghost: the domain must be the host of your Ghost "
                         "site (for example acme.com)")
    return host


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<dominio>|<clave>``.

    What the kit gets is the site it may talk to and the key it may read
    with; the credential itself stays in the keychain and only the key in
    the query of a request travels.
    """
    domain, sep, key = (paste or "").strip().partition("|")
    if not sep:
        raise ValueError("ghost: the credential must be «" + CREDENTIAL_FORMAT + "»")
    host = _domain(domain)
    key = key.strip()
    if not key:
        raise ValueError("ghost: the credential must be «" + CREDENTIAL_FORMAT + "»")
    if not KEY_RE.fullmatch(key):
        raise ValueError("ghost: the Content API key does not have the "
                         "expected shape")
    return dict(domain=host, key=key, hosts=(host,))


def _site(c: base.TokenClient) -> str:
    """The domain of the site, from the parts of the credential."""
    host = str(c.parts.get("domain") or "").strip()
    if not host:
        raise base.TokenError("bad_config", "ghost: the credential has no domain", 400)
    return host


def _key(c: base.TokenClient) -> str:
    """The Content API key, from the parts of the credential."""
    key = str(c.parts.get("key") or "").strip()
    if not key:
        raise base.TokenError("not_connected", "ghost: the key is missing", 409)
    return key


def _url(c: base.TokenClient, path: str) -> str:
    """The Content API of the site the user gave."""
    return "https://" + _site(c) + "/ghost/api/content" + path


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Ghost resource and map its failures to the kit's errors.

    Ghost answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    query = dict(params or {})
    query["key"] = _key(c)
    r = c.request("GET", _url(c, path), params=query)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found",
                              "ghost: the site does not answer (404). Check "
                              "the domain: a Ghost site answers under "
                              "/ghost/api/content.", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "ghost: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", "ghost: HTTP " + str(r.status_code), 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", "ghost: HTTP " + str(r.status_code), 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "ghost: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Ghost sends ISO timestamps (``2024-05-07T10:00:00.000Z``)."""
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


def _day(value: Any) -> str:
    """A timestamp, as a readable day in UTC."""
    ts = _ts(value)
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d") if ts else ""


def _plain(value: Any, limit: int = 600) -> str:
    """The excerpt of a post: Ghost sends it as HTML.

    The markup is dropped and the entities are resolved, so the document
    holds readable text and not noise that the brain would search.
    """
    s = _text(value)
    if not s:
        return ""
    s = re.sub(r"<\s*br\s*/?\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<\s*/\s*p\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()[:limit]


def _posts(answer: Any) -> list[dict]:
    """The posts of a Ghost answer."""
    if not isinstance(answer, dict):
        raise base.TokenError("bad_response", "ghost: the answer is not an object", 502)
    if answer.get("errors"):
        raise base.TokenError("bad_response", "ghost: the answer failed", 502)
    posts = answer.get("posts")
    if not isinstance(posts, list):
        raise base.TokenError("bad_response", "ghost: the answer has no posts", 502)
    return [p for p in posts if isinstance(p, dict)]


def _more(answer: Any, read: int) -> bool:
    """Whether the site had more posts behind the page that was read."""
    if not isinstance(answer, dict):
        return False
    meta = answer.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    pagination = meta.get("pagination")
    pagination = pagination if isinstance(pagination, dict) else {}
    total = pagination.get("total")
    if isinstance(total, (int, float)) and not isinstance(total, bool):
        return int(total) > read
    return False


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the site answers."""
    answer = _get(c, "/settings/")
    site = answer.get("site") if isinstance(answer, dict) else None
    site = site if isinstance(site, dict) else {}
    title = _text(site.get("title"))
    domain = _site(c)
    if title:
        return title + " (" + domain + ")"
    return "Ghost (" + domain + ")"


def _post_item(post: dict) -> base.Item | None:
    """One post, as a vault document."""
    pid = _text(post.get("id"))
    title = _text(post.get("title"))
    slug = _text(post.get("slug"))
    if not pid and not title:
        return None
    lines = ["Ghost post " + (title or pid)]
    for label, value in (("id", pid),
                         ("title", title),
                         ("slug", slug),
                         ("published", _day(post.get("published_at"))),
                         ("updated", _day(post.get("updated_at"))),
                         ("excerpt", _plain(post.get("excerpt")))):
        if value:
            lines.append(label + ": " + value)
    url = _text(post.get("url"))
    return base.Item(kind="post", key=pid or _slug(slug or title),
                     title=title or pid, content="\n".join(lines), url=url,
                     updated=_ts(post.get("updated_at")) or _ts(post.get("published_at")),
                     tags=("ghost", "post"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the recent posts of the site, as vault documents."""
    answer = _get(c, "/posts/", dict(limit=POSTS_LIMIT, fields=POST_FIELDS))
    posts = _posts(answer)
    for post in posts[:POSTS_LIMIT]:
        item = _post_item(post)
        if item is not None:
            yield item
    if _more(answer, len(posts)) or len(posts) > POSTS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="ghost", name="Ghost", auth="token",
        # The site of a Ghost publication is a domain the user gives, so
        # there is no fixed host to allow: the host travels with the
        # credential (the RSS connector keeps its place the same way).
        allowed_hosts=("sites.user-configured.invalid",),
        description="Your Ghost site: the most recent posts, searchable in the vault",
        description_es="Tu sitio Ghost: las entradas más recientes, buscables en el vault",
        category="work", brand="#15171A",
        docs_url="https://ghost.org/docs/content-api/",
        actions=dict(
            sync=registry.ActionSpec("sync", "read",
                                     "Import the recent posts into the vault",
                                     base.sync_action("ghost"),
                                     input_schema=NO_ARGUMENTS),
        )),
    # The credential is more than one secret (the domain + the Content API
    # key): the connector reads the paste and the kit keeps it in the
    # keychain. The domain is not in ``allowed_hosts`` — it travels with the
    # credential, and the kit checks that it resolves to a public address.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Ghost con este formato: «dominio|clave» (por ejemplo «acme.com|abcdef0123456789abcdef01»). La clave se crea en Ghost → Ajustes → Integraciones → Añadir clave de API de contenido. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Ghost.",
    token_help_en="Paste your Ghost credential like this: «domain|key» (for example «acme.com|abcdef0123456789abcdef01»). Create the key in Ghost → Settings → Integrations → Add Content API key. It is stored only in the system keychain. Read-only: nothing is ever written to Ghost.",
))
