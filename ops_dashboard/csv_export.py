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
