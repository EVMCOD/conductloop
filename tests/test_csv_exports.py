"""The CSV exports of the leads and of the invoices (task #83).

Two exports, one guard between them:

* the guard — a cell that starts with ``=``, ``+``, ``-``, ``@``, a tab or a
  carriage return is written with a quote in front, so a spreadsheet shows
  it instead of running it;
* the files — ``GET /api/leads/export.csv`` (the pipeline of the CRM, with
  the filter and the search of the page) and ``POST
  /api/workflows/invoices-csv`` (the rows of the invoices of accounting).

The exports are the one place where the words of a stranger end up in a
file the owner opens with a double click: a lead called ``=CMD`` or a
vendor called ``@SUM`` would run in the spreadsheet of the accountant. So
the guard is checked here, cell by cell, and the endpoints are checked end
to end against the real handler.

The page is checked too: the button of the export lives in ``/leads``, and
that page is served with the strict policy of the server (no inline
script, no inline style, no event handler) — a button that breaks the
policy of its page is a button nobody can press.

No network, no provider, no keys: the server only reads the throwaway
database of the fixture.

    pytest tests/test_csv_exports.py -v
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import csv_export

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
LEADS_HTML = (WEB / "leads.html").read_text(encoding="utf-8")
LEADS_JS = (WEB / "leads.js").read_text(encoding="utf-8")

# The formulas a spreadsheet would run instead of showing. The names are the
# examples of the house: a prospect of Northwind, not a person.
FORMULAS = ("=CMD", "+1+1", "-2", "@SUM", "\t=CMD", "\r=CMD")

# The rows of the invoices of the tests: what the workflow of accounting
# gives back.
INVOICES = [
    {"date": "2026-02-01", "vendor": "Northwind", "invoice_no": "NW-001",
     "net": "1200.00", "vat": "240.00", "total": "1440.00", "currency": "EUR",
     "notes": "the first invoice of the year"},
    {"date": "2026-02-14", "vendor": "=CMD", "invoice_no": "NW-002",
     "net": "-120.00", "vat": "-24.00", "total": "-144.00", "currency": "EUR",
     "notes": "@SUM(1+1)"},
]


# ── the guard: a formula is written as text ───────────────────────────────

@pytest.mark.parametrize("formula", FORMULAS)
def test_a_formula_is_written_as_text(formula):
    """The cell keeps its words and loses its power."""
    assert csv_export.sanitize_csv_cell(formula) == "'" + formula


@pytest.mark.parametrize("formula", FORMULAS)
def test_a_formula_of_a_cell_of_a_file_is_written_as_text(formula):
    """The guard is not only for the helper: the file goes through it too."""
    body = csv_export.leads_to_csv([{"id": 1, "name": formula}]).decode("utf-8-sig")
    assert "'" + formula in body
    assert "\n=CMD" not in body  # a formula never starts a line of its own


def test_a_value_that_is_not_a_formula_is_left_alone():
    """Only the dangerous beginnings are touched."""
    assert csv_export.sanitize_csv_cell("Northwind") == "Northwind"
    assert csv_export.sanitize_csv_cell("alex@northwind.example") == "alex@northwind.example"
    assert csv_export.sanitize_csv_cell("a=b") == "a=b"
    assert csv_export.sanitize_csv_cell("") == ""
    assert csv_export.sanitize_csv_cell(None) == ""
    assert csv_export.sanitize_csv_cell(42) == "42"
    assert csv_export.sanitize_csv_cell(1200.5) == "1200.5"


def test_a_missing_value_is_an_empty_cell():
    """An invoice without a field is an empty cell, never an error."""
    body = csv_export.invoices_to_csv([{"vendor": "Northwind"}]).decode("utf-8-sig")
    lines = body.splitlines()
    assert lines[0] == "date,vendor,invoice_no,net,vat,total,currency,notes"
    assert lines[1] == ",Northwind,,,,,,"


# ── the files ─────────────────────────────────────────────────────────────

def test_the_file_of_the_leads_has_the_header_and_the_bom():
    """UTF-8 with a BOM: Excel opens it with the accents right."""
    body = csv_export.leads_to_csv([{"id": 1, "name": "Alex Turner", "company": "Northwind"}])
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    assert text.splitlines()[0] == "id,name,company,email,website,status,icp_fit,source,created_at"
    assert "Alex Turner" in text
    assert "Northwind" in text


def test_the_file_of_the_invoices_has_the_header_and_the_bom():
    """Same for the rows of accounting."""
    body = csv_export.invoices_to_csv(INVOICES)
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    assert text.splitlines()[0] == "date,vendor,invoice_no,net,vat,total,currency,notes"
    assert "2026-02-01,Northwind,NW-001" in text
    # The vendor that is a formula is written as the text it is.
    assert "'=CMD" in text
    assert "'@SUM(1+1)" in text


def test_the_rows_of_the_file_keep_the_commas_and_the_quotes():
    """The CSV writer does its own work: a cell with a comma is quoted."""
    body = csv_export.leads_to_csv([
        {"id": 1, "name": "Northwind, Inc.", "company": 'The "Big" Co'},
    ]).decode("utf-8-sig")
    assert '"Northwind, Inc."' in body
    assert '"The ""Big"" Co"' in body


def test_an_empty_list_is_a_file_with_only_the_header():
    """No leads, no invoices: the file is still a file."""
    for body in (csv_export.leads_to_csv([]), csv_export.invoices_to_csv([])):
        assert body.startswith(b"\xef\xbb\xbf")
        assert len(body.decode("utf-8-sig").splitlines()) == 1


# ── the server ────────────────────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database.

    The pipeline of the CRM is filled with three leads: one of them has a
    name that is a formula, so the file can be checked for the guard.
    """
    data_dir = tmp_path_factory.mktemp("csv-exports")
    db_path = data_dir / "csv-exports.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db, db_leads
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    db_leads.create_lead("Alex Turner", company="Northwind", email="alex@northwind.example",
                         website="https://northwind.example", icp_fit="200 people",
                         status="new", source="manual")
    db_leads.create_lead("=CMD", company="Northwind", email="formula@northwind.example",
                         status="draft_ready", source="import")
    db_leads.create_lead("Robin Banks", company="Acme", email="robin@acme.example",
                         status="dismissed", source="manual")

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


def _get(base: str, path: str) -> tuple[int, dict, bytes]:
    """(status, headers, body) of a GET. A 4xx is a status, not an exception."""
    request = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _post(base: str, path: str, payload) -> tuple[int, dict, bytes]:
    """(status, headers, body) of a POST with a JSON body."""
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(base + path, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def test_the_export_of_the_leads_answers_a_file(server):
    """200, a CSV, and a file the browser downloads."""
    status, headers, body = _get(server, "/api/leads/export.csv")
    assert status == 200
    assert headers.get("Content-Type") == "text/csv; charset=utf-8"
    assert headers.get("Content-Disposition") == 'attachment; filename="leads.csv"'
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    assert text.splitlines()[0] == "id,name,company,email,website,status,icp_fit,source,created_at"
    assert "Alex Turner" in text
    assert "Northwind" in text


def test_the_export_of_the_leads_neutralizes_a_formula(server):
    """The lead whose name is a formula travels as the text it is."""
    _status, _headers, body = _get(server, "/api/leads/export.csv")
    text = body.decode("utf-8-sig")
    assert "'=CMD" in text
    assert "\n=CMD" not in text


def test_the_export_of_the_leads_respects_the_filter(server):
    """``?status=`` narrows the file the same way it narrows the list."""
    _status, _headers, body = _get(server, "/api/leads/export.csv?status=new")
    text = body.decode("utf-8-sig")
    assert "Alex Turner" in text
    assert "Robin Banks" not in text


def test_the_export_of_the_leads_respects_the_search(server):
    """``?q=`` searches the file the same way it searches the list."""
    _status, _headers, body = _get(server, "/api/leads/export.csv?q=acme")
    text = body.decode("utf-8-sig")
    assert "Robin Banks" in text
    assert "Alex Turner" not in text


def test_the_export_of_the_leads_refuses_a_state_that_is_not(server):
    """A state that is not part of the workflow is a 400, never a 500."""
    status, _headers, _body = _get(server, "/api/leads/export.csv?status=nope")
    assert status == 400


def test_the_export_of_the_invoices_answers_a_file(server):
    """200, a CSV, and a file the browser downloads."""
    status, headers, body = _post(server, "/api/workflows/invoices-csv", {"invoices": INVOICES})
    assert status == 200
    assert headers.get("Content-Type") == "text/csv; charset=utf-8"
    assert headers.get("Content-Disposition") == 'attachment; filename="invoices.csv"'
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    assert text.splitlines()[0] == "date,vendor,invoice_no,net,vat,total,currency,notes"
    assert "2026-02-01,Northwind,NW-001,1200.00,240.00,1440.00,EUR" in text
    # The vendor that is a formula is written as the text it is.
    assert "'=CMD" in text
    assert "'@SUM(1+1)" in text


def test_the_export_of_the_invoices_refuses_a_list_that_is_not_there(server):
    """Without the list there is no file: a 400 that says what is missing."""
    status, _headers, body = _post(server, "/api/workflows/invoices-csv", {})
    assert status == 400
    assert json.loads(body.decode("utf-8"))["ok"] is False


def test_the_export_of_the_invoices_refuses_a_list_that_is_not_a_list(server):
    """A list is a list: a string is not one."""
    status, _headers, _body = _post(server, "/api/workflows/invoices-csv", {"invoices": "NW-001"})
    assert status == 400


def test_the_export_of_the_invoices_refuses_a_row_that_is_not_an_object(server):
    """One line per invoice: a row that is not an object cannot be one."""
    status, _headers, _body = _post(server, "/api/workflows/invoices-csv",
                                    {"invoices": [{"vendor": "Northwind"}, "NW-002"]})
    assert status == 400


def test_the_export_of_the_invoices_answers_a_file_with_no_invoices(server):
    """An empty list is a file with only the header, not an error."""
    status, _headers, body = _post(server, "/api/workflows/invoices-csv", {"invoices": []})
    assert status == 200
    assert len(body.decode("utf-8-sig").splitlines()) == 1


# ── the page of the leads ─────────────────────────────────────────────────

class _Scan(HTMLParser):
    """What a policy of the server would have to allow in one page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_attrs = 0
        self.handlers: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for k in a:
            if k.startswith("on"):
                self.handlers.append(k)
            elif k == "style":
                self.style_attrs += 1


def test_the_page_of_the_leads_has_no_inline_code():
    """The strict policy of the server: no inline script, no inline style."""
    scan = _Scan()
    scan.feed(LEADS_HTML)
    assert scan.inline_scripts == 0
    assert scan.style_attrs == 0
    assert not scan.handlers


def test_the_script_of_the_leads_has_no_inline_code():
    """The script of the page follows the same rule."""
    code = re.sub(r"^[ \t]*//.*$", "", LEADS_JS, flags=re.M)  # a word in a comment is not code
    assert not re.search(r"\son[a-z]{3,}\s*=", code)
    assert not re.search(r"""\sstyle\s*=\s*["']""", code)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on[a-z]+)["']""", code)


def test_the_page_has_the_button_of_the_export():
    """A real button, with an id the script can find and words to translate."""
    assert 'id="export-csv"' in LEADS_HTML
    assert 'data-i18n="leads.export_csv"' in LEADS_HTML
    assert "<script" in LEADS_HTML and "onclick" not in LEADS_HTML


def test_the_button_asks_for_the_file_of_the_filter():
    """The pill and the search travel with the request, so the file and the
    screen always agree."""
    assert "/api/leads/export.csv" in LEADS_JS
    assert "params.set('status'" in LEADS_JS
    assert "params.set('q'" in LEADS_JS


def test_the_words_of_the_export_are_in_both_languages():
    """Every word of the button is in the two dictionaries."""
    for lang in ("en", "es"):
        words = json.loads((WEB / "i18n" / f"leads.{lang}.json").read_text(encoding="utf-8"))["leads"]
        for key in ("export_csv", "export_hint", "exported"):
            assert words.get(key), f"leads.{lang}.json has no {key}"
