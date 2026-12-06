"""The Website Health & QA checker (task #82): the guard and the report.

Four things are checked here, and none of them touches the network:

* the guard: a URL that points inside (the loopback, a private range, the
  metadata of the clouds) is refused, and so is a scheme that is not
  http(s);
* the page: the title, the description, the numbers and the links that go
  nowhere are read with the standard library of Python;
* the warnings: no title, no description, a slow page and an error page
  are said out loud;
* the API: 200 with the report, 400 for a URL that may not be looked at,
  and never a 500.

The site of the tests is a fake one: ``urllib`` is replaced and the name of
the host is resolved by hand, so nothing leaves the machine.

    pytest tests/test_url_qa.py -v
"""
from __future__ import annotations

import io
import json
import socket
import ssl
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from ops_dashboard import url_qa

# The page of the tests: a title, a description, two headings, an image
# without a text and three links that go nowhere.
PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Northwind — the catalog of the products</title>
  <meta name="description" content="The catalog of the products of Northwind.">
</head>
<body>
  <h1>The catalog</h1>
  <h1>The prices</h1>
  <img src="/logo.png" alt="Northwind">
  <img src="/team.png">
  <a href="/products">Products</a>
  <a href="/contact">Contact</a>
  <a href="#">Back to the top</a>
  <a>No address</a>
  <a href="javascript:void(0)">Nothing</a>
  <a href="mailto:hello@northwind.example">Write to us</a>
</body>
</html>
"""

# The site of the tests: a name that resolves to a public address.
PUBLIC_URL = "https://northwind.example/"
PUBLIC_IP = "93.184.216.34"


# ── the fake site ──────────────────────────────────────────────────────────

class _FakeResponse:
    """What the opener of ``urllib`` answers: a status, a body and a URL.

    It carries the three attributes the machinery of ``urllib`` reads of
    an answer (``code``, ``msg`` and ``info()``), so the fake goes through
    the same path as a real one.
    """

    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None,
                 url: str = PUBLIC_URL, reason: str = "OK") -> None:
        self._body = body
        self.status = status
        self.code = status
        self.reason = reason
        self.msg = reason
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}
        self.url = url

    def info(self) -> dict:
        return self.headers

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            data, self._body = self._body, b""
            return data
        data, self._body = self._body[:size], self._body[size:]
        return data

    def geturl(self) -> str:
        return self.url

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_a) -> bool:
        return False


@pytest.fixture
def fake_site(monkeypatch):
    """A site that answers without a network.

    The opener of ``urllib`` is replaced (only for the host of the tests:
    the calls of the test itself to the local server go through the real
    one) and the name of the host is resolved by hand.
    """
    site = {
        "status": 200,
        "body": PAGE_HTML.encode("utf-8"),
        "content_type": "text/html; charset=utf-8",
        "url": PUBLIC_URL,
        "error": None,
        "calls": [],
        "openers": [],
    }
    real_open = urllib.request.OpenerDirector.open
    real_build = urllib.request.build_opener

    def fake_build(*handlers):
        site["openers"].append(handlers)
        return real_build(*handlers)

    def fake_open(self, fullurl, data=None, timeout=None):
        url = getattr(fullurl, "full_url", "") or ""
        if "northwind.example" not in url:
            return real_open(self, fullurl, data=data, timeout=timeout)
        site["calls"].append({"url": url, "timeout": timeout})
        if site["error"] is not None:
            raise site["error"]
        return _FakeResponse(
            site["body"],
            status=site["status"],
            headers={"Content-Type": site["content_type"]},
            url=site["url"],
        )

    monkeypatch.setattr(urllib.request, "build_opener", fake_build)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
    monkeypatch.setattr(url_qa, "_resolve", lambda host: [PUBLIC_IP])
    return site


@pytest.fixture
def private_resolver(monkeypatch):
    """A name that resolves to the loopback: the answer of a hostile DNS."""
    monkeypatch.setattr(url_qa, "_resolve", lambda host: ["127.0.0.1"])
    return lambda host: ["127.0.0.1"]


# ── the guard: only a public URL is opened ─────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://localhost/",
    "http://localhost:7777/api/workflows",
    "http://127.0.0.1/",
    "http://127.0.0.1:8080/admin",
    "http://10.0.0.5/",
    "http://172.16.4.4/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]/",
    "http://printer.local/",
    "http://db.internal/",
])
def test_a_url_that_points_inside_is_refused(url):
    """The loopback, the private ranges and the link-local never answer."""
    with pytest.raises(url_qa.UrlQaError) as excinfo:
        url_qa.validate_url(url)
    assert excinfo.value.code == "host_not_public"


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "ftp://northwind.example/",
    "gopher://northwind.example/",
    "data:text/html,<h1>hi</h1>",
    "northwind.example",
])
def test_a_url_that_is_not_http_is_refused(url):
    """Only http and https are pages of the web."""
    with pytest.raises(url_qa.UrlQaError) as excinfo:
        url_qa.validate_url(url)
    assert excinfo.value.code == "bad_scheme"


@pytest.mark.parametrize("url", [
    "",
    "   ",
    "https://",
    "https://northwind.example:not-a-port/",
    "https://user:secret@northwind.example/",
])
def test_a_url_that_is_malformed_is_refused(url):
    with pytest.raises(url_qa.UrlQaError) as excinfo:
        url_qa.validate_url(url)
    assert excinfo.value.code in ("bad_url", "credentials_refused")


def test_a_url_that_is_too_long_is_refused():
    with pytest.raises(url_qa.UrlQaError) as excinfo:
        url_qa.validate_url("https://northwind.example/" + "a" * url_qa.MAX_URL_LEN)
    assert excinfo.value.code == "url_too_long"


def test_a_name_that_points_inside_is_refused(private_resolver):
    """The name sounds public and resolves to the loopback: it is refused."""
    with pytest.raises(url_qa.UrlQaError) as excinfo:
        url_qa.validate_url(PUBLIC_URL)
    assert excinfo.value.code == "host_not_public"


def test_a_name_that_does_not_resolve_is_refused(monkeypatch):
    """There is no page there: the URL cannot be checked."""
    def no_dns(host):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(url_qa, "_resolve", no_dns)
    with pytest.raises(url_qa.UrlQaError) as excinfo:
        url_qa.validate_url(PUBLIC_URL)
    assert excinfo.value.code == "dns_failed"


def test_a_public_url_is_accepted(fake_site):
    assert url_qa.validate_url(PUBLIC_URL) == PUBLIC_URL


# ── the page: what the HTML says ──────────────────────────────────────────

def test_the_page_is_read_with_the_standard_library():
    facts = url_qa.parse_html(PAGE_HTML)
    assert facts.title == "Northwind — the catalog of the products"
    assert facts.meta_description == "The catalog of the products of Northwind."
    assert facts.h1_count == 2
    assert facts.img_missing_alt_count == 1
    assert facts.link_count == 6


def test_the_links_that_go_nowhere_are_listed():
    facts = url_qa.parse_html(PAGE_HTML)
    reasons = [c["reason"] for c in facts.broken_link_candidates]
    assert reasons == ["placeholder_anchor", "missing_href", "javascript_link"]
    assert facts.broken_link_candidates[0]["href"] == "#"
    # A real link is not a broken one.
    assert all(c["href"] not in ("/products", "/contact") for c in facts.broken_link_candidates)


def test_a_page_without_a_title_is_read_without_raising():
    facts = url_qa.parse_html("<html><body><h1>Nothing</h1></body></html>")
    assert facts.title == ""
    assert facts.h1_count == 1
    assert facts.meta_description == ""


def test_a_broken_page_is_read_without_raising():
    """A page that is not HTML at all is still a page."""
    facts = url_qa.parse_html("<html><title>Half a doc")
    assert facts.title == "Half a doc"


# ── the report ─────────────────────────────────────────────────────────────

def test_the_report_of_a_page_that_answered(fake_site):
    report = url_qa.analyze(PUBLIC_URL)
    assert report["ok"] is True
    assert report["url"] == PUBLIC_URL
    assert report["status_code"] == 200
    assert report["title"] == "Northwind — the catalog of the products"
    assert report["meta_description"] == "The catalog of the products of Northwind."
    assert report["h1_count"] == 2
    assert report["img_missing_alt_count"] == 1
    assert report["link_count"] == 6
    assert report["latency_ms"] >= 0
    assert report["warnings"] == []
    assert len(report["broken_link_candidates"]) == 3


def test_the_report_says_what_is_wrong_with_the_page(fake_site, monkeypatch):
    """No title, no description, a slow page and an error: all of them are said."""
    monkeypatch.setattr(url_qa, "SLOW_MS", -1)  # the threshold is lowered: no waiting
    fake_site["status"] = 500
    fake_site["body"] = b"<html><body><h1>The page is broken</h1></body></html>"
    report = url_qa.analyze(PUBLIC_URL)
    codes = [w["code"] for w in report["warnings"]]
    assert "missing_title" in codes
    assert "missing_meta_description" in codes
    assert "slow_response" in codes
    assert "http_error" in codes


def test_an_error_page_is_a_page_too(fake_site):
    """A 404 answers with a body, and the body is read as well."""
    fake_site["status"] = 404
    report = url_qa.analyze(PUBLIC_URL)
    assert report["ok"] is True
    assert report["status_code"] == 404
    assert report["title"] == "Northwind — the catalog of the products"
    assert [w["code"] for w in report["warnings"]] == ["http_error"]


def test_the_body_of_the_page_is_capped(fake_site):
    """A page that is too big is cut: the app does not download a site."""
    fake_site["body"] = b"<html>" + (b"x" * (url_qa.MAX_BODY_BYTES * 2)) + b"</html>"
    report = url_qa.analyze(PUBLIC_URL)
    assert report["truncated"] is True
    assert report["body_bytes"] == url_qa.MAX_BODY_BYTES


def test_a_redirect_that_lands_inside_is_refused(fake_site):
    """The library follows the redirect: the address it lands on is checked too."""
    fake_site["url"] = "http://127.0.0.1/"
    report = url_qa.analyze(PUBLIC_URL)
    assert report["ok"] is False
    assert report["error"] == "redirect_blocked"


def test_the_fetch_uses_an_opener_that_guards_the_redirects(fake_site):
    """The redirect is judged before it is followed, not after."""
    url_qa.analyze(PUBLIC_URL)
    assert fake_site["openers"]
    assert url_qa._GuardedRedirects in fake_site["openers"][0]


@pytest.mark.parametrize("target", [
    "http://127.0.0.1/",
    "http://169.254.169.254/latest/meta-data/",
    "file:///etc/passwd",
])
def test_a_redirect_to_an_address_that_cannot_be_checked_is_refused(target):
    """The hop of the redirect is checked like the first URL."""
    handler = url_qa._GuardedRedirects()
    with pytest.raises(url_qa.UrlQaError) as excinfo:
        handler.redirect_request(None, None, 302, "Found", {}, target)
    assert excinfo.value.code == "redirect_blocked"


def test_a_redirect_to_a_public_address_is_followed(fake_site):
    """A redirect to a public page is a normal thing: it is followed."""
    handler = url_qa._GuardedRedirects()
    request = urllib.request.Request(PUBLIC_URL)
    followed = handler.redirect_request(request, None, 302, "Found", {}, PUBLIC_URL)
    assert followed is not None
    assert followed.full_url == PUBLIC_URL


def test_the_report_of_a_url_that_points_inside_is_a_refusal():
    """Nothing is opened: the report says why."""
    report = url_qa.analyze("http://169.254.169.254/latest/meta-data/")
    assert report["ok"] is False
    assert report["error"] == "host_not_public"
    assert report["url"] == "http://169.254.169.254/latest/meta-data/"
    assert report["latency_ms"] >= 0


@pytest.mark.parametrize("error,expected", [
    (urllib.error.URLError("connection refused"), "network_error"),
    (TimeoutError("timed out"), "timeout"),
    (TimeoutError("timed out"), "timeout"),
    (ssl.SSLError("wrong certificate"), "tls_error"),
])
def test_a_site_that_does_not_answer_is_a_report_and_not_a_crash(fake_site, error, expected):
    """A site that is down is an answer, never an exception."""
    fake_site["error"] = error
    report = url_qa.analyze(PUBLIC_URL)
    assert report["ok"] is False
    assert report["error"] == expected
    assert report["url"] == PUBLIC_URL
    assert report["latency_ms"] >= 0


def test_an_http_error_is_read_as_a_page(fake_site):
    """``urlopen`` raises on an error: the status is still the answer."""
    fake_site["error"] = urllib.error.HTTPError(
        PUBLIC_URL, 503, "Service Unavailable", {}, io.BytesIO(b"<html><title>Down</title></html>"),
    )
    report = url_qa.analyze(PUBLIC_URL)
    assert report["ok"] is True
    assert report["status_code"] == 503
    assert report["title"] == "Down"
    assert "http_error" in [w["code"] for w in report["warnings"]]


def test_the_wait_of_the_app_is_short(fake_site):
    """The page is not waited for long: the person is waiting."""
    url_qa.analyze(PUBLIC_URL)
    assert fake_site["calls"][0]["timeout"] == url_qa.TIMEOUT
    assert url_qa.TIMEOUT <= 8


# ── the server of the tests ───────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database."""
    data_dir = tmp_path_factory.mktemp("url-qa")
    db_path = data_dir / "url-qa.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


def _post(base: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        base + path, data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_raw(base: str, path: str, raw: bytes) -> tuple[int, dict]:
    request = urllib.request.Request(
        base + path, data=raw, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# ── the API ────────────────────────────────────────────────────────────────

def test_the_api_checks_a_public_url(server, fake_site):
    status, body = _post(server, "/api/workflows/check-url", {"url": PUBLIC_URL})
    assert status == 200
    assert body["ok"] is True
    assert body["status_code"] == 200
    assert body["title"] == "Northwind — the catalog of the products"
    assert body["meta_description"] == "The catalog of the products of Northwind."
    assert body["h1_count"] == 2
    assert body["img_missing_alt_count"] == 1
    assert body["link_count"] == 6
    assert body["latency_ms"] >= 0
    assert body["warnings"] == []


@pytest.mark.parametrize("url", [
    "http://localhost/",
    "http://127.0.0.1/",
    "http://169.254.169.254/latest/meta-data/",
    "file:///etc/passwd",
    "ftp://northwind.example/",
])
def test_the_api_refuses_the_urls_that_point_inside(server, url):
    status, body = _post(server, "/api/workflows/check-url", {"url": url})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] in ("host_not_public", "bad_scheme")
    assert body["message"]


def test_the_api_does_not_open_a_url_that_points_inside(server, fake_site):
    """The refusal happens before the fetch: nothing is opened."""
    status, body = _post(server, "/api/workflows/check-url", {"url": "http://127.0.0.1/"})
    assert status == 400
    assert body["ok"] is False
    assert fake_site["calls"] == []


def test_the_api_refuses_a_url_that_is_missing(server):
    status, body = _post(server, "/api/workflows/check-url", {})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "missing_url"


def test_the_api_refuses_a_url_that_is_not_a_string(server):
    status, body = _post(server, "/api/workflows/check-url", {"url": 42})
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "missing_url"


def test_the_api_refuses_a_body_that_is_not_json(server):
    status, body = _post_raw(server, "/api/workflows/check-url", b"{not json")
    assert status == 400
    assert body["ok"] is False
    assert body["error"] == "bad_json"


def test_the_api_answers_when_the_site_is_down(server, fake_site):
    """A site that is down is an answer, not a broken endpoint."""
    fake_site["error"] = urllib.error.URLError("connection refused")
    status, body = _post(server, "/api/workflows/check-url", {"url": PUBLIC_URL})
    assert status == 200
    assert body["ok"] is False
    assert body["error"] == "network_error"
    assert body["url"] == PUBLIC_URL
    assert body["latency_ms"] >= 0


def test_the_api_reports_an_error_page(server, fake_site):
    fake_site["status"] = 500
    status, body = _post(server, "/api/workflows/check-url", {"url": PUBLIC_URL})
    assert status == 200
    assert body["status_code"] == 500
    assert any(w["code"] == "http_error" for w in body["warnings"])


def test_the_api_never_answers_a_500(server, fake_site):
    """Every way of asking wrong is a 4xx, never a 500 of the server."""
    for payload in (
        {},
        {"url": ""},
        {"url": 42},
        {"url": None},
        {"url": "not a url"},
        {"url": "http://127.0.0.1/"},
        {"url": "file:///etc/passwd"},
        {"url": "ftp://northwind.example/"},
    ):
        status, body = _post(server, "/api/workflows/check-url", payload)
        assert status < 500, payload
        assert body["ok"] is False, payload
