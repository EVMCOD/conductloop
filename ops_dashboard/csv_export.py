"""Safe CSV exports: the leads of the Mini-CRM and the invoices of accounting.

Two files, one rule between them: a cell of a CSV is text, and a
spreadsheet reads some text as a formula. A lead called ``=cmd|'/c calc'!A1``
or an invoice whose vendor is ``@SUM(1+1)`` would *run* when the accountant
opens the file. The file is written by this app, but the words in it come
from somewhere else: a web page, a supplier, a form somebody filled in.

So every cell goes through ``sanitize_csv_cell`` before it is written: a
cell that starts with ``=``, ``+``, ``-``, ``@``, a tab or a carriage return
gets a single quote in front, and the spreadsheet shows the text instead of
running it. Nothing else is touched — the accents, the commas and the
quotes of a cell are the business of the CSV writer, not of this module.

The two exports:

* ``leads_to_csv(leads)`` — the pipeline of the CRM: id, name, company,
  email, website, status, icp_fit, source, created_at;
* ``invoices_to_csv(invoices)`` — the rows of accounting: date, vendor,
  invoice_no, net, vat, total, currency, notes.

Both return the bytes of the file: UTF-8 **with a BOM**, because Excel
opens a file without it in the local codepage and the accents of a name
break. The BOM is the first thing in the file and the spreadsheet skips it.

A number is written as it is — but a negative amount starts with a minus,
so it is quoted like any other sign: the accountant reads ``-120.00`` and
the spreadsheet treats it as text, not as a formula. That is the price of
the rule, and it is the safe one.

And the way back: ``parse_leads_csv`` reads a list of prospects that comes
from somewhere else (a file the owner picks, a list exported by another
tool). The other end of the file is not this app, so the header of the
file is not this app either: it says whatever the tool that wrote it
wanted to say ("Full Name", "Organization", "URL"...). The parser reads
the usual names whatever their case and their spaces, and it stops at
500 rows: a file that is not a list is not a reason to write a thousand
leads.
"""
from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping

# The characters that make a spreadsheet read a cell as a formula instead of
# as text. A cell that starts with one of them is written with a quote in
# front, so it is shown and not run.
FORMULA_STARTS: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")

# The quote that turns a formula into text.
QUOTE = "'"

# The columns of the export of the leads, in the order they are written.
LEAD_COLUMNS: tuple[str, ...] = (
    "id", "name", "company", "email", "website", "status", "icp_fit", "source", "created_at",
)

# The columns of the export of the invoices, in the order they are written.
INVOICE_COLUMNS: tuple[str, ...] = (
    "date", "vendor", "invoice_no", "net", "vat", "total", "currency", "notes",
)

# ── the import of a list of prospects ──────────────────────────────────────

# The fields of a lead that a list of prospects can fill.
LEAD_IMPORT_FIELDS: tuple[str, ...] = (
    "name", "company", "email", "website", "icp_fit", "notes",
)

# The names a column of a list may carry, per field of the lead. The name
# of the column is normalized before it is looked up here (lower case,
# spaces and dashes become underscores), so "Full Name", "full name" and
# "full-name" are the same name and "E-mail" is the address.
#
# The free text of the list — the column a list calls "notes", "ICP fit",
# "fit" or "comment" — fills two fields of the lead: the fit (why the
# prospect is on the list, the column the page of the CRM shows) and the
# notes (where the words of the list are kept).
LEAD_IMPORT_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "full_name", "fullname"),
    "company": ("company", "organization", "organisation", "company_name"),
    "email": ("email", "e_mail", "mail", "email_address"),
    "website": ("website", "url", "web", "site", "website_url"),
    "icp_fit": ("icp_fit", "icp", "fit", "notes", "note", "comment", "comments"),
    "notes": ("notes", "note", "comment", "comments", "icp_fit", "fit"),
}

# How many rows of a list are read: a list of prospects is a list, not a
# database dump. The rows above the cap are not read at all.
MAX_IMPORT_ROWS = 500


def _import_fields_by_header() -> dict[str, tuple[str, ...]]:
    """The name of a column -> the fields of the lead that it fills."""
    out: dict[str, tuple[str, ...]] = {}
    for field, names in LEAD_IMPORT_ALIASES.items():
        for name in names:
            fields = out.setdefault(name, ())
            if field not in fields:
                out[name] = fields + (field,)
    return out


# The lookup of the names of the columns (built once, at import time).
IMPORT_FIELDS_BY_HEADER: dict[str, tuple[str, ...]] = _import_fields_by_header()


def _header_key(header: str) -> str:
    """The name of a column as a key: "Full Name" and "full-name" are one.

    The name is written in lower case, the spaces and the dashes become
    underscores and the spaces of any kind are one space: "  ICP Fit  "
    and "icp-fit" are the same column.
    """
    text = (header or "").replace(chr(0xFEFF), "").strip().lower().strip(":")
    text = text.replace("-", " ").replace("_", " ")
    return "_".join(text.split())


def parse_leads_csv(csv_text: str, max_rows: int = MAX_IMPORT_ROWS) -> list[dict]:
    """The rows of a list of prospects, as the fields of a lead.

    The list comes from somewhere else, so its header is not the header
    of this app: the columns are looked up in ``LEAD_IMPORT_ALIASES`` by
    their normalized name, and the usual names are understood whatever
    their case and their spaces ("Full Name", "full-name", "FULL NAME").

    The words of a cell are trimmed, the empty rows are skipped and the
    list stops at ``max_rows`` rows (500 by default): a file that is not
    a list of prospects is not a reason to write a thousand leads.

    One dictionary per row, with the keys of the fields of a lead
    (``name``, ``company``, ``email``, ``website``, ``icp_fit`` and
    ``notes``). A row without a name is returned with an empty name: it
    is not a lead, and the caller decides what to do with it.

    Nothing is read when the file has no header this module understands,
    or when it has no column of names: not a single lead can come out of
    it, and the caller has to say so.
    """
    if isinstance(csv_text, bytes):
        csv_text = csv_text.decode("utf-8", "replace")
    if not isinstance(csv_text, str):
        return []
    limit = max(0, int(max_rows))
    if not limit:
        return []
    reader = csv.reader(io.StringIO(csv_text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        return []
    except csv.Error:
        return []
    columns = [_header_key(cell) for cell in header]
    # The fields the header can fill: a column called "Full Name" fills
    # the name of the lead, like a column called "name".
    known: set[str] = set()
    for column in columns:
        known.update(IMPORT_FIELDS_BY_HEADER.get(column, ()))
    if "name" not in known:
        return []
    rows: list[dict] = []
    try:
        for cells in reader:
            if len(rows) >= limit:
                break
            # A row of empty cells is a line of the file, not a prospect.
            if not any((cell or "").strip() for cell in cells):
                continue
            row = {field: "" for field in LEAD_IMPORT_FIELDS}
            # Two passes: a column called exactly like the field it fills
            # wins ("notes" fills the notes, "icp_fit" fills the fit), and
            # the names that are only aliases fill what is still empty (a
            # column called "notes" also keeps the free text of the list
            # as the fit of the prospect).
            for exact in (True, False):
                for index, cell in enumerate(cells):
                    if index >= len(columns):
                        break
                    column = columns[index]
                    text = (cell or "").strip()
                    if not text:
                        continue
                    targets: tuple[str, ...]
                    if exact:
                        if column not in LEAD_IMPORT_FIELDS:
                            continue
                        targets = (column,)
                    else:
                        targets = IMPORT_FIELDS_BY_HEADER.get(column, ())
                    for field in targets:
                        if not row[field]:
                            row[field] = text
            rows.append(row)
    except csv.Error:
        # A file the reader cannot finish: the rows that were read are
        # the rows that are there.
        pass
    return rows


def _cell_text(value: object) -> str:
    """The value of a cell as text: never None, never a Python repr.

    A missing value is an empty cell. A number is written as it is. A list
    or an object (an invoice with an unexpected shape) is written as JSON,
    which is readable and never ambiguous.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def sanitize_csv_cell(value: object) -> str:
    """The value of a cell, safe to write in a spreadsheet.

    ``None`` is an empty cell and a number is written as it is. A text that
    starts with ``=``, ``+``, ``-``, ``@``, a tab or a carriage return gets a
    single quote in front, so the spreadsheet shows it instead of running it.
    Everything else is left exactly as it is.
    """
    text = _cell_text(value)
    if text and text[0] in FORMULA_STARTS:
        return QUOTE + text
    return text


def _value_of(row: object, column: str) -> object:
    """The value of a column of a row, or nothing when there is no row."""
    if isinstance(row, Mapping):
        return row.get(column)
    return ""


def _write_csv(columns: tuple[str, ...], rows: Iterable[object]) -> bytes:
    """The bytes of a CSV file: the header, then one line per row.

    UTF-8 with a BOM (Excel needs it to read the accents right), CRLF as
    the end of the line (what the CSV of a spreadsheet is), and every cell
    through ``sanitize_csv_cell``.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([sanitize_csv_cell(_value_of(row, column)) for column in columns])
    return buffer.getvalue().encode("utf-8-sig")


def leads_to_csv(leads: Iterable[object]) -> bytes:
    """The leads of the CRM as the bytes of a CSV file.

    The rows are the dictionaries of the database (the same ones the API
    answers). ``created_at`` is the moment the lead was captured, as it is
    stored: the seconds since the epoch.
    """
    return _write_csv(LEAD_COLUMNS, leads)


def invoices_to_csv(invoices: Iterable[object]) -> bytes:
    """The invoices of accounting as the bytes of a CSV file.

    The rows are the dictionaries of the body of the request: what the
    workflow of the invoices produced. A field that is not there is an
    empty cell, never an error: an invoice with an unreadable date is still
    an invoice the accountant wants to see.
    """
    return _write_csv(INVOICE_COLUMNS, invoices)
