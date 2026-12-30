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
* :func:`parse_json_object` and :func:`read_json_object` — the JSON of a
  body as an object, and the refusal of a body that is JSON but not an
  object (a list, a string, a number, null): the guard of the request
  layer, the one that says it once for every route.
* :class:`BodyReplay` — the body of a request, read once by the guard and
  given back to the routes that read it.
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
from email.message import Message
from typing import Any
from urllib.parse import parse_qs, urlparse

# The headers of a request. The server hands over ``self.headers`` (the
# message of the stdlib) and the tests hand over a plain mapping: both
# are read the same way here, with one ``get`` of the Content-Length, so
# both are accepted (task #296).
Headers = Mapping[str, str] | Message

__all__ = [
    "BODY_LIMIT_BY_PATH",
    "BODY_READ_TIMEOUT",
    "BodyError",
    "BodyNotAnObject",
    "BodyReplay",
    "BodyTooLarge",
    "Headers",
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
    "parse_json_object",
    "parse_query",
    "path_of",
    "query_bool",
    "query_int",
    "query_of",
    "query_value",
    "read_json_body",
    "read_json_object",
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

# The paths whose body may be bigger than the body of the others.
#
# The limit of a path is the limit of the endpoint that answers it: the
# guard reads the body (it has to know what it is before a route runs), so
# it refuses the body that the endpoint would refuse, and it refuses it
# before reading it: a body that does not fit must not be waited for.
BODY_LIMIT_BY_PATH = {"/api/web/clip": MAX_CLIP_BODY}

# The deadline of the read of a body, in seconds. A caller that promises
# bytes it never sends must not keep a thread of the server busy for ever:
# the read of the body has a deadline, and a body that does not arrive in
# time is a bad request, said out loud.
BODY_READ_TIMEOUT = 30.0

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


class BodyNotAnObject(BodyError):
    """The body is JSON, but it is not an object.

    The routes read the body as an object: a field of it, a key of it. A
    body that is a list, a string, a number or null is not a body they can
    use, and it is the rule of the wire format (not a rule of a route) to
    refuse it: a bad request, said out loud, before any route runs.

    It is the family of the 500s of 8 December 2026: eight of the nineteen
    errors the server logged were a body that was not an object, read as
    one by a route that had no way of saying "this is not a body I can
    use". The rule is here, once, so that the next route that reads a
    body cannot reopen the family.
    """

    code = "bad_body"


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
    headers: Headers,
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


def body_length(headers: Headers) -> int:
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
    headers: Headers,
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


def parse_json_object(raw: bytes | str, *, max_bytes: int | None = None) -> dict:
    """The JSON of a body, as an object.

    A body that is JSON but not an object (a list, a string, a number,
    null) is refused with :class:`BodyNotAnObject`: it is the rule of the
    wire format, so it lives here and not in a route.

    A body that is not JSON at all is refused with
    :class:`InvalidJsonBody`, as :func:`parse_json_body` does.
    """
    data = parse_json_body(raw, max_bytes=max_bytes)
    if not isinstance(data, dict):
        raise BodyNotAnObject("body must be a JSON object")
    return data


def read_json_object(
    stream: Any,
    headers: Headers,
    *,
    max_bytes: int | None = None,
) -> dict:
    """The JSON of the body of a request, as an object.

    The same rule as :func:`parse_json_object`, on the body of a request:
    a body that is not an object is a refusal (:class:`BodyNotAnObject`),
    never a value a route has to guess.
    """
    length = check_body_length(headers, max_bytes=max_bytes)
    raw = stream.read(length) if length else b""
    return parse_json_object(raw, max_bytes=max_bytes)


class BodyReplay:
    """The body of a request, read once and given back to the routes.

    The guard of the request layer reads the body of a request to know
    what it is (a JSON object or not). The routes read it again, the way
    they always did: the bytes are kept here and given to the reader that
    asks for them.

    The bytes of the body are all that is left of the request: the server
    speaks HTTP/1.0 and answers one request per connection, so nothing
    else follows them.
    """

    def __init__(self, body: bytes, stream: Any = None) -> None:
        self._body = body
        self._pos = 0
        self._stream = stream

    def read(self, size: int = -1) -> bytes:
        """The bytes of the body that are left, up to ``size`` of them."""
        if size is None or size < 0:
            size = len(self._body) - self._pos
        chunk = self._body[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk

    def readline(self, size: int = -1) -> bytes:
        """The next line of the body (a JSON body is one line)."""
        rest = self._body[self._pos:]
        cut = rest.find(b"\n")
        line = rest if cut < 0 else rest[:cut + 1]
        if size is not None and size >= 0:
            line = line[:size]
        self._pos += len(line)
        return line

    def readinto(self, buffer: Any) -> int:
        """The bytes of the body that are left, into ``buffer``."""
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return False

    def close(self) -> None:
        """Close the stream of the request (the body was all of it)."""
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.close()
            except Exception:  # pragma: no cover - the socket is going away
                pass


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
