"""Signed inbound webhooks: the door an external service knocks on (task #283).

A TaskFlow starts with a click today. A **webhook** is the same TaskFlow
started by somebody else: GitHub pushes, Stripe charges, Linear issues and
Zapier zaps all send an HTTP POST to an address of this app, and the
playbook runs.

The address is public and the app is on a laptop, so the door needs a key.
The key is an **HMAC-SHA256 signature** of the body of the delivery, sent in
the header ``X-Webhook-Signature-V2`` (the header of Hermes Agent 1.0):

    signature = hex(hmac_sha256(secret, raw_body))

The header may carry the algorithm in front of it (``sha256=<hex>``) and
may carry more than one signature (Stripe sends one per version of its
scheme); a delivery is accepted when one of them matches. The comparison is
``hmac.compare_digest``: the time it takes must not say how much of the
signature was right, or an attacker can guess the rest of it byte by byte.

The **secret** is shown to the person once, when the webhook is created,
and never again: the list of the webhooks carries no secret, and no error
message ever carries one either. What the database holds is the SHA-256 of
the secret (``secret_hash``) and a reference to it (``secret_ref``); the
secret itself lives in the store of secrets of the app (the keychain of the
machine, or the 0600 file of the fallback), never in the database.

Every refusal of this module is a :class:`WebhookError`: it carries the code
and the status the route answers with, so a delivery that is not signed
right is a clean answer (401) and never a 500 of the server.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets as _random
import sqlite3
import time
from typing import Any

from . import db, secrets_store, taskflows

# The header the signature comes in (Hermes Agent 1.0).
SIGNATURE_HEADER = "X-Webhook-Signature-V2"

# The algorithms a signature may name in front of the hex digest.
SIGNATURE_ALGORITHMS = ("sha256", "hmac-sha256", "v2")

# What every secret of the app starts with, so a secret that leaks into a
# log is recognised as one.
SECRET_PREFIX = "whsec_"

# How long the name of a webhook may be.
MAX_NAME = 120

# The biggest delivery the module reads.
MAX_BODY = 512 * 1024

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")


class WebhookError(ValueError):
    """A webhook the app cannot do. Carries the code and the status."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ── the table ───────────────────────────────────────────────────────────────

def ensure_schema(conn: sqlite3.Connection) -> None:
    """The table of the webhooks, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS inbound_webhooks ("
        "  slug TEXT PRIMARY KEY,"
        "  name TEXT NOT NULL,"
        "  taskflow_id TEXT NOT NULL,"
        "  secret_hash TEXT NOT NULL,"
        "  secret_ref TEXT,"
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  hit_count INTEGER NOT NULL DEFAULT 0,"
        "  last_hit_at INTEGER,"
        "  created_at INTEGER NOT NULL)")


# ── the secret ──────────────────────────────────────────────────────────────

def secret_ref_for(slug: str) -> str:
    """Where the secret of a webhook lives (in the store of secrets)."""
    return "conductloop.webhook.inbound." + str(slug)


def hash_secret(secret: str) -> str:
    """The SHA-256 of a secret: what the database holds instead of it."""
    return hashlib.sha256(str(secret).encode("utf-8")).hexdigest()


def _store_secret(ref: str, secret: str) -> None:
    """Write the secret in the store of secrets of the app."""
    secrets_store.set_secret(ref, secret)


def _load_secret(ref: str | None) -> str | None:
    """Read the secret of a webhook back, or None when it is not there."""
    if not ref:
        return None
    try:
        return secrets_store.get_secret(str(ref))
    except Exception:
        return None


def _forget_secret(ref: str | None) -> None:
    """Forget the secret of a webhook that is gone for good."""
    if not ref:
        return
    try:
        secrets_store.delete_secret(str(ref))
    except Exception:
        pass


# ── the signature ───────────────────────────────────────────────────────────

def sign(secret: str | bytes, raw_body: bytes | str) -> str:
    """The signature of a body: the hex of the HMAC-SHA256 of it.

    This is what the other side computes too (GitHub, Stripe, Zapier): the
    secret is the key, the raw body is the message, and the hex digest is
    the answer.

    The secret is text or bytes: a caller that reads it from the keychain
    gets bytes, and one that reads it from the settings gets text. Both
    are the same key.
    """
    key = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret or b"")
    data = raw_body.encode("utf-8") if isinstance(raw_body, str) else bytes(raw_body or b"")
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def verify_signature(secret: str | bytes | None, raw_body: bytes | str,
                     signature_header: str | None) -> bool:
    """Is this signature the one of this body?

    The header may be ``sha256=<hex>`` or the bare ``<hex>``, and it may
    carry more than one signature separated by commas (Stripe sends one per
    version of its scheme): the delivery is accepted when one of them is
    the signature of the body.

    The comparison is ``hmac.compare_digest``, which does not stop at the
    first different byte: the time it takes must not say how much of the
    signature was right, or an attacker can guess the rest of it.
    """
    if not secret:
        return False
    header = str(signature_header or "").strip()
    if not header:
        return False
    try:
        expected = sign(secret, raw_body)
    except (TypeError, ValueError):
        return False
    for part in header.split(","):
        candidate = part.strip()
        if not candidate:
            continue
        if "=" in candidate:
            algorithm, _, value = candidate.partition("=")
            if algorithm.strip().lower() not in SIGNATURE_ALGORITHMS:
                continue
            candidate = value.strip()
        candidate = candidate.strip().lower()
        # A digest of SHA-256 is 64 hex characters: anything else is not a
        # signature, and comparing it would only leak how long it is.
        if len(candidate) != 64:
            continue
        try:
            bytes.fromhex(candidate)
        except ValueError:
            continue
        if hmac.compare_digest(expected, candidate):
            return True
    return False


# ── the webhooks ────────────────────────────────────────────────────────────

def _valid_name(name: Any) -> str:
    """The name of a webhook, as the app writes it."""
    if name is None:
        raise WebhookError("name_required", "name is required")
    if not isinstance(name, str):
        raise WebhookError("bad_request", "name must be text")
    label = name.strip()
    if not label:
        raise WebhookError("name_required", "name is required")
    if len(label) > MAX_NAME:
        raise WebhookError("bad_request", "name is too long")
    return label


def _valid_taskflow(taskflow_id: Any) -> taskflows.TaskFlow:
    """The playbook a webhook runs: it has to be one of the library."""
    if taskflow_id is None:
        raise WebhookError("taskflow_id_required", "taskflow_id is required")
    if not isinstance(taskflow_id, str):
        raise WebhookError("bad_request", "taskflow_id must be text")
    template = taskflows.get_taskflow(taskflow_id.strip())
    if template is None:
        raise WebhookError("not_found", "there is no taskflow with that id", 404)
    return template


def _slug_base(name: str) -> str:
    """The name of a webhook, as a slug: the address of the door."""
    text = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower()).strip("-")
    return text[:40].strip("-") or "webhook"


def _unique_slug(conn: sqlite3.Connection, base: str) -> str:
    """A slug nobody else is using."""
    for _ in range(20):
        slug = f"{base}-{_random.token_hex(3)}"
        if not _SLUG_RE.match(slug):
            continue
        row = conn.execute(
            "SELECT 1 FROM inbound_webhooks WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            return slug
    raise WebhookError("storage_error", "the webhook could not be named", 503)


def create_webhook(name: Any, taskflow_id: Any, *, secret: str | None = None) -> dict:
    """Write a webhook and give it back with its secret.

    The secret is the one-time answer of this call: the person copies it
    into the service that will call the door, and the app never shows it
    again (the list of the webhooks carries no secret, and no error message
    does either).

    The database holds the hash of the secret and a reference to it; the
    secret itself goes to the store of secrets of the app.
    """
    label = _valid_name(name)
    template = _valid_taskflow(taskflow_id)
    if secret is None:
        secret = SECRET_PREFIX + _random.token_hex(32)
    elif not isinstance(secret, str) or not secret.strip():
        raise WebhookError("bad_request", "the secret must be text")

    with db.db() as conn:
        ensure_schema(conn)
        slug = _unique_slug(conn, _slug_base(label))

    ref = secret_ref_for(slug)
    try:
        _store_secret(ref, secret)
    except Exception as exc:
        raise WebhookError("storage_error",
                           "the secret of the webhook could not be stored", 503) from exc

    now = int(time.time())
    try:
        with db.db() as conn:
            ensure_schema(conn)
            conn.execute(
                "INSERT INTO inbound_webhooks (slug, name, taskflow_id, "
                "secret_hash, secret_ref, enabled, hit_count, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, ?)",
                (slug, label, template.id, hash_secret(secret), ref, now))
    except sqlite3.Error as exc:
        _forget_secret(ref)
        raise WebhookError("storage_error", "the webhook could not be written", 503) from exc

    return dict(
        slug=slug,
        name=label,
        taskflow_id=template.id,
        secret=secret,
        created_at=now,
    )


def _row(slug: Any) -> sqlite3.Row | None:
    """The row of a webhook, secret included (for the server only)."""
    key = str(slug or "").strip()
    if not key:
        return None
    try:
        with db.db() as conn:
            ensure_schema(conn)
            return conn.execute(
                "SELECT slug, name, taskflow_id, secret_hash, secret_ref, "
                "enabled, hit_count, last_hit_at, created_at "
                "FROM inbound_webhooks WHERE slug = ?", (key,)).fetchone()
    except sqlite3.Error:
        return None


def _public(row: sqlite3.Row) -> dict:
    """A webhook as the API sends it: without the secret, ever."""
    return dict(
        slug=str(row["slug"] or ""),
        name=str(row["name"] or ""),
        taskflow_id=str(row["taskflow_id"] or ""),
        enabled=bool(row["enabled"]),
        hit_count=int(row["hit_count"] or 0),
        last_hit_at=int(row["last_hit_at"]) if row["last_hit_at"] else None,
        created_at=int(row["created_at"] or 0),
    )


def get_webhook(slug: Any) -> dict | None:
    """The webhook with that slug, without its secret, or None."""
    row = _row(slug)
    return _public(row) if row is not None else None


def list_webhooks() -> list[dict]:
    """The webhooks of this machine, the newest first.

    No secret is in here: the list is what the page shows, and the page
    must never be able to read a secret back.
    """
    try:
        with db.db() as conn:
            ensure_schema(conn)
            rows = conn.execute(
                "SELECT slug, name, taskflow_id, secret_hash, secret_ref, "
                "enabled, hit_count, last_hit_at, created_at "
                "FROM inbound_webhooks ORDER BY created_at DESC, slug").fetchall()
    except sqlite3.Error:
        return []
    return [_public(row) for row in rows]


def delete_webhook(slug: Any) -> bool:
    """Forget a webhook and its secret. False when there was none."""
    key = str(slug or "").strip()
    if not key:
        return False
    ref = None
    try:
        with db.db() as conn:
            ensure_schema(conn)
            row = conn.execute(
                "SELECT secret_ref FROM inbound_webhooks WHERE slug = ?",
                (key,)).fetchone()
            if row is None:
                return False
            ref = row["secret_ref"]
            conn.execute("DELETE FROM inbound_webhooks WHERE slug = ?", (key,))
    except sqlite3.Error:
        return False
    _forget_secret(ref)
    return True


# ── the delivery ────────────────────────────────────────────────────────────

def _parse_payload(raw_body: bytes | str) -> dict:
    """The JSON of a delivery, or a refusal of its own.

    A body that is not JSON is a 400, and a body that is JSON but not an
    object is a 400 too: the delivery of a service is an object, and a
    list has no fields to read.
    """
    data = raw_body.encode("utf-8") if isinstance(raw_body, str) else bytes(raw_body or b"")
    if not data.strip():
        return {}
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WebhookError("bad_json", "the body of the delivery is not JSON", 400) from exc
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise WebhookError("bad_json", "the body of the delivery is not JSON", 400) from exc
    if not isinstance(payload, dict):
        raise WebhookError("bad_json", "the body of the delivery is not an object", 400)
    return payload


def _note_of(payload: Any) -> str:
    """The note of the run, when the delivery carries one."""
    if not isinstance(payload, dict):
        return ""
    for key in ("note", "message", "comment"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[: taskflows.MAX_NOTE]
    return ""


def record_hit(slug: str) -> None:
    """Count one delivery of a webhook, and say when it was."""
    try:
        with db.db() as conn:
            ensure_schema(conn)
            conn.execute(
                "UPDATE inbound_webhooks SET hit_count = hit_count + 1, "
                "last_hit_at = ? WHERE slug = ?", (int(time.time()), str(slug)))
    except sqlite3.Error:
        pass


def trigger_webhook(slug: Any, raw_body: bytes | str,
                    signature_header: str | None) -> dict:
    """A delivery arrives: check it, and run the playbook of the webhook.

    The order of the checks is the order of the trust:

    * the slug is not there: 404, there is no door with that name;
    * the body is not JSON (or not an object): 400, the delivery said
      nothing the app can read;
    * the signature is missing or is not the one of this body: 401, the
      delivery did not prove anything, and nothing is run;
    * the playbook of the webhook is not there any more: 404.

    And then the run is written, the delivery is counted, and the answer
    carries the id of the run.
    """
    row = _row(slug)
    if row is None:
        raise WebhookError("not_found", "there is no webhook with that slug", 404)
    if not int(row["enabled"] or 0):
        raise WebhookError("disabled", "this webhook is not enabled", 403)

    payload = _parse_payload(raw_body)

    secret = _load_secret(row["secret_ref"])
    if not secret or not verify_signature(secret, raw_body, signature_header):
        raise WebhookError("invalid_signature",
                           "the signature of the delivery does not match", 401)

    template = taskflows.get_taskflow(str(row["taskflow_id"] or ""))
    if template is None:
        raise WebhookError("not_found",
                           "the playbook of this webhook is not there", 404)

    try:
        run = taskflows.create_run(template, custom_note=_note_of(payload))
    except taskflows.TaskFlowError as exc:
        # The safety policy of the machine does not let the agents work
        # (task #287): the delivery is refused with the reason.
        raise WebhookError(exc.code, exc.message, exc.status) from None
    record_hit(str(row["slug"]))
    return dict(
        run_id=int(run["run_id"]),
        taskflow_id=template.id,
        status=str(run["status"]),
        steps=list(run["steps"]),
    )


# ── the address of the door ─────────────────────────────────────────────────

def webhook_path(slug: str) -> str:
    """The path a service calls to reach a webhook."""
    return "/api/webhooks/inbound/" + str(slug)


def webhook_url(handler: Any, slug: str) -> str:
    """The address of a webhook, as the person that made it sees it.

    The host of the request is the one the person used to reach the app
    (localhost, or the name of the machine on the network), so the address
    that is copied is the one that works.
    """
    host = ""
    try:
        host = str(handler.headers.get("Host") or "").strip()
    except Exception:
        host = ""
    if not host or "/" in host or " " in host:
        host = "localhost:7777"
    return "http://" + host + webhook_path(slug)
