"""The Website Health & QA checker: one public URL, looked at from here.

The two workflows of the catalog that talk about a website — *Website Health &
Uptime Check* and *Website QA & Broken Links Audit* — need something the
prompt cannot have: the real answer of a real page. This module is that
answer. It fetches a page once, measures how long it took, reads the HTML
and says what is wrong with it.

The report is small and plain, so the agent can paste it into the prompt of
the workflow:

    status_code            the HTTP status of the page (200, 404, 500 …)
    latency_ms             how long the page took to answer
    title                  the title of the page
    meta_description       the description of the page
    h1_count               the headings of level one
    img_missing_alt_count  the images without a text for the screen reader
    link_count             the links of the page
    broken_link_candidates the links that go nowhere
    warnings               what is wrong: no title, no description, slow, error

Two rules are the whole point of the module:

* **Only a public http(s) URL is fetched.** The scheme has to be http or
  https, and the host has to be a public address: the loopback, the private
  ranges (10/8, 172.16/12, 192.168/16), the link-local (169.254/16, the
  address of the metadata of the clouds) and every other address that is not
  a public one are refused before a single byte is sent. The name is
  resolved first (DNS), so a name that points inside is refused too, and the
  answer of the DNS is judged against the same list. Every hop of a
  redirect is judged like the first one, before it is followed: a page
  that redirects to the loopback never gets the request.
* **It never crashes.** A name that does not resolve, a server that is down,
  a certificate that is wrong, a timeout: all of them come back as a report
  with ``ok: false`` and the reason, never as an exception. A page that is
  down is an answer, not a bug of the app.

The body of the page is capped (512 KB) and the wait is short (8 s): this is
a check of a page, not a download of a site.
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request

# How long the app waits for the page. A short one: the person is waiting,
# and a server that does not answer in eight seconds is not coming back.
TIMEOUT = 8.0
# The most the app reads of a page: enough for the head of a document, and
# nothing like a download.
MAX_BODY_BYTES = 512 * 1024
# A page that takes longer than this is slow, and the report says so.
SLOW_MS = 2000
# The longest URL the app looks at.
MAX_URL_LEN = 2000
# The most broken-link candidates the report carries: a page with a thousand
# of them is one problem, not a thousand.
MAX_BROKEN_CANDIDATES = 50
# The name of the app in the request: the site may answer differently to a
# browser and to a robot, and it should answer to both.
USER_AGENT = "ConductLoop-url-qa"
# The only schemes that are looked at. A file, an ftp or a data URL is not
# a page of the web.
ALLOWED_SCHEMES = ("http", "https")

# The names that are never a public host, whatever the DNS says.
_BLOCKED_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})
# The endings of the names that are never a public host (a machine of a
# local network: "printer.local", "db.internal").
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain")
# The ranges that are never a public address. The private ranges of the RFC
# 1918 and the link-local, written down so the rule is visible and not only
# implied by the library.
_BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "0.0.0.0/8",          # this network
        "10.0.0.0/8",         # private
        "100.64.0.0/10",      # carrier-grade NAT
        "127.0.0.0/8",        # loopback
        "169.254.0.0/16",     # link-local (the metadata of the clouds)
        "172.16.0.0/12",      # private
        "192.0.0.0/24",       # IETF protocol assignments
        "192.168.0.0/16",     # private
        "198.18.0.0/15",      # benchmarking
        "224.0.0.0/4",        # multicast
        "240.0.0.0/4",        # reserved
        "::/128",             # unspecified
        "::1/128",            # loopback
        "fc00::/7",           # unique local
        "fe80::/10",          # link-local
        "ff00::/8",           # multicast
    )
)

# The codes of the answers that mean "this URL may not be looked at": the
# API answers them with a 400, and the check is not even started. The name
# that does not resolve is one of them: there is no page there to check.
# Every other failure (the server is down, the certificate is wrong, the
# wait ran out) is a report with ``ok: false``: the URL was good, the site
# was not there.
REFUSAL_CODES = frozenset({
    "bad_url",
    "bad_scheme",
    "credentials_refused",
    "dns_failed",
    "host_not_public",
    "url_too_long",
})


class UrlQaError(Exception):
    """The URL may not be looked at: it is malformed, or it points inside.

    ``code`` is what the API answers (``bad_url``, ``bad_scheme``,
    ``host_not_public`` …) and ``message`` is what the person reads.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# The resolver of a name: the addresses it points to right now.
Resolver = Callable[[str], list[str]]


@dataclass(frozen=True)
class Fetched:
    """What came back from the site: the status, the body, the final URL."""

    status: int
    body: bytes
    final_url: str
    content_type: str = ""
    truncated: bool = False


# The one that opens the URL: it returns what the site answered.
Opener = Callable[[str], Fetched]


@dataclass
class PageFacts:
    """What the QA of a page says about the page itself."""

    title: str = ""
    meta_description: str = ""
    h1_count: int = 0
    img_missing_alt_count: int = 0
    link_count: int = 0
    broken_link_candidates: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "meta_description": self.meta_description,
            "h1_count": self.h1_count,
            "img_missing_alt_count": self.img_missing_alt_count,
            "link_count": self.link_count,
            "broken_link_candidates": list(self.broken_link_candidates),
        }


# ── the guard: only a public URL is opened ────────────────────────────────

def _is_public_ip(address: str) -> bool:
    """True when the address is a public one.

    False for the loopback, for the private ranges, for the link-local, for
    the reserved and for everything the library does not call global. An
    IPv4-mapped IPv6 address is judged as the IPv4 it carries.
    """
    try:
        ip = ipaddress.ip_address((address or "").split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if any(ip in network for network in _BLOCKED_NETWORKS):
        return False
    return bool(ip.is_global)


def _resolve(host: str) -> list[str]:
    """The addresses of a name: what it points to right now."""
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    out: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            out.append(sockaddr[0])
    return out


def _check_host(host: str, *, resolver: Resolver | None = None) -> None:
    """Refuse a host that is not a public one.

    A name is resolved and every address it points to is judged: a name that
    points inside is refused even when it sounds public. An address written
    in the URL is judged without asking the DNS.
    """
    name = (host or "").strip().lower().rstrip(".")
    if not name:
        raise UrlQaError("bad_url", "the url has no host")
    if name in _BLOCKED_NAMES or name.endswith(_BLOCKED_SUFFIXES):
        raise UrlQaError("host_not_public", f"{name} is not a public address")
    try:
        ipaddress.ip_address(name)
    except ValueError:
        pass
    else:
        if not _is_public_ip(name):
            raise UrlQaError("host_not_public", f"{name} is not a public address")
        return
    resolve = resolver or _resolve
    try:
        addresses = resolve(name)
    except OSError as exc:
        raise UrlQaError("dns_failed", f"{name} could not be resolved") from exc
    if not addresses:
        raise UrlQaError("dns_failed", f"{name} could not be resolved")
    for address in addresses:
        if not _is_public_ip(address):
            raise UrlQaError("host_not_public", f"{name} is not a public address")


def validate_url(url: object, *, resolver: Resolver | None = None) -> str:
    """The URL, checked: an http(s) URL of a public host.

    Raises ``UrlQaError`` when it may not be looked at. The URL comes back
    as it was written (trimmed), because that is what the person asked for.
    """
    if not isinstance(url, str) or not url.strip():
        raise UrlQaError("bad_url", "url is required and must be a string")
    raw = url.strip()
    if len(raw) > MAX_URL_LEN:
        raise UrlQaError("url_too_long", "the url is too long")
    parts = urlparse(raw)
    scheme = (parts.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UrlQaError("bad_scheme", "only http and https urls can be checked")
    try:
        host = parts.hostname
        parts.port  # noqa: B018 - the property raises on an invalid port
    except ValueError as exc:
        raise UrlQaError("bad_url", "the url has an invalid port") from exc
    if not host:
        raise UrlQaError("bad_url", "the url has no host")
    if parts.username or parts.password:
        raise UrlQaError("credentials_refused", "the url must not carry credentials")
    _check_host(host, resolver=resolver)
    return raw


# ── the fetch: one page, once ─────────────────────────────────────────────

def _status_of(response) -> int:
    """The status of an answer, whatever the object calls it."""
    for name in ("status", "code"):
        value = getattr(response, name, None)
        if isinstance(value, int):
            return value
    return 0


def _header(response, name: str) -> str:
    """One header of an answer, or an empty string."""
    headers = getattr(response, "headers", None)
    if not headers:
        return ""
    try:
        return str(headers.get(name, "") or "")
    except Exception:
        return ""


def _read_capped(response) -> tuple[bytes, bool]:
    """The body of the answer, up to the cap. (body, was it cut)"""
    chunks: list[bytes] = []
    total = 0
    truncated = False
    while True:
        chunk = response.read(64 * 1024)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total >= MAX_BODY_BYTES:
            truncated = True
            break
    return b"".join(chunks)[:MAX_BODY_BYTES], truncated


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect is checked before it is followed.

    The library would follow it to any address, the loopback and the
    private ranges included: checking only the first URL would leave the
    door open. Here every hop is judged like the first one, before the
    request that would go inside is made.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            validate_url(newurl)
        except UrlQaError as exc:
            raise UrlQaError("redirect_blocked",
                             "the redirect points to an address that cannot be checked") from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _final_url(response, fallback: str) -> str:
    """The address the answer came from: the last one of the redirects."""
    for name in ("url", "geturl"):
        value = getattr(response, name, None)
        if callable(value):
            value = value()
        if isinstance(value, str) and value:
            return value
    return fallback


def _open(url: str) -> Fetched:
    """The GET of the page: a short wait, a capped body.

    An HTTP error is not an exception here: the site answered, and the
    status is the answer. The body of the error page is read too — a 404
    with a title is still a page to judge.
    """
    request = Request(url, method="GET", headers={  # noqa: S310 - the URL was checked, and every redirect of it is checked again
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Encoding": "identity",
    })
    # The opener of this call: the one of urllib with the redirects
    # guarded. It is built here and not installed everywhere: the app
    # shares one opener with everything else, and this check is ours.
    opener = urllib.request.build_opener(_GuardedRedirects)
    try:
        with opener.open(request, timeout=TIMEOUT) as response:  # noqa: S310 - the URL was checked
            body, truncated = _read_capped(response)
            return Fetched(
                status=_status_of(response),
                body=body,
                final_url=_final_url(response, url),
                content_type=_header(response, "content-type"),
                truncated=truncated,
            )
    except HTTPError as exc:
        try:
            body, truncated = _read_capped(exc)
        except Exception:
            body, truncated = b"", False
        return Fetched(
            status=int(exc.code),
            body=body,
            final_url=_final_url(exc, url),
            content_type=_header(exc, "content-type"),
            truncated=truncated,
        )


# ── the page: what the HTML says ──────────────────────────────────────────

def _clean(text: str) -> str:
    """The text of the page in one line: the spaces of the source folded."""
    return " ".join((text or "").split())


def _broken_reason(href: str) -> str:
    """Why a link looks broken, or "" when it looks like a real one.

    A link with no address, a link that goes to the top of the same page
    and a link that runs a script are the three ways of a link that goes
    nowhere. ``mailto:`` and ``tel:`` are real addresses and are left
    alone.
    """
    if not href:
        return "missing_href"
    lowered = href.lower()
    if lowered.startswith("javascript:"):
        return "javascript_link"
    if lowered in ("#", "#!"):
        return "placeholder_anchor"
    return ""


class _QaParser(HTMLParser):
    """The reader of the page: the title, the description and the numbers.

    The standard library of Python is enough: no dependency, no HTML that
    nobody controls.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.facts = PageFacts()
        self.title_parts: list[str] = []
        self._in_title = False
        self._anchor: dict | None = None
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        name = tag.lower()
        values = {key.lower(): (value or "") for key, value in attrs}
        if name == "title":
            self._in_title = True
        elif name == "meta":
            if values.get("name", "").strip().lower() == "description":
                description = _clean(values.get("content", ""))
                if description and not self.facts.meta_description:
                    self.facts.meta_description = description
        elif name == "h1":
            self.facts.h1_count += 1
        elif name == "img":
            if not values.get("alt", "").strip():
                self.facts.img_missing_alt_count += 1
        elif name == "a":
            self.facts.link_count += 1
            self._anchor = {"href": values.get("href", "")}
            self._anchor_text = []

    def handle_endtag(self, tag) -> None:
        name = tag.lower()
        if name == "title":
            self._in_title = False
        elif name == "a":
            self._finish_anchor()

    def handle_data(self, data) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._anchor is not None:
            self._anchor_text.append(data)

    def _finish_anchor(self) -> None:
        href = str((self._anchor or {}).get("href", "")).strip()
        text = _clean(" ".join(self._anchor_text))[:80]
        reason = _broken_reason(href)
        if reason and len(self.facts.broken_link_candidates) < MAX_BROKEN_CANDIDATES:
            self.facts.broken_link_candidates.append({
                "href": href,
                "reason": reason,
                "text": text,
            })
        self._anchor = None
        self._anchor_text = []


def parse_html(html_text: str) -> PageFacts:
    """What the HTML of a page says: the title, the description, the numbers.

    A broken page does not raise: what was read is what is returned.
    """
    parser = _QaParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    facts = parser.facts
    facts.title = _clean("".join(parser.title_parts))
    return facts


def _decode(body: bytes, content_type: str) -> str:
    """The body of the page as text, with the encoding the site declares."""
    charset = ""
    for part in (content_type or "").split(";")[1:]:
        if "charset=" in part.lower():
            charset = part.split("=", 1)[1].strip().strip('"').lower()
    for encoding in (charset, "utf-8"):
        if not encoding:
            continue
        try:
            return body.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", "replace")


def _warnings(facts: PageFacts, status: int, latency_ms: int) -> list[dict]:
    """What is wrong with the page: the four things the QA of a page says."""
    out: list[dict] = []
    if not facts.title:
        out.append({"code": "missing_title", "message": "the page has no title"})
    if not facts.meta_description:
        out.append({"code": "missing_meta_description",
                    "message": "the page has no meta description"})
    if latency_ms > SLOW_MS:
        out.append({"code": "slow_response",
                    "message": f"the page took {latency_ms} ms"})
    if status >= 400:
        out.append({"code": "http_error",
                    "message": f"the site answered with HTTP {status}"})
    return out


def _network_error(exc: BaseException) -> str:
    """The reason of a failure of the network, in the words of the report."""
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(exc, ssl.SSLError):
        return "tls_error"
    if isinstance(exc, URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return "timeout"
        if isinstance(reason, ssl.SSLError):
            return "tls_error"
        return "network_error"
    if isinstance(exc, http.client.HTTPException):
        return "bad_response"
    return "network_error"


def _ms(started: float) -> int:
    """The milliseconds since the watch started."""
    return int(round((time.monotonic() - started) * 1000))


def _failure(url: str, code: str, message: str, latency_ms: int) -> dict:
    """The report of a check that did not finish: never an exception."""
    return {
        "ok": False,
        "url": url,
        "error": code,
        "message": message,
        "latency_ms": latency_ms,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def analyze(
    url: object,
    *,
    resolver: Resolver | None = None,
    opener: Opener | None = None,
) -> dict:
    """The QA report of a URL. It never raises: a failure is in the report.

    The report of a page that answered carries the status, the latency, the
    title, the description, the numbers of the page and the warnings. The
    report of a check that failed carries ``ok: false`` and the reason.
    """
    raw = url.strip() if isinstance(url, str) else ""
    started = time.monotonic()
    try:
        target = validate_url(raw, resolver=resolver)
    except UrlQaError as exc:
        return _failure(raw, exc.code, exc.message, _ms(started))

    try:
        fetched = (opener or _open)(target)
    except UrlQaError as exc:
        return _failure(target, exc.code, exc.message, _ms(started))
    except (OSError, http.client.HTTPException) as exc:
        return _failure(target, _network_error(exc), str(exc) or exc.__class__.__name__, _ms(started))
    except Exception as exc:  # a surprise is a report, not a crash
        return _failure(target, "fetch_failed", str(exc) or exc.__class__.__name__, _ms(started))

    latency_ms = _ms(started)
    final_url = fetched.final_url or target

    # Every hop of a redirect is judged before it is followed (see
    # _GuardedRedirects). The address the answer came from is judged here
    # too: a page that lands on the loopback is a page that points inside.
    if final_url and final_url != target:
        try:
            validate_url(final_url, resolver=resolver)
        except UrlQaError as exc:
            return _failure(target, "redirect_blocked", exc.message, latency_ms)

    facts = parse_html(_decode(fetched.body, fetched.content_type))
    report = {
        "ok": True,
        "url": target,
        "final_url": final_url,
        "status_code": fetched.status,
        "latency_ms": latency_ms,
        **facts.to_dict(),
        "warnings": _warnings(facts, fetched.status, latency_ms),
        "body_bytes": len(fetched.body),
        "truncated": fetched.truncated,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    return report
