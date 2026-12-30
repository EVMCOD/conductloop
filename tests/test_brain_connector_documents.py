"""The explorer of the documents (task #289): the vault and the connectors.

Everything the app has indexed lives in one table (``documents``): a note of
the vault, a page of a connector, a clip of the web. Until now the only door
to it was the search over the notes; task #289 opens it for the person:

* **the API** — ``GET /api/brain/documents?q=…&source=…&limit=…``
  (``ops_dashboard/brain_documents.py`` and
  ``ops_dashboard/routes_brain.py``): the documents that match, the sources
  they come from and how many there are;
* **the ⌘K palette** — ``GET /api/search`` answers a fifth group,
  ``documents``, and the palette draws it;
* **the page of ``/brain``** — the card of the *Synced Knowledge & Connector
  Documents*: a search box, the pills of the sources and the list of the
  documents.

What is checked here:

* **the shape of the answer**: the six things of a document, the counts of
  the sources, the total, and the filters (``q``, ``source``, ``limit``);
* **the safety of the query**: the word of the person is a value and never
  a piece of SQL, the wildcards of ``LIKE`` are escaped, and no credential
  of a connector is ever in the answer;
* **the Zero-500**: a limit that is not a number, a word that is a quote, a
  source that does not exist — none of them is a 500 of the server;
* **the route over the wire**: the same, on a real server, and the 403 of
  the request that comes from another machine;
* **the page**: the card is there, the strict policy is respected (no
  inline script, no inline style, no inline handler) and the words of the
  card are written in the two languages.

    pytest tests/test_brain_connector_documents.py -q
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import pytest

from ops_dashboard import brain_documents, db, routes_brain, routes_search

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

BRAIN_HTML = (WEB / "brain.html").read_text(encoding="utf-8")
BRAIN_JS = (WEB / "brain.js").read_text(encoding="utf-8")
BRAIN_CSS = (WEB / "brain.css").read_text(encoding="utf-8")
NAV_JS = (WEB / "app-nav.js").read_text(encoding="utf-8")

# The six things every document of the answer carries.
DOCUMENT_KEYS = ("id", "title", "source", "url", "snippet", "updated_at")

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")


# ── the machine of the tests ────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A throwaway machine: its own database, with a few documents in it."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "documents.db")
    db.init_db()
    return tmp_path


@pytest.fixture()
def seeded(env):
    """The documents of a person: a note of the vault and three connectors."""
    db.upsert_document(
        source="obsidian", path="/vault/Deploy.md", title="How we deploy",
        content="the deploy of the app happens on friday, with the checklist",
        metadata={"tags": ["ops"]}, mtime=1_700_000_000, size=10)
    db.upsert_document(
        source="notion", path="notion/page/42", title="Deploy runbook",
        content="the runbook of the deploy, step by step",
        metadata={"connector": "notion", "kind": "page",
                  "url": "https://notion.so/runbook", "untrusted": True},
        mtime=1_700_000_100, size=10)
    db.upsert_document(
        source="github", path="github/issue/7", title="Bug: the deploy fails",
        content="the deploy fails when the vault is empty",
        metadata={"connector": "github", "kind": "issue",
                  "url": "https://github.com/acme/app/issues/7"},
        mtime=1_700_000_200, size=10)
    db.upsert_document(
        source="slack", path="slack/message/3", title="Deploy done",
        content="the deploy of the api is done",
        metadata={"connector": "slack", "kind": "message"},
        mtime=1_700_000_300, size=10)
    return env


@pytest.fixture()
def server(env):
    """The real handler on an ephemeral port."""
    from ops_dashboard.server import DashboardHandler

    class Handler(DashboardHandler):
        def log_message(self, *args):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever,
                     kwargs=dict(poll_interval=0.02), daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()


class FakeHandler:
    """The handler of the route, without a server behind it."""

    def __init__(self, path: str, *, local: bool = True) -> None:
        self.path = path
        self.local = local
        self.status = None
        self.body = None

    def _is_local(self) -> bool:
        return self.local

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.status = status
        try:
            self.body = json.loads(body.decode("utf-8"))
        except ValueError:
            self.body = {"raw": body.decode("utf-8", "replace")}


def _documents(path: str, *, local: bool = True) -> tuple[int, dict]:
    """The answer of the route of the explorer, as (status, body)."""
    handler = FakeHandler(path, local=local)
    routes_brain.brain_documents_route(handler)
    return handler.status, handler.body


def _search(path: str, *, local: bool = True) -> tuple[int, dict]:
    """The answer of the search of the app, as (status, body)."""
    handler = FakeHandler(path, local=local)
    routes_search.global_search(handler)
    return handler.status, handler.body


def _get(base: str, path: str):
    """(status, the body of the answer) of a GET over the wire."""
    request = urllib.request.Request(base + path)
    request.add_header("Accept-Language", "en")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


# ── 1. the answer of the explorer ──────────────────────────────────────────

def test_the_answer_carries_the_query_the_source_the_total_and_the_lists(seeded):
    answer = brain_documents.search(query="deploy")
    assert answer["query"] == "deploy"
    assert answer["source"] == ""
    assert answer["total"] == 4
    assert isinstance(answer["sources"], list)
    assert isinstance(answer["documents"], list)


def test_every_document_carries_the_same_six_things(seeded):
    answer = brain_documents.search(query="deploy")
    assert answer["documents"]
    for document in answer["documents"]:
        for key in DOCUMENT_KEYS:
            assert key in document, (key, document)
        assert isinstance(document["id"], int)
        assert str(document["title"]).strip(), document
        assert str(document["source"]).strip(), document
        assert isinstance(document["snippet"], str)
        assert isinstance(document["updated_at"], int)


def test_the_sources_are_counted_and_the_biggest_comes_first(seeded):
    answer = brain_documents.search()
    counts = {row["source"]: row["count"] for row in answer["sources"]}
    assert counts == {"obsidian": 1, "notion": 1, "github": 1, "slack": 1}
    assert [row["source"] for row in answer["sources"]] == sorted(
        counts, key=lambda name: (-counts[name], name))


def test_the_word_finds_the_documents_that_say_it(seeded):
    answer = brain_documents.search(query="runbook")
    titles = [document["title"] for document in answer["documents"]]
    assert "Deploy runbook" in titles
    assert "How we deploy" not in titles


def test_the_source_narrows_the_answer_to_one_source(seeded):
    answer = brain_documents.search(source="github")
    assert answer["source"] == "github"
    assert answer["total"] == 1
    assert answer["documents"][0]["source"] == "github"


def test_the_sources_of_the_answer_are_the_facets_of_the_word(seeded):
    """The pills of the page keep the whole picture when one is chosen."""
    answer = brain_documents.search(query="deploy", source="github")
    assert answer["total"] == 1
    assert {row["source"] for row in answer["sources"]} == {
        "obsidian", "notion", "github", "slack"}


def test_the_limit_cuts_the_list_and_the_total_does_not(seeded):
    answer = brain_documents.search(limit=2)
    assert len(answer["documents"]) == 2
    assert answer["total"] == 4


def test_a_limit_that_is_not_a_number_is_the_default(seeded):
    answer = brain_documents.search(limit="many")
    assert len(answer["documents"]) == min(4, brain_documents.DEFAULT_LIMIT)


def test_the_newest_document_comes_first(seeded):
    answer = brain_documents.search()
    assert answer["documents"][0]["source"] == "slack"
    assert answer["documents"][0]["updated_at"] == 1_700_000_300


def test_a_document_without_a_title_is_named_after_its_path(seeded):
    db.upsert_document(source="notion", path="notion/page/99", title=None,
                        content="a page without a name", metadata={},
                        mtime=1_700_000_400, size=1)
    answer = brain_documents.search(query="without a name")
    assert answer["documents"]
    assert answer["documents"][0]["title"] == "99"


def test_the_url_of_a_document_is_the_one_of_its_source(seeded):
    answer = brain_documents.search(query="runbook")
    assert answer["documents"][0]["url"] == "https://notion.so/runbook"


def test_a_vault_note_has_no_url(seeded):
    answer = brain_documents.search(source="obsidian")
    assert answer["documents"][0]["url"] == ""


# ── 2. the safety of the query ─────────────────────────────────────────────

def test_the_wildcards_of_the_query_are_escaped():
    """A search for "50%" is a search for "50%", not for everything."""
    assert brain_documents.escape_like("50%") == "50\\%"
    assert brain_documents.escape_like("a_b") == "a\\_b"
    assert brain_documents.escape_like("c:\\path") == "c:\\\\path"


def test_a_word_with_a_wildcard_does_not_match_everything(seeded):
    answer = brain_documents.search(query="%")
    assert answer["total"] == 0
    answer = brain_documents.search(query="deploy_")
    assert answer["total"] == 0


def test_the_word_of_the_person_is_never_a_piece_of_sql(seeded):
    """The dangerous words are words, not commands."""
    for word in ["'; DROP TABLE documents; --", "1 OR 1=1", "%' OR '1'='1"]:
        answer = brain_documents.search(query=word)
        assert answer["total"] == 0, word
    # The table is still there.
    assert brain_documents.search()["total"] == 4


def test_no_credential_of_a_connector_is_ever_in_the_answer(seeded):
    """The metadata of a document never travels.

    The connector knows things about the item it synced (its token, its
    headers, its ids). The answer carries the document, not its metadata.
    """
    db.upsert_document(
        source="notion", path="notion/page/secret", title="Token of the API",
        content="a page about the token of the api",
        metadata={"connector": "notion", "url": "https://notion.so/x",
                  "token": "sk-notarealtoken",
                  "authorization": "Bearer sk-notarealtoken"},
        mtime=1_700_000_500, size=1)
    answer = brain_documents.search(query="token")
    raw = json.dumps(answer)
    assert "sk-notarealtoken" not in raw
    assert "authorization" not in raw
    for document in answer["documents"]:
        assert set(document) == set(DOCUMENT_KEYS)


def test_a_url_that_is_not_the_web_is_not_a_url(seeded):
    db.upsert_document(source="notion", path="notion/page/9", title="Odd",
                        content="a page with an odd url",
                        metadata={"url": "javascript:alert(1)"},
                        mtime=1_700_000_600, size=1)
    answer = brain_documents.search(query="odd")
    assert answer["documents"][0]["url"] == ""


# ── 3. the route ───────────────────────────────────────────────────────────

def test_the_route_answers_200_with_the_shape(seeded):
    status, body = _documents("/api/brain/documents?q=deploy")
    assert status == 200
    assert body["ok"] is True
    assert body["query"] == "deploy"
    assert body["source"] == ""
    assert body["total"] == 4
    assert isinstance(body["sources"], list)
    assert isinstance(body["documents"], list)


def test_a_limit_that_is_not_a_number_is_a_clean_400(seeded):
    status, body = _documents("/api/brain/documents?q=deploy&limit=many")
    assert status == 400
    assert body["ok"] is False
    assert body["error"]


def test_a_limit_of_zero_or_less_is_a_clean_400(seeded):
    for limit in ("0", "-1", "-100"):
        status, body = _documents("/api/brain/documents?limit=" + limit)
        assert status == 400, limit
        assert body["ok"] is False
        assert body["error"]


def test_a_limit_that_is_huge_is_a_limit_and_not_an_error(seeded):
    status, body = _documents("/api/brain/documents?limit=100000")
    assert status == 200
    assert body["ok"] is True


def test_the_route_is_local_only():
    """The documents of the owner do not travel to another machine."""
    status, body = _documents("/api/brain/documents?q=deploy", local=False)
    assert status == 403
    assert body["ok"] is False
    assert body["error"] == "local_only"


def test_a_word_that_is_empty_answers_with_everything(seeded):
    status, body = _documents("/api/brain/documents")
    assert status == 200
    assert body["query"] == ""
    assert body["total"] == 4


def test_a_source_that_does_not_exist_answers_with_nothing(seeded):
    status, body = _documents("/api/brain/documents?source=nothing")
    assert status == 200
    assert body["total"] == 0
    assert body["documents"] == []


# ── 4. the Zero-500 ────────────────────────────────────────────────────────

def test_the_route_never_answers_with_a_server_error(seeded):
    """The sweep: no word, no source and no limit crashes the route."""
    words = ["", " ", "deploy", "%", "'", '"', "<script>", "a" * 500, "ñandú",
             "🙂", "a+b", "a%20b", "100%", "'; DROP TABLE documents; --"]
    sources = ["", "obsidian", "notion", "nope", "' OR 1=1 --", "%"]
    limits = ["", "1", "20", "50", "999", "0", "-1", "abc", "1.5", "1e3"]
    for word in words:
        for source in sources:
            for limit in limits:
                path = ("/api/brain/documents?q=" + quote(word)
                        + "&source=" + quote(source) + "&limit=" + limit)
                status, body = _documents(path)
                assert status in (200, 400, 403), (word, source, limit, status)
                assert body.get("ok") in (True, False), (word, source, limit, body)
                raw = json.dumps(body)
                for marker in _ERROR_MARKERS:
                    assert marker not in raw, (word, source, limit, marker)


def test_a_store_that_cannot_be_read_is_a_clean_503(seeded, monkeypatch):
    """A database that is not there is a 503, never a 500."""
    def broken(*_args, **_kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(db, "db", broken)
    status, body = _documents("/api/brain/documents?q=deploy")
    assert status == 503
    assert body["error"] == "unavailable"


def test_the_search_of_the_app_degrades_to_an_empty_list(seeded, monkeypatch):
    """A store that breaks empties its group and leaves the others alone."""
    def broken(*_args, **_kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(brain_documents, "search", broken)
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    assert body["groups"]["documents"] == []
    assert isinstance(body["groups"]["chats"], list)


# ── 5. the API over the wire ───────────────────────────────────────────────

def test_the_api_answers_200_with_the_shape(server):
    status, body = _get(server, "/api/brain/documents?q=deploy")
    assert status == 200
    assert body["ok"] is True
    assert body["query"] == "deploy"
    assert isinstance(body["total"], int)
    assert isinstance(body["sources"], list)
    assert isinstance(body["documents"], list)


def test_the_api_refuses_a_limit_that_cannot_be_used(server):
    for limit in ("many", "0", "-1"):
        status, body = _get(server, "/api/brain/documents?limit=" + limit)
        assert status == 400, limit
        assert body["ok"] is False
        assert body["error"]


def test_the_api_never_answers_with_a_server_error(server):
    """The sweep, over the wire."""
    words = ["", " ", "deploy", "%", "'", '"', "<script>", "a" * 500, "ñandú", "🙂"]
    limits = ["", "1", "20", "50", "999", "0", "-1", "abc", "1.5", "1e3"]
    for word in words:
        for limit in limits:
            status, body = _get(server, "/api/brain/documents?q=" + quote(word)
                                + "&limit=" + limit)
            assert status in (200, 400), (word, limit, status)
            assert body.get("ok") in (True, False), (word, limit, body)
            raw = json.dumps(body)
            for marker in _ERROR_MARKERS:
                assert marker not in raw, (word, limit, marker)


def test_the_page_of_the_brain_is_served_with_its_card(server):
    request = urllib.request.Request(server + "/brain")
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200
        page = response.read().decode("utf-8")
    assert "brain.documents_title" in page
    assert 'id="doc-list"' in page
    assert 'id="doc-pills"' in page


# ── 6. the search of the app and the ⌘K palette ───────────────────────────

def test_the_search_of_the_app_answers_a_fifth_group(seeded):
    status, body = _search("/api/search?q=deploy")
    assert status == 200
    assert "documents" in body["groups"]
    assert body["groups"]["documents"]
    for item in body["groups"]["documents"]:
        for key in ("id", "title", "subtitle", "url", "kind"):
            assert key in item, (key, item)
        assert item["kind"] == "document"
        assert item["url"].startswith("/note/")


def test_the_search_of_the_app_finds_a_document_by_its_word(seeded):
    status, body = _search("/api/search?q=runbook")
    assert status == 200
    titles = [item["title"] for item in body["groups"]["documents"]]
    assert "Deploy runbook" in titles


def test_the_palette_draws_the_group_of_the_documents():
    assert "{ key: 'documents', icon: 'book' }" in NAV_JS
    assert "command_palette.documents" in NAV_JS


def test_the_palette_writes_no_inline_code():
    """The strict policy of the server allows no inline code at all."""
    stripped = re.sub(r"^[ \t]*//.*$", "", NAV_JS, flags=re.M)
    assert not re.search(r"\son[a-z]{3,}\s*=\s*[\"']", stripped, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", stripped)
    assert "<script" not in NAV_JS


# ── 7. the card of the page ────────────────────────────────────────────────

def test_the_card_of_the_documents_is_in_the_page():
    assert 'id="doc-q"' in BRAIN_HTML
    assert 'id="doc-search"' in BRAIN_HTML
    assert 'id="doc-pills"' in BRAIN_HTML
    assert 'id="doc-list"' in BRAIN_HTML
    assert "brain.documents_title" in BRAIN_HTML


def test_the_page_writes_no_inline_code():
    """No inline <script>, no inline style, no inline handler."""
    assert "<script>" not in BRAIN_HTML
    assert "<style" not in BRAIN_HTML
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", BRAIN_HTML, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", BRAIN_HTML, re.I)
    stripped = re.sub(r"^[ \t]*//.*$", "", BRAIN_JS, flags=re.M)
    assert not re.search(r"\son[a-z]{3,}\s*=\s*[\"']", stripped, re.I)
    assert not re.search(r"\sstyle\s*=\s*[\"']", stripped)


def test_the_card_asks_the_explorer_of_the_api():
    assert "/api/brain/documents" in BRAIN_JS
    assert "data-doc-source" in BRAIN_JS
    assert "loadDocuments" in BRAIN_JS


def test_the_styles_of_the_card_are_in_the_file_of_their_own():
    assert ".pill" in BRAIN_CSS
    assert ".doc-snippet" in BRAIN_CSS
    assert "<style" not in BRAIN_HTML


# ── 8. the words of the card ───────────────────────────────────────────────

BRAIN_WORDS = (
    "documents_title",
    "documents_search_ph",
    "documents_search_button",
    "documents_all",
    "documents_empty",
    "documents_failed",
    "documents_open",
    "documents_note",
)


def _words(locale: str, page: str = "brain") -> dict:
    return json.loads((I18N / (page + "." + locale + ".json")).read_text(encoding="utf-8"))


def test_the_words_of_the_card_are_in_both_languages():
    en = _words("en")["brain"]
    es = _words("es")["brain"]
    for key in BRAIN_WORDS:
        assert key in en, "there is no " + key + " in English"
        assert key in es, "there is no " + key + " in Spanish"
        assert en[key].strip(), key
        assert es[key].strip(), key


def test_the_two_languages_define_the_same_words_of_the_card():
    en = set(_words("en")["brain"])
    es = set(_words("es")["brain"])
    assert en == es, (sorted(en - es), sorted(es - en))


def test_the_palette_has_a_word_for_the_documents_in_both_languages():
    en = json.loads((I18N / "en.json").read_text(encoding="utf-8"))["command_palette"]
    es = json.loads((I18N / "es.json").read_text(encoding="utf-8"))["command_palette"]
    assert en["documents"].strip()
    assert es["documents"].strip()
    assert set(en) == set(es)


def test_every_word_the_page_asks_for_is_written_in_the_dictionary():
    """A word that is not in the dictionary is shown as the key itself."""
    for locale in ("en", "es"):
        words = _words(locale)["brain"]
        for key in re.findall(r"t\('brain\.([a-z_]+)'\)", BRAIN_JS):
            assert key in words, (locale, key)
        for key in re.findall(r"data-i18n(?:-ph)?=\"(brain\.[a-z_]+)\"", BRAIN_HTML):
            assert key.split(".", 1)[1] in words, (locale, key)
