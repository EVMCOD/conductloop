"""The health and the stats of the app, out of the monolith (task #30).

Two questions about the app itself, one group:

* *is it alive?* — the health check: the database, the version of the code and
  the version of the schema of the database. It is cheap, and it answers 503
  when the database cannot be reached, so a server stuck with a dead database
  is recycled instead of looking 'up';
* *what does it hold?* — the counters of the dashboard (``/api/stats``) and
  the status the app publishes for the outside world (``/api/status.json`` and
  the page that reads it).

The group moved here with the same answers, the same status codes and the
same security:

* ``/api/health`` and ``/health`` are public GETs: they are on the list of
  the paths that may be read from anywhere (the health checks of the desktop
  shell, the status pages of the outside world), and they never carry a
  secret — only the version of the code, the version of the schema and the
  id of the instance;
* ``/api/stats`` is an ordinary GET: from the machine itself there is nothing
  to ask for, anywhere else it needs a session;
* ``/api/status.json`` is an ordinary GET too. It publishes the last check of
  every URL the app watches with ``Access-Control-Allow-Origin: *`` for the
  status aggregators, but the origin guard still refuses a page of another
  site to read it, exactly as before the move;
* ``/status`` is the page that reads that JSON for a human.

Nothing here writes: these routes only read the tables the indexers fill.

Two rules the group keeps on top of that, whatever the request carries:

* no answer of the group carries the traceback of the server. A database
  that cannot be read is the empty answer of the route (the counters of
  zero, the empty list of the watched URLs) and a line in the log — never
  a 500, and never the text of the exception (which can carry a path, a
  query or a secret of the machine);
* every answer of the API of the group is JSON, the errors and the
  unknown paths included: a client of an API deserves JSON on every path
  (the status page is the exception: it is a page for a human). The group
  reads only, so a write on its paths (a POST on the health check, a
  DELETE on the stats) is a clean 404, and a path of the group that is
  not a route of it is the same 404.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from . import db
from .routing import router

log = logging.getLogger(__name__)

# The pages of the app live next to this module (same folder as server.py).
STATIC_DIR = Path(__file__).resolve().parent / "web"

# The answer of a path that is not a route of the group: the same JSON the
# server answers on a path it does not know, so a client of the API reads
# it like any other answer.
_NOT_FOUND = b'{"error":"not found"}'


def _err(handler, status: int, body: bytes) -> None:
    """Every answer of the group is JSON, the errors included."""
    handler._send(status, body, "application/json")


def _drain(handler) -> None:
    """Read the body of a request the group does not answer.

    A body that is not read stays in the socket: the next request of the
    same connection would read it as a request of its own.
    """
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except (AttributeError, TypeError, ValueError):
        length = 0
    if length > 0:
        try:
            handler.rfile.read(length)
        except OSError:
            pass


def _version() -> str:
    # The desktop app passes its own version to the bundled server (there is no
    # package metadata inside the PyInstaller bundle).
    app = os.environ.get("CONDUCTLOOP_APP_VERSION", "").strip()
    if app:
        return app[:32]
    try:
        from importlib.metadata import version
        return version("conductloop")
    except Exception:
        return "dev"


def _json_ok(handler, obj) -> None:
    """The compact JSON the dashboard reads (the same one as before)."""
    handler._send(200, json.dumps(obj, default=str).encode(), "application/json")


@router.get("/api/health")
@router.get("/health")
def health(handler) -> None:
    """Public health check: cheap, and 503 when the DB is unreachable so a
    server stuck with a dead DB is recycled instead of looking 'up'. Enriched
    with version + schema migration version for observability."""
    db_ok = True
    schema_version = None
    migrations_module: Any = None
    try:
        from . import migrations as _migrations
        migrations_module = _migrations
    except Exception:  # pragma: no cover - the module ships with the app
        pass
    try:
        with db.get_connection() as conn:
            conn.execute("SELECT 1")
            if migrations_module is not None:
                try:
                    schema_version = migrations_module.current_version(conn)
                except Exception as e:
                    # The database is alive; only the version of the schema
                    # could not be read. That is not a dead database: the
                    # answer stays 200 (the server must not be recycled for
                    # a counter it did not read).
                    log.warning("the version of the schema could not be read: %s", e)
    except Exception:
        db_ok = False
    payload = {"ok": db_ok, "service": "conductloop", "db": db_ok,
               "version": _version(), "schema_version": schema_version,
               "ts": int(time.time())}
    # Instance id: the desktop app passes a random one per launch and uses it
    # to check that the process listening on the port is really the one it
    # spawned — otherwise a local process that grabbed the port first would
    # receive the boot nonce and become the app's privileged origin
    # (2026-10-23). The app looks for the whole id in the body, so it is echoed
    # in full: a shortened one never matched and the window waited ~2.5 min,
    # then loaded without the boot nonce and got 403 app_token_required.
    instance = (os.environ.get("CONDUCTLOOP_INSTANCE_ID") or "").strip()
    if instance and os.environ.get("CONDUCTLOOP_APP_TOKEN"):
        payload["instance"] = instance
    handler._send(
        200 if db_ok else 503,
        json.dumps(payload).encode(),
        "application/json",
    )


@router.get("/api/stats")
def stats(handler) -> None:
    """What the library holds: the documents, by source, and the last runs of
    the indexer.

    A database that cannot be read is the empty library (the counters of
    zero), not a 500: the sidebar of the dashboard asks for these counters
    on every visit, and a 500 there is a broken page.
    """
    try:
        payload = db.stats()
    except Exception as e:
        log.warning("the counters of the library could not be read: %s", e)
        payload = {"total": 0, "per_source": [], "last_runs": []}
    _json_ok(handler, payload)


def _checked_at(row) -> int:
    """The moment of the last check of a row, or zero when it is not one.

    A row with a broken timestamp (a text where a number was expected) is
    not a crash of the server: the status page still answers, and it shows
    that row without a date.
    """
    try:
        return int(row.get("checked_at") or 0)
    except (AttributeError, TypeError, ValueError):
        return 0


@router.get("/api/status.json")
def status_json(handler) -> None:
    """The status the app publishes for the outside world: the last check of
    every URL it watches."""
    from .indexers import live_urls
    try:
        rows = live_urls.latest()
    except Exception as e:
        # The watched URLs live in the database: a database that cannot be
        # read is an empty status (nothing is known to be down), not a 500.
        log.warning("the status of the watched URLs could not be read: %s", e)
        rows = []
    # Find max checked_at
    checked_at = max((_checked_at(r) for r in rows), default=0)
    handler._send(200, json.dumps({"rows": rows, "checked_at": checked_at}, default=str).encode(), "application/json",
                   headers={"Cache-Control": "no-cache, must-revalidate", "Access-Control-Allow-Origin": "*"})


@router.get("/status")
def status_page(handler) -> None:
    """The status page (HTML): the same thing, for a human."""
    path = STATIC_DIR / "status.html"
    try:
        body = path.read_bytes()
    except OSError:
        # The page is not there (a build without it), or it cannot be read
        # (it is a directory, the disk says no): both are the same 404.
        handler._send(404, b"status page not found", "text/plain")
        return
    handler._send(200, body, "text/html", headers={"Cache-Control": "no-cache, must-revalidate"})


# ── the group does not write ──────────────────────────────────────────────
# The group reads the tables the indexers fill: it never writes one. A write
# on its paths is the clean 404 of the group, in JSON like every answer of it.

def health_no_write(handler) -> None:
    """The group is read-only: a write on it is a clean 404."""
    _drain(handler)
    _err(handler, 404, _NOT_FOUND)


# ── the paths of the group that are not a route of it ─────────────────────
# The catch-alls come last on purpose: every route of the group above is
# registered before them, so they only answer what none of them answered.

def health_unknown(handler, rest) -> None:
    """A path under the group that is not a route of it.

    There is no second route to ask for under the health group (no alert of
    its own, no document of its own): the answer is the 404 of the group, in
    JSON like every other answer of it.
    """
    _drain(handler)
    _err(handler, 404, _NOT_FOUND)


# The paths of the group, and the methods that are not answered on them.
_GROUP_PATHS = ("/api/health", "/health", "/api/stats", "/api/status.json", "/status")

for _method in ("POST", "PUT", "PATCH", "DELETE"):
    for _path in _GROUP_PATHS:
        # A write on a path of the group: the clean 404 of the group.
        router.add(_method, _path, health_no_write)
        # A path under the group that is not a route of it (a tail, a file
        # name, a ".." that tries to walk out of it): the same clean 404.
        router.add(_method, f"{_path}/<rest...>", health_unknown)

for _path in _GROUP_PATHS:
    router.add("GET", f"{_path}/<rest...>", health_unknown)
