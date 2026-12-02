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
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import db
from .routing import router

# The pages of the app live next to this module (same folder as server.py).
STATIC_DIR = Path(__file__).resolve().parent / "web"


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
    try:
        from . import migrations
        with db.get_connection() as conn:
            conn.execute("SELECT 1")
            schema_version = migrations.current_version(conn)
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
    the indexer."""
    _json_ok(handler, db.stats())


@router.get("/api/status.json")
def status_json(handler) -> None:
    """The status the app publishes for the outside world: the last check of
    every URL it watches."""
    from .indexers import live_urls
    rows = live_urls.latest()
    # Find max checked_at
    checked_at = max((int(r.get("checked_at") or 0) for r in rows), default=0)
    handler._send(200, json.dumps({"rows": rows, "checked_at": checked_at}, default=str).encode(), "application/json",
                   headers={"Cache-Control": "no-cache, must-revalidate", "Access-Control-Allow-Origin": "*"})


@router.get("/status")
def status_page(handler) -> None:
    """The status page (HTML): the same thing, for a human."""
    path = STATIC_DIR / "status.html"
    if not path.exists():
        handler._send(404, b"status page not found", "text/plain"); return
    body = path.read_bytes()
    handler._send(200, body, "text/html", headers={"Cache-Control": "no-cache, must-revalidate"})
