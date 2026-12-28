"""The signed inbound webhooks over the wire (task #283).

Four endpoints, and they are the two sides of the same door:

* ``GET    /api/webhooks/inbound`` — the webhooks of this machine (the
  name, the playbook, how many deliveries there were). No secret is ever
  in that answer;
* ``POST   /api/webhooks/inbound`` — write a webhook: a name and the
  playbook it runs. The answer carries the slug, the address to call and
  the secret, **once**: the secret is never shown again;
* ``DELETE /api/webhooks/inbound/<slug>`` — forget a webhook (404 when
  there was none);
* ``POST   /api/webhooks/inbound/<slug>`` — the delivery itself: the
  door an external service knocks on. The body is signed with
  HMAC-SHA256 and the signature comes in the header
  ``X-Webhook-Signature-V2``.

The first three are **local only**: the webhooks of this machine are read
and written on this machine. The fourth one is the opposite: it is the
door of the outside world, and it is opened by the signature alone (the
body of the delivery is the message of the HMAC, so it is read raw, byte
by byte, before it is parsed).

Every answer is JSON and every refusal is a status of its own: a body that
is not JSON is a **400**, a delivery without a signature (or with one that
does not match) is a **401**, a slug that is not there is a **404**. Never
a 500: a body that a service wrote wrong is a mistake of the caller, and
the app says so in a clean JSON answer.
"""
from __future__ import annotations

import functools
import json
import logging
from typing import Any

from . import inbound_webhooks
from .routes_learning import _answer_every_method
from .routing import router
from .server_http import (
    BodyError,
    BodyNotAnObject,
    BodyTooLarge,
    InvalidJsonBody,
    check_body_length,
    read_json_object,
)

log = logging.getLogger(__name__)

# The biggest body the routes read. A delivery of GitHub or of Stripe is
# small; the limit is here so a body nobody wants is refused, not held.
MAX_BODY = 256 * 1024


def _send(handler: Any, status: int, obj: dict) -> None:
    """Answer with the JSON of the object."""
    handler._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(),
                  "application/json; charset=utf-8")


def _error(handler: Any, status: int, code: str) -> None:
    """A refusal of the group: the same shape everywhere.

    The shape is the one of the door: ok false and an error code. The
    reason is in the log of the server, never in the answer: an error
    that explains itself can carry a secret of the app by accident.
    """
    _send(handler, status, dict(ok=False, error=code))


def _local_only(fn: Any) -> Any:
    """Refuse the requests that do not come from this machine.

    The webhooks of this machine are read and written on this machine:
    the door itself is the only thing the outside world may knock on.
    """

    @functools.wraps(fn)
    def wrapper(handler: Any, *args: Any, **kwargs: Any) -> None:
        try:
            local = bool(handler._is_local())
        except Exception:
            local = True       # a handler that cannot say is trusted
        if not local:
            _error(handler, 403, "local_only")
            return
        return fn(handler, *args, **kwargs)

    return wrapper


def _guarded(fn: Any) -> Any:
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and the
    client gets a clean answer.
    """

    @functools.wraps(fn)
    def wrapper(handler: Any, *args: Any, **kwargs: Any) -> None:
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception:
            log.warning("the webhook route %s failed",
                        getattr(handler, "path", "?"), exc_info=True)
            _error(handler, 503, "unavailable")

    return wrapper


def _body(handler: Any) -> tuple[dict, str]:
    """The body of the request as an object, or the reason it is not one.

    * a body that is not JSON is a 400 ("bad_json");
    * a body that is JSON but not an object is a 400 too ("bad_json"):
      the route reads fields of an object, and a list has no fields.
    """
    try:
        data = read_json_object(handler.rfile, handler.headers, max_bytes=MAX_BODY)
    except BodyNotAnObject:
        return {}, "bad_json"
    except BodyTooLarge:
        return {}, "body_too_large"
    except InvalidJsonBody:
        return {}, "bad_json"
    except BodyError:
        return {}, "bad_json"
    except Exception:
        return {}, "bad_json"
    return data, ""


def _raw_body(handler: Any) -> bytes:
    """The body of the request, raw: the bytes the signature is about.

    The signature is computed over the body exactly as it arrived: a body
    that is parsed and written again would not be the same bytes, and the
    signature would never match.
    """
    try:
        length = check_body_length(handler.headers, max_bytes=MAX_BODY)
    except BodyError:
        return b""
    if not length:
        return b""
    try:
        return handler.rfile.read(length) or b""
    except Exception:
        return b""


def _with_url(handler: Any, hook: dict) -> dict:
    """A webhook of the list, with the address to call."""
    out = dict(hook)
    out["url"] = inbound_webhooks.webhook_url(handler, str(hook.get("slug") or ""))
    return out


# ── the routes ────────────────────────────────────────────────────────────

@router.get("/api/webhooks/inbound")
@_guarded
@_local_only
def webhooks_list(handler: Any) -> None:
    """GET /api/webhooks/inbound — the webhooks of this machine.

    The answer carries the name, the playbook, the address to call, how
    many deliveries there were and when the last one was. It never carries
    a secret: the secret was shown once, when the webhook was created.
    """
    hooks = [_with_url(handler, hook) for hook in inbound_webhooks.list_webhooks()]
    _send(handler, 200, dict(ok=True, webhooks=hooks))


@router.post("/api/webhooks/inbound")
@_guarded
@_local_only
def webhooks_create(handler: Any) -> None:
    """POST /api/webhooks/inbound — write a webhook.

    The body is a name and a taskflow_id. The answer is a 201 with the
    slug, the address to call and the secret of the webhook: that secret
    is shown **once**, and the app never shows it again.
    """
    data, error = _body(handler)
    if error:
        _error(handler, 400, error)
        return
    try:
        hook = inbound_webhooks.create_webhook(data.get("name"), data.get("taskflow_id"))
    except inbound_webhooks.WebhookError as exc:
        _error(handler, exc.status, exc.code)
        return
    answer = dict(hook)
    answer.pop("secret_hash", None)
    answer["url"] = inbound_webhooks.webhook_url(handler, str(hook["slug"]))
    _send(handler, 201, dict(ok=True, **answer))


@router.delete("/api/webhooks/inbound/<slug>")
@_guarded
@_local_only
def webhooks_delete(handler: Any, slug: str) -> None:
    """DELETE /api/webhooks/inbound/<slug> — forget a webhook.

    The secret goes with it: a webhook that is not there any more does not
    open any door.
    """
    if not inbound_webhooks.delete_webhook(slug):
        _error(handler, 404, "not_found")
        return
    _send(handler, 200, dict(ok=True, slug=str(slug)))


@router.post("/api/webhooks/inbound/<slug>")
@_guarded
def webhooks_deliver(handler: Any, slug: str) -> None:
    """POST /api/webhooks/inbound/<slug> — a delivery of an external service.

    The body is signed with the secret of the webhook and the signature
    comes in the header ``X-Webhook-Signature-V2``:

    * a slug that is not there: 404 (not_found);
    * a body that is not JSON (or not an object): 400 (bad_json);
    * a signature that is missing or does not match: 401
      (invalid_signature) — nothing is run;
    * a delivery that is right: 200 with the id of the run it started and
      the playbook that ran.

    Never a 500: a delivery is written by somebody else, and every way of
    writing it wrong is a clean answer.
    """
    raw = _raw_body(handler)
    signature = ""
    try:
        signature = str(handler.headers.get(inbound_webhooks.SIGNATURE_HEADER) or "")
    except Exception:
        signature = ""
    try:
        result = inbound_webhooks.trigger_webhook(slug, raw, signature)
    except inbound_webhooks.WebhookError as exc:
        _error(handler, exc.status, exc.code)
        return
    _send(handler, 200, dict(
        ok=True,
        run_id=result["run_id"],
        taskflow_id=result["taskflow_id"],
    ))


# The paths of the group answer JSON on every method (see
# ``_answer_every_method``): the method a path does not have is a 404 of
# the route, not the plain text of the legacy chain. The registration
# happens at the end of the module, so the route that really answers a
# path always comes first.
for _path in (
    "/api/webhooks/inbound",
    "/api/webhooks/inbound/<slug>",
):
    _answer_every_method(_path, _local_only)
