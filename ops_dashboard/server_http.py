"""The JSON of the requests and of the answers of the dashboard.

Why: the server (``ops_dashboard/server.py``) speaks JSON with everything.
It reads the body of a request, it writes the answer of a route, and it
refuses the requests it cannot use. Those three things — how a body is
read, how an answer is written, what a refusal looks like — are rules of
the wire format, and rules of the wire format belong in one place. When
they live in the middle of a long request router, every route writes its
own version of them, and the versions drift: one route answers with the
error field and the next one leaks the text of the exception.

The module is pure: it imports nothing from the package, so it can be
imported from anywhere (the server, the routes, the tests) without a
cycle.

What it holds:

* :func:`dump_json` and :func:`json_bytes` — the JSON of an answer.
* :func:`error_payload`, :func:`error_body` and :func:`internal_error_body`
  — the refusal of the server: always the same shape, and never the text
  of an exception (it may carry paths, SQL or secrets).
* :func:`parse_json_body` and :func:`read_json_body` — the JSON of a body,
  and the refusals of a body that is not JSON or that is too big.
* :func:`check_body_length` and :func:`body_length` — the length a request
  promises, and the refusals of a length that is not one.
* :func:`split_target`, :func:`path_of` and :func:`query_of` — the path and
  the query of a request.
* :func:`query_value`, :func:`query_int` and :func:`query_bool` — the value
  of a parameter of the query.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlparse

__all__ = [
    "BODY_LIMIT_BY_PATH",
    "BodyError",
    "BodyTooLarge",
    "InvalidContentLength",
    "InvalidJsonBody",
    "JSON_CONTENT_TYPE",
    "MAX_BODY_BYTES",
    "MAX_CLIP_BODY",
    "TRUE_VALUES",
    "body_length",
    "check_body_length",
    "dump_json",
    "error_body",
    "error_payload",
    "internal_error_body",
    "json_bytes",
    "parse_json_body",
    "parse_query",
    "path_of",
    "query_bool",
    "query_int",
    "query_of",
    "query_value",
    "read_json_body",
    "split_target",
]

# The Content-Type of every answer of the server that carries JSON.
JSON_CONTENT_TYPE = "application/json"

# The largest body the server reads when the caller does not say otherwise.
MAX_BODY_BYTES = 1024 * 1024

# A clip of a page is the HTML of the page: it is bigger than a JSON body,
# and the endpoint that takes it says how big a clip it takes. The limit
# lives here so that the guard of the server and the route that answers
# agree on it (the route used to promise 4 MiB while the server refused at
# 1 MiB, so its own answer was dead code).
MAX_CLIP_BODY = 4 * 1024 * 1024

# The guard lets a little more than the endpoint accepts, so that the
# endpoint is the one that answers ("bad_size") and not the guard: the
# guard only promises not to hold what nobody wants.
MAX_CLIP_BODY_GUARD = MAX_CLIP_BODY + 64 * 1024

# The paths whose body may be bigger than the body of the others.
BODY_LIMIT_BY_PATH = {"/api/web/clip": MAX_CLIP_BODY_GUARD}

# The values of a flag of the query that mean "yes". The others mean "no".
TRUE_VALUES = ("1", "true", "yes")


class BodyError(ValueError):
    """A body the server cannot use.

    It is a :class:`ValueError` because it says the same thing as the
    other bad values of a request: the caller sent something the server
    cannot read.
    """

    # The short name of the refusal, for the answers that carry a code.
    code = "bad_body"


class InvalidJsonBody(BodyError):
    """The body is not JSON (or not the UTF-8 of a JSON)."""

    code = "invalid_json"


class BodyTooLarge(BodyError):
    """The body is bigger than the caller allows."""

    code = "body_too_large"


class InvalidContentLength(BodyError):
    """The ``Content-Length`` of the request is not a number of bytes.

    A header that says "abc" (or "-1") is a broken promise: the server
    cannot know how many bytes to read, so it reads nothing and says so.
    """

    code = "invalid_content_length"


def dump_json(obj: Any) -> str:
    """The JSON of an answer, as text.

    Readable (indented) because a person reads it when something goes
    wrong, and with the accents as they are because the answers of the
    dashboard are read by people. The values the JSON does not know (a
    date, a path) are written as their text: an answer that cannot be
    written is an answer nobody gets.
    """
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def json_bytes(obj: Any) -> bytes:
    """The JSON of an answer, as bytes (compact, ready to be sent)."""
    return json.dumps(obj, ensure_ascii=False, default=str,
                      separators=(",", ":")).encode()


def error_payload(message: str, **extra: Any) -> dict:
    """The body of a refusal: the error field, plus what it carries.

    The extra fields go next to the error (a code, an id): the shape of
    the refusal is the same everywhere, so the UI can read it the same
    way everywhere.
    """
    payload: dict = {"error": message}
    payload.update(extra)
    return payload


def error_body(message: str, **extra: Any) -> bytes:
    """The bytes of a refusal: the JSON of :func:`error_payload`."""
    return json_bytes(error_payload(message, **extra))


def internal_error_body(error_id: str) -> bytes:
    """The body of a 500: the code of the failure, never its text.

    The text of an exception may carry a path, a line of SQL or a secret,
    so it stays in the log of the server. The client gets the id of the
    failure, which is the same id the log carries.
    """
    return json_bytes({"error": "internal server error", "id": error_id})


def check_body_length(
    headers: Mapping[str, str],
    *,
    max_bytes: int | None = None,
) -> int:
    """The number of bytes the body of a request promises, checked.

    Two refusals, both said out loud:

    * a ``Content-Length`` that is not a number of bytes (or that is
      negative) is a broken header: the caller promised a body the
      server cannot read, so the server reads nothing and refuses the
      request (:class:`InvalidContentLength`);
    * a body bigger than ``max_bytes`` is a body the server does not
      want to hold (:class:`BodyTooLarge`).

    Nothing is read here, on purpose: a request that promises a
    hundred megabytes and sends nothing must not keep a thread of the
    server waiting forever. The server refuses before it waits.
    """
    raw = headers.get("Content-Length")
    if raw is None:
        return 0
    text = str(raw).strip()
    # Only digits: "-1" and "+5" are not lengths, and a length written
    # in another script is not one either.
    if not text.isascii() or not text.isdigit():
        raise InvalidContentLength("Content-Length is not a number of bytes")
    length = int(text)
    if max_bytes is not None and length > max_bytes:
        raise BodyTooLarge(f"body must be <= {max_bytes} bytes")
    return length


def body_length(headers: Mapping[str, str]) -> int:
    """The number of bytes the body of a request has.

    A missing (or unreadable) ``Content-Length`` is a body of nothing:
    the request is answered as if it had no body, instead of failing with
    a traceback in the middle of the router. A length that is not a
    number is not a length either, so it is read the same way.

    It is the lenient version of :func:`check_body_length`: it never
    refuses, it only says how many bytes there are (none, when the
    header is broken).
    """
    try:
        return check_body_length(headers)
    except InvalidContentLength:
        return 0


def parse_json_body(raw: bytes | str, *, max_bytes: int | None = None) -> Any:
    """The JSON of a body, as the value it holds.

    An empty body is an empty object (a request without a body is a
    request with nothing to say), and every other refusal is said out
    loud: :class:`InvalidJsonBody` for a body that is not JSON, and
    :class:`BodyTooLarge` for a body bigger than ``max_bytes``.
    """
    data = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
    if max_bytes is not None and len(data) > max_bytes:
        raise BodyTooLarge(f"body must be <= {max_bytes} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidJsonBody("body is not valid UTF-8") from exc
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except ValueError as exc:
        raise InvalidJsonBody("body is not valid JSON") from exc


def read_json_body(
    stream: Any,
    headers: Mapping[str, str],
    *,
    max_bytes: int | None = None,
) -> Any:
    """The JSON of the body of a request, read from the stream of it.

    The length of the body comes from the headers of the request (that is
    what the client promised to send), and the body is read once. A broken
    ``Content-Length`` is a refusal of its own, and a body bigger than
    ``max_bytes`` is refused before it is read: the server does not hold a
    body it is going to refuse.
    """
    length = check_body_length(headers, max_bytes=max_bytes)
    raw = stream.read(length) if length else b""
    return parse_json_body(raw, max_bytes=max_bytes)


def split_target(target: str) -> tuple[str, dict[str, list[str]]]:
    """The path of a request and its query.

    The path is what the router matches; the query is the dictionary of
    the parameters (a parameter may be there more than once, so every
    value is a list).
    """
    parsed = urlparse(target)
    return parsed.path, parse_qs(parsed.query)


def path_of(target: str) -> str:
    """The path of a request, without its query."""
    return urlparse(target).path


def query_of(target: str) -> dict[str, list[str]]:
    """The query of a request, as the dictionary of its parameters."""
    return parse_qs(urlparse(target).query)


# The alias of the same thing, for the callers that think of the query as
# a thing that is parsed.
parse_query = query_of


def query_value(
    query: Mapping[str, list[str]],
    name: str,
    default: Any = None,
) -> Any:
    """The value of a parameter of the query, or the default one.

    The first value wins when the parameter is there more than once: the
    router asks for one value, and a request that repeats it is a
    request that repeats the same thing.
    """
    values = query.get(name)
    if not values:
        return default
    return values[0]


def query_int(
    query: Mapping[str, list[str]],
    name: str,
    default: int = 0,
) -> int:
    """The value of a parameter of the query, as a number.

    A parameter that is not a number is a refusal of the caller (a
    :class:`ValueError`, as the code that reads it did before): the
    server does not guess what "many" means.
    """
    raw = query_value(query, name)
    if raw is None:
        return default
    return int(str(raw).strip())


def query_bool(
    query: Mapping[str, list[str]],
    name: str,
    default: bool = False,
) -> bool:
    """The value of a flag of the query: ``?flag=1`` is yes, ``?flag=0`` is not."""
    raw = query_value(query, name)
    if raw is None:
        return default
    return str(raw).strip().lower() in TRUE_VALUES
