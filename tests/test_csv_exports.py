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

And the way back (task #98): ``POST /api/leads/import`` reads a list of
prospects that comes from somewhere else — the header of that file is not
the header of the app, the rows are trimmed, the empty ones are skipped,
the list stops at 500 rows and the prospects whose address is already in
the pipeline are not written twice. The button of the import lives in
``/leads`` too, in a sheet that a keyboard can close.

The page is checked too: the buttons of the export and of the import live
in ``/leads``, and that page is served with the strict policy of the
server (no inline script, no inline style, no event handler) — a button
that breaks the policy of its page is a button nobody can press.

No network, no provider, no keys: the server only reads the throwaway
database of the fixture.

    pytest tests/test_csv_exports.py -v
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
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

# Node runs the keyboard of the page: it is not installed everywhere.
NODE = shutil.which("node")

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
    body = csv_export.leads_to_csv([{"id": 1, "name": "Alex Marlow", "company": "Northwind"}])
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    assert text.splitlines()[0] == "id,name,company,email,website,status,icp_fit,source,created_at"
    assert "Alex Marlow" in text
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

    db_leads.create_lead("Alex Marlow", company="Northwind", email="alex@northwind.example",
                         website="https://northwind.example", icp_fit="200 people",
                         status="new", source="manual")
    db_leads.create_lead("=CMD", company="Northwind", email="formula@northwind.example",
                         status="draft_ready", source="import")
    db_leads.create_lead("Robin Marsh", company="Acme", email="robin@acme.example",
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
    assert "Alex Marlow" in text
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
    assert "Alex Marlow" in text
    assert "Robin Marsh" not in text


def test_the_export_of_the_leads_respects_the_search(server):
    """``?q=`` searches the file the same way it searches the list."""
    _status, _headers, body = _get(server, "/api/leads/export.csv?q=acme")
    text = body.decode("utf-8-sig")
    assert "Robin Marsh" in text
    assert "Alex Marlow" not in text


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


# ── the import of a list of prospects ──────────────────────────────────────

# The list of the tests: prospects of Northwind, like the rest of the
# house. The header is the one a spreadsheet writes.
LIST_CSV = (
    "name,company,email,website,notes\n"
    "Sam Carter,Northwind,sam@northwind.example,https://northwind.example,200 people\n"
    "Iris Vogel,Northwind,iris@northwind.example,,\n"
)

# The same list with the header another tool wrote: the words of the
# header are not the words of the app.
LIST_CSV_OTHER_HEADERS = (
    "Full Name,Organization,E-mail,URL,ICP Fit\n"
    "Casey Nolan,Northwind,casey@northwind.example,https://northwind.example,200 people\n"
)


def _import(server, csv_text):
    """POST the text of a list to the import and answer the JSON of it."""
    status, _headers, body = _post(server, "/api/leads/import", {"csv": csv_text})
    return status, json.loads(body.decode("utf-8"))


def _leads(server):
    """The leads of the pipeline, as the API answers them."""
    _status, _headers, body = _get(server, "/api/leads")
    return json.loads(body.decode("utf-8"))["leads"]


def test_a_list_of_prospects_is_read_into_the_fields_of_a_lead():
    """The rows of the file are the fields of a lead."""
    rows = csv_export.parse_leads_csv(LIST_CSV)
    assert len(rows) == 2
    first = rows[0]
    assert first["name"] == "Sam Carter"
    assert first["company"] == "Northwind"
    assert first["email"] == "sam@northwind.example"
    assert first["website"] == "https://northwind.example"
    # The free text of the list is kept twice: as the fit of the prospect
    # (the column the page of the CRM shows) and as its notes.
    assert first["icp_fit"] == "200 people"
    assert first["notes"] == "200 people"


def test_the_columns_of_a_list_may_be_called_in_another_way():
    """The header of the file is not the header of the app."""
    rows = csv_export.parse_leads_csv(LIST_CSV_OTHER_HEADERS)
    assert len(rows) == 1
    row = rows[0]
    assert row["name"] == "Casey Nolan"
    assert row["company"] == "Northwind"
    assert row["email"] == "casey@northwind.example"
    assert row["website"] == "https://northwind.example"
    assert row["icp_fit"] == "200 people"


def test_the_words_of_a_cell_are_trimmed_and_the_empty_rows_are_skipped():
    """A list of a spreadsheet has empty lines in it."""
    rows = csv_export.parse_leads_csv(
        "name,email\n  Sam Carter  ,  sam@northwind.example  \n"
        "\n"
        ",,\n"
        "Iris Vogel,iris@northwind.example\n"
    )
    assert [row["name"] for row in rows] == ["Sam Carter", "Iris Vogel"]
    assert rows[0]["email"] == "sam@northwind.example"


def test_the_list_stops_at_five_hundred_rows():
    """A file that is not a list is not a reason to write a thousand leads."""
    text = "name,email\n" + "".join(f"Prospect {i},prospect{i}@example.com\n" for i in range(600))
    rows = csv_export.parse_leads_csv(text)
    assert len(rows) == 500
    assert rows[0]["name"] == "Prospect 0"
    assert rows[-1]["name"] == "Prospect 499"
    # The cap is the caller's: a smaller one stops earlier.
    assert len(csv_export.parse_leads_csv(text, max_rows=10)) == 10


def test_a_file_without_a_header_this_module_understands_reads_nothing():
    """A file that is not a list of prospects is not a list of leads."""
    assert csv_export.parse_leads_csv("foo,bar\n1,2\n") == []
    assert csv_export.parse_leads_csv("") == []
    assert csv_export.parse_leads_csv("name\n") == []


def test_a_list_without_a_column_of_names_reads_nothing():
    """A lead cannot do without a name: a list that has none is not a list."""
    assert csv_export.parse_leads_csv("company,email\nNorthwind,sam@northwind.example\n") == []


def test_a_row_without_a_name_is_returned_with_an_empty_name():
    """The caller decides: a row without a name is not a lead."""
    rows = csv_export.parse_leads_csv("name,email\n,sam@northwind.example\n")
    assert len(rows) == 1
    assert rows[0]["name"] == ""
    assert rows[0]["email"] == "sam@northwind.example"


def test_the_import_writes_the_prospects_of_the_list(server):
    """200, the numbers of the import and the leads in the pipeline."""
    status, body = _import(server, LIST_CSV)
    assert status == 200
    assert body["ok"] is True
    assert body["imported"] == 2
    assert body["skipped"] == 0
    assert body["total"] == 2
    imported = [row for row in _leads(server) if row["source"] == "csv_import"]
    assert sorted(row["name"] for row in imported) == ["Iris Vogel", "Sam Carter"]
    lead = next(row for row in imported if row["name"] == "Sam Carter")
    assert lead["company"] == "Northwind"
    assert lead["email"] == "sam@northwind.example"
    assert lead["website"] == "https://northwind.example"
    assert lead["icp_fit"] == "200 people"
    # An imported prospect is a new lead of the pipeline: nothing is sent.
    assert lead["status"] == "new"
    assert lead["draft_subject"] == ""
    assert lead["draft_body"] == ""


def test_the_import_reads_the_columns_of_the_list_in_another_way(server):
    """The header of the file is not the header of the app."""
    status, body = _import(server, LIST_CSV_OTHER_HEADERS)
    assert status == 200
    assert body["imported"] == 1
    assert body["skipped"] == 0
    lead = next(row for row in _leads(server) if row["email"] == "casey@northwind.example")
    assert lead["name"] == "Casey Nolan"
    assert lead["company"] == "Northwind"
    assert lead["website"] == "https://northwind.example"
    assert lead["icp_fit"] == "200 people"


def test_the_import_skips_the_prospects_that_are_already_in_the_pipeline(server):
    """A prospect is not written twice: neither one of the pipeline nor one
    that the file repeats."""
    status, body = _import(server, (
        "name,email\n"
        "Alex Marlow,alex@northwind.example\n"      # already in the pipeline
        "Dana Ruiz,dana@northwind.example\n"
        "Dana Ruiz,dana@northwind.example\n"        # twice in the same file
    ))
    assert status == 200
    assert body["imported"] == 1
    assert body["skipped"] == 2
    assert body["total"] == 3
    assert len([row for row in _leads(server) if row["email"] == "dana@northwind.example"]) == 1


def test_the_import_skips_a_row_without_a_name(server):
    """A lead cannot do without a name: the row is skipped, not written."""
    status, body = _import(server, "name,email\n,ghost@northwind.example\n")
    assert status == 200
    assert body["imported"] == 0
    assert body["skipped"] == 1
    assert body["total"] == 1
    assert not [row for row in _leads(server) if row["email"] == "ghost@northwind.example"]


def test_the_import_stops_at_five_hundred_rows(server):
    """The cap is the cap of the server too, not only of the reader."""
    text = "name,email\n" + "".join(f"Prospect {i},prospect{i}@example.com\n" for i in range(501))
    status, body = _import(server, text)
    assert status == 200
    assert body["imported"] == 500
    assert body["total"] == 500


@pytest.mark.parametrize("payload", [
    {},                                  # there is no csv at all
    {"csv": ""},                         # an empty file
    {"csv": "   \n  "},                  # a file of spaces
    {"csv": 42},                         # the text of a file is text
    {"csv": ["name"]},                   # a list is not a file
    {"csv": "foo,bar\n1,2\n"},           # a file this app does not understand
    {"csv": "company,email\nNorthwind,sam@northwind.example\n"},   # no column of names
])
def test_the_import_refuses_what_is_not_a_list(server, payload):
    """A clean 400: the answer says what is wrong and nothing is written."""
    status, body = _import(server, payload)
    assert status == 400, body
    assert body["ok"] is False
    assert body["error"]
    assert body["message"]


def test_the_import_of_a_list_that_is_not_json_is_refused(server):
    """The body of the import is a JSON object: anything else is a 400."""
    request = urllib.request.Request(server + "/api/leads/import", data=b"csv=name",
                                     method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    assert status == 400


# ── the page of the import ─────────────────────────────────────────────────

def test_the_page_has_the_button_of_the_import():
    """A real button, next to the export, with words to translate."""
    assert 'id="import-csv"' in LEADS_HTML
    assert 'data-i18n="leads.import_csv"' in LEADS_HTML
    assert "<script" in LEADS_HTML and "onclick" not in LEADS_HTML


def test_the_sheet_of_the_import_is_a_dialog():
    """It says what it is (a dialog with a name) and it starts closed."""
    assert 'id="import-modal"' in LEADS_HTML
    assert 'role="dialog"' in LEADS_HTML
    assert 'aria-modal="true"' in LEADS_HTML
    assert 'aria-labelledby="import-modal-title"' in LEADS_HTML
    assert re.search(r'id="import-modal"[^>]*hidden', LEADS_HTML)
    for element_id in ("import-modal-title", "import-modal-hint", "import-file",
                       "import-text", "import-modal-send", "import-modal-cancel",
                       "import-modal-close"):
        assert f'id="{element_id}"' in LEADS_HTML, element_id


def test_the_script_imports_the_list():
    """The sheet sends the text of the list to the server."""
    assert "/api/leads/import" in LEADS_JS
    assert "openImportModal" in LEADS_JS
    assert "closeImportModal" in LEADS_JS
    assert "importLeads" in LEADS_JS
    # The text of the file is what travels to the server.
    assert "JSON.stringify({csv: csv})" in LEADS_JS
    # The file the person picked is read in the page, never sent as a
    # binary: the server only understands text.
    assert "readAsText" in LEADS_JS
    # Escape closes the sheet: the way out for the people who type.
    assert "ev.key !== 'Escape'" in LEADS_JS


def test_the_words_of_the_import_are_in_both_languages():
    """Every word of the import is in the two dictionaries."""
    for lang in ("en", "es"):
        words = json.loads((WEB / "i18n" / f"leads.{lang}.json").read_text(encoding="utf-8"))["leads"]
        for key in ("import_csv", "import_title", "import_close", "import_hint",
                    "import_file", "import_paste", "import_paste_ph", "import_action",
                    "import_cancel", "import_empty", "import_no_file", "import_failed",
                    "imported"):
            assert words.get(key), f"leads.{lang}.json has no {key}"


def test_the_two_languages_say_the_same_thing_about_the_import():
    """A word in one language and not in the other is a key on the screen."""
    english = json.loads((WEB / "i18n" / "leads.en.json").read_text(encoding="utf-8"))["leads"]
    spanish = json.loads((WEB / "i18n" / "leads.es.json").read_text(encoding="utf-8"))["leads"]
    assert set(english) == set(spanish)
    # The numbers of the import are filled in both languages.
    for words in (english, spanish):
        assert "{imported}" in words["imported"]
        assert "{skipped}" in words["imported"]


# ── the keyboard of the sheet of the import ─────────────────────────────────
# The checks above read the source. This one runs the Escape key of the
# sheet in node, against a page that is only a dictionary of elements:
# the sheet has to close, and a key that is not Escape has to leave it
# alone.

def _balanced(src: str, start: int) -> int | None:
    """The index after the brace that closes the one at ``start``.

    The strings are skipped: a brace inside a sentence is not a brace.
    """
    depth = 0
    quote = ""
    i = start
    while i < len(src):
        char = src[i]
        if quote:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = ""
            i += 1
            continue
        if char in "\"'`":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _function(src: str, name: str) -> str:
    """The source of one function of the script, braces balanced."""
    match = re.search(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\(", src)
    assert match, name + ": the function is not there"
    start = src.index("{", match.end())
    end = _balanced(src, start)
    assert end, name + ": the braces are not balanced"
    return src[match.start():end]


def _escape_handler_of_the_import() -> str:
    """The body of the listener of the Escape key of the sheet."""
    for match in re.finditer(r"document\.addEventListener\('keydown', \(ev\) => \{", LEADS_JS):
        start = match.end() - 1
        end = _balanced(LEADS_JS, start)
        assert end, "the braces of the listener are not balanced"
        block = LEADS_JS[start:end]
        if "importModal" in block and "Escape" in block:
            return block
    raise AssertionError("the sheet of the import has no listener for the Escape key")


IMPORT_HARNESS = """
const els = {'import-modal': {hidden: false}};
global.document = {
  getElementById: function (id) { return els[id] || null; },
  activeElement: null
};
let importReturnFocus = null;
%(functions)s
const handler = function (ev) %(block)s;
let prevented = 0;
const key = function (name) {
  handler({key: name, preventDefault: function () { prevented += 1; }});
};
const out = {};
// The sheet is open: the key closes it.
key('Escape');
out.open = {hidden: els['import-modal'].hidden, prevented: prevented};
// The sheet is closed: the key does nothing.
els['import-modal'].hidden = true;
prevented = 0;
key('Escape');
out.closed = {hidden: els['import-modal'].hidden, prevented: prevented};
// A key that is not Escape leaves the sheet alone.
els['import-modal'].hidden = false;
prevented = 0;
key('Enter');
out.other = {hidden: els['import-modal'].hidden, prevented: prevented};
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_escape_key_closes_the_sheet_of_the_import_in_the_browser():
    """The key closes the sheet that is open, does nothing when there is
    none, and leaves the sheet alone for any other key."""
    code = IMPORT_HARNESS % {
        "functions": "\n".join(_function(LEADS_JS, name)
                              for name in ("importModal", "closeImportModal")),
        "block": _escape_handler_of_the_import(),
    }
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["open"] == {"hidden": True, "prevented": 1}, out["open"]
    assert out["closed"] == {"hidden": True, "prevented": 0}, out["closed"]
    assert out["other"] == {"hidden": False, "prevented": 0}, out["other"]
