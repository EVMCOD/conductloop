"""Plausible Analytics (site domain + API key) — read-only: the 30-day
aggregate stats of the site and its top pages land in the vault as clean,
searchable documents.

The credential is a **Plausible API key** plus the site it belongs to: the
key of a team and the domain of the site (``acme.example.com``). The two
travel in a single paste — ``<site>|<key>`` — and the whole thing lives only
in the OS keychain (``connector_tokens``): it is never written to the
database, never logged, never put in a URL and never pasted into a document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body. The site
domain is not a secret: it travels in the query string (``site_id``), the
way the Plausible API asks for it.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the aggregate stats of the last 30 days (visitors, pageviews, bounce
rate, visit duration) and the 25 top pages of the same period.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://plausible.io/api/v1"
PERIOD = "30d"                  # the period that is read
METRICS = "visitors,pageviews,bounce_rate,visit_duration"
PAGES_LIMIT = 25                # how many top pages are read
CREDENTIAL_FORMAT = "site|api_key"

# A Plausible site is a domain (``acme.example.com``, ``www.acme.com``).
# The site id is not a secret, but it is still checked: a value that cannot
# be a domain is refused before anything is stored.
SITE_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$")

# The two failures a user can fix by themselves. The credential is never
# part of the message: a message can end up in a log, in the audit trail or
# on screen.
AUTH_HELP = {
    401: ("plausible: the API key was rejected (401). Paste a valid Plausible "
          "API key (Plausible → Settings → API keys) and make sure it is not "
          "revoked."),
    403: ("plausible: the key was accepted but may not read this site (403). "
          "Check that the key belongs to the site and that it has not expired."),
}


def _site(raw: str) -> str:
    """The site domain, from ``acme.example.com`` or the full URL.

    The value is never echoed back in an error: the message says what is
    wrong, not what was pasted.
    """
    host = (raw or "").strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].split("?", 1)[0].strip()
    if not SITE_RE.fullmatch(host):
        raise ValueError("plausible: the site must be a domain "
                         "(for example acme.example.com)")
    return host


def credential(paste: str) -> dict[str, Any]:
    """Read the paste: ``<site>|<api_key>``.

    What the kit gets is the site it may read and the header the connector
    builds; the credential itself stays in the keychain and only the header
    travels.
    """
    site, sep, key = (paste or "").strip().partition("|")
    if not sep:
        raise ValueError("plausible: the credential must be «" + CREDENTIAL_FORMAT + "»")
    host = _site(site)
    key = key.strip()
    if not key or "|" in key:
        raise ValueError("plausible: the credential must be «" + CREDENTIAL_FORMAT + "»")
    if len(key) > 4096 or any(ch.isspace() for ch in key):
        raise ValueError("plausible: paste the API key without spaces")
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    return dict(site=host, header="Bearer " + key, hosts=())


def _site_of(c: base.TokenClient) -> str:
    """The site the credential is about."""
    site = str(c.parts.get("site") or "").strip()
    if not site:
        raise base.TokenError("bad_config", "plausible: the credential has no site", 400)
    return site


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Plausible resource and map its failures to the kit's errors.

    Plausible answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "plausible: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"plausible: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"plausible: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "plausible: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _number(value: Any) -> float | None:
    """A metric of an answer, whatever shape it comes in.

    Plausible sends the aggregate metrics wrapped in a ``value`` and the
    breakdown metrics as plain numbers; both are read here.
    """
    if isinstance(value, dict):
        value = value.get("value")
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _count(value: float | None) -> str:
    """A number of people or of views: whole, no decimals."""
    return "" if value is None else str(int(value))


def _decimal(value: float | None) -> str:
    """A rate or a duration: one decimal is enough to read it."""
    return "" if value is None else f"{value:.1f}"


def _aggregate(c: base.TokenClient) -> dict:
    """The aggregate stats of the last 30 days, as Plausible sends them."""
    answer = _get(c, "/stats/aggregate",
                  {"site_id": _site_of(c), "period": PERIOD, "metrics": METRICS})
    results = answer.get("results") if isinstance(answer, dict) else None
    if not isinstance(results, dict):
        raise base.TokenError("bad_response", "plausible: the answer has no stats", 502)
    return results


def _pages(c: base.TokenClient) -> list[dict]:
    """The top pages of the last 30 days, whatever shape the answer has."""
    answer = _get(c, "/stats/breakdown",
                  {"site_id": _site_of(c), "period": PERIOD,
                   "property": "event:page", "limit": PAGES_LIMIT})
    results = answer.get("results") if isinstance(answer, dict) else None
    if isinstance(results, dict):
        results = list(results.values())
    if not isinstance(results, list):
        raise base.TokenError("bad_response", "plausible: the answer is not a list of pages", 502)
    return [p for p in results if isinstance(p, dict)]


def _page_path(page: dict) -> str:
    """The path of a page: ``/pricing``."""
    path = _text(page.get("page"))
    if not path:
        # The property name is the key of the row; if it is not there, the
        # first text of the row that looks like a path is the path.
        for value in page.values():
            if isinstance(value, str) and value.strip().startswith("/"):
                path = value.strip()
                break
    return path


def _page_key(path: str) -> str:
    """A stable key for a path: ``/blog/hello-world`` → ``blog-hello-world``."""
    return _slug(path) or "home"


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the site answers."""
    site = _site_of(c)
    visitors = _number(_aggregate(c).get("visitors"))
    if visitors is None:
        return site
    return f"{site} ({int(visitors)} visitors)"


def _metric_lines(results: dict) -> list[str]:
    """The metrics of a row, as the lines of a document."""
    lines = []
    for label, metric, fmt in (("visitors", "visitors", _count),
                               ("pageviews", "pageviews", _count),
                               ("bounce rate", "bounce_rate", _decimal),
                               ("visit duration", "visit_duration", _decimal)):
        value = fmt(_number(results.get(metric)))
        if value:
            lines.append(f"{label}: {value}")
    return lines


def _stats_item(site: str, results: dict) -> base.Item:
    """The aggregate stats of the site, as a vault document."""
    lines = [f"Plausible stats: {site}",
             f"site: {site}",
             "period: 30 days"]
    lines.extend(_metric_lines(results))
    lines.append("visit duration unit: seconds")
    return base.Item(kind="stats", key=site, title=f"{site} (last 30 days)",
                     content="\n".join(lines),
                     url=f"https://{site}",
                     tags=("plausible", "stats", _slug(site)))


def _page_item(site: str, page: dict) -> base.Item:
    """One top page, as a vault document."""
    path = _page_path(page)
    lines = [f"Plausible page: {path}",
             f"site: {site}",
             f"page: {path}",
             "period: 30 days"]
    lines.extend(_metric_lines(page))
    return base.Item(kind="page", key=_page_key(path), title=path,
                     content="\n".join(lines),
                     url=f"https://{site}{path}" if path.startswith("/") else "",
                     tags=("plausible", "page", _slug(site)))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the aggregate stats and the top pages, as vault documents."""
    site = _site_of(c)
    yield _stats_item(site, _aggregate(c))
    pages = _pages(c)
    for page in pages[:PAGES_LIMIT]:
        if _page_path(page):
            yield _page_item(site, page)
    if len(pages) >= PAGES_LIMIT:
        # A full page means there may be more behind it: say so, so nothing
        # is pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="plausible", name="Plausible", auth="token", allowed_hosts=("plausible.io",),
        description="Web analytics: visitors, pageviews and the top pages of your site",
        description_es="Analítica web: visitantes, páginas vistas y las páginas más vistas de tu sitio",
        category="work", brand="#5856D6",
        docs_url="https://plausible.io/docs/api-reference",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import stats and top pages into the vault",
                                        base.sync_action("plausible"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The credential is more than one secret (the site + the API key): the
    # connector reads the paste and the kit sends only the header Plausible
    # asks for. The key never travels in a URL, a body or a document.
    token_mode="keychain", auth_scheme="", whoami=whoami, sync=sync, credential=credential,
    token_help_es="Pega tu credencial de Plausible con este formato: «sitio|clave» (por ejemplo «acme.example.com|clave_api»). La clave se crea en Plausible → Ajustes → Claves API. Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Plausible.",
    token_help_en="Paste your Plausible credential like this: «site|key» (for example «acme.example.com|api_key»). Create the key in Plausible → Settings → API keys. It is stored only in the system keychain. Read-only: nothing is ever written to Plausible.",
))
