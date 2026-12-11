"""The JSON of the requests and of the answers of the dashboard.

The server speaks JSON with everything: it reads the body of a request,
it writes the answer of a route, and it refuses the requests it cannot
use. Those rules live in ``ops_dashboard/server_http.py`` now, and this
file is their guard: a body that is not JSON is refused (and never
guessed), a body that is too big is refused before it is read, and every
refusal of the server has the same shape.

    pytest tests/test_server_http.py -v
"""
from __future__ import annotations

import json

import pytest

from ops_dashboard import server_http


class _Body:
    """The stream of a request, as the server reads the body of it."""

    def __init__(self, body: bytes) -> None:
        self._body = body
        self.read_bytes = 0

    def read(self, size: int) -> bytes:
        chunk = self._body[:size]
        self.read_bytes += len(chunk)
        return chunk


# ── the body of a request ──────────────────────────────────────────────────

def test_a_valid_body_is_the_json_it_holds():
    body = json.dumps({"name": "alpha", "count": 2}).encode()
    assert server_http.parse_json_body(body) == {"name": "alpha", "count": 2}


def test_a_body_that_is_not_json_is_refused():
    with pytest.raises(server_http.InvalidJsonBody):
        server_http.parse_json_body(b"{not-valid-json")
    # The callers of the module catch ValueError: a body that cannot be
    # read is a bad value of the request, not a failure of the program.
    assert issubclass(server_http.InvalidJsonBody, ValueError)
    assert issubclass(server_http.BodyTooLarge, server_http.BodyError)


def test_a_body_that_is_not_utf8_is_refused():
    with pytest.raises(server_http.InvalidJsonBody):
        server_http.parse_json_body(b"\xff\xfe{}")


def test_an_empty_body_is_an_empty_object():
    assert server_http.parse_json_body(b"") == {}
    assert server_http.parse_json_body(b"   ") == {}


def test_a_body_bigger_than_the_limit_is_refused():
    body = json.dumps({"text": "x" * 100}).encode()
    with pytest.raises(server_http.BodyTooLarge):
        server_http.parse_json_body(body, max_bytes=10)
    # A body of the size of the limit is read: the limit is a limit.
    body = json.dumps({"text": "x" * 10}).encode()
    assert server_http.parse_json_body(body, max_bytes=len(body)) == {"text": "x" * 10}


def test_the_body_of_a_request_is_read_from_its_stream():
    body = json.dumps({"ok": True}).encode()
    stream = _Body(body)
    assert server_http.read_json_body(stream, {"Content-Length": str(len(body))}) == {"ok": True}
    assert stream.read_bytes == len(body)
    # A request without a body has no body: nothing is read.
    stream = _Body(b"")
    assert server_http.read_json_body(stream, {}) == {}
    assert stream.read_bytes == 0


def test_a_body_that_is_too_big_is_not_read_at_all():
    body = json.dumps({"text": "x" * 100}).encode()
    stream = _Body(body)
    with pytest.raises(server_http.BodyTooLarge):
        server_http.read_json_body(stream, {"Content-Length": str(len(body))}, max_bytes=10)
    assert stream.read_bytes == 0


def test_the_length_of_a_body_that_is_not_a_number_is_zero():
    assert server_http.body_length({"Content-Length": "not-a-number"}) == 0
    assert server_http.body_length({"Content-Length": "-1"}) == 0
    assert server_http.body_length({}) == 0
    assert server_http.body_length({"Content-Length": "12"}) == 12


# ── the guard of the request layer (task #159) ─────────────────────────────

def test_a_body_that_is_json_but_not_an_object_is_refused():
    """The shape of a body is the rule of the wire format, not of a route.

    A body that is a list, a string, a number or null is refused here, in
    the request layer, so that every route answers 400 without knowing
    anything about it.
    """
    for raw in (b"[1, 2]", b'"northwind"', b"5", b"null", b"true"):
        with pytest.raises(server_http.BodyNotAnObject) as exc:
            server_http.parse_json_object(raw)
        assert "JSON object" in str(exc.value)
    # An object (and an empty body, which is an empty object) goes through.
    assert server_http.parse_json_object(b'{"name": "alpha"}') == {"name": "alpha"}
    assert server_http.parse_json_object(b"") == {}
    # A body that is not JSON at all is refused the way it always was.
    with pytest.raises(server_http.InvalidJsonBody):
        server_http.parse_json_object(b"{not-valid-json")


def test_the_body_of_a_request_is_read_as_an_object():
    """The same rule, on the body of a request."""
    body = json.dumps({"ok": True}).encode()
    stream = _Body(body)
    assert server_http.read_json_object(stream, {"Content-Length": str(len(body))}) == {"ok": True}
    assert stream.read_bytes == len(body)
    # A body that is not an object is refused before a route reads it.
    body = b"[1, 2]"
    stream = _Body(body)
    with pytest.raises(server_http.BodyNotAnObject):
        server_http.read_json_object(stream, {"Content-Length": str(len(body))})
    # A request without a body has no body: nothing is read, nothing refused.
    stream = _Body(b"")
    assert server_http.read_json_object(stream, {}) == {}
    assert stream.read_bytes == 0


def test_the_refusal_of_a_body_that_is_not_an_object_is_a_bad_request():
    """It is a bad request, and it is not a failure of the program."""
    assert issubclass(server_http.BodyNotAnObject, server_http.BodyError)
    assert issubclass(server_http.BodyNotAnObject, ValueError)
    assert server_http.BodyNotAnObject("body must be a JSON object").code == "bad_body"


# ── the answers of the server ──────────────────────────────────────────────

def test_the_json_of_an_answer_is_readable():
    text = server_http.dump_json({"name": "alpha"})
    assert "\n" in text
    assert json.loads(text) == {"name": "alpha"}
    assert "Córdoba" in server_http.dump_json({"city": "Córdoba"})

    class _Thing:
        def __str__(self) -> str:
            return "a thing"

    # A value the JSON does not know is written as its text.
    assert json.loads(server_http.dump_json({"thing": _Thing()})) == {"thing": "a thing"}
    # The bytes of an answer are compact: they travel to the browser.
    assert server_http.json_bytes({"a": 1, "b": 2}) == b'{"a":1,"b":2}'


# ── the refusals of the server ─────────────────────────────────────────────

def test_a_refusal_always_has_the_same_shape():
    body = server_http.error_body("not found")
    assert json.loads(body) == {"error": "not found"}
    # A refusal that carries more carries it next to the error.
    body = server_http.error_body("not found", code="missing")
    assert json.loads(body) == {"error": "not found", "code": "missing"}


def test_the_body_of_a_500_never_carries_the_text_of_the_exception():
    body = server_http.internal_error_body("0a1b2c")
    assert json.loads(body) == {"error": "internal server error", "id": "0a1b2c"}
    assert "Traceback" not in body.decode("utf-8")


def test_the_server_uses_the_rules_of_the_module():
    from ops_dashboard import server

    assert server._json({"a": 1}) == server_http.dump_json({"a": 1})
    assert server.error_body("not found") == server_http.error_body("not found")


# ── the query of a request ─────────────────────────────────────────────────

def test_the_path_and_the_query_of_a_request():
    path, query = server_http.split_target("/api/tasks?limit=10&project=alpha")
    assert path == "/api/tasks"
    assert query == {"limit": ["10"], "project": ["alpha"]}
    assert server_http.query_of("/api/tasks?limit=10") == {"limit": ["10"]}
    assert server_http.query_of("/api/tasks") == {}
    assert server_http.path_of("/api/tasks?limit=10") == "/api/tasks"


def test_the_value_of_a_parameter_of_the_query():
    query = server_http.query_of("/api/tasks?status=open&sync=1")
    assert server_http.query_value(query, "status") == "open"
    assert server_http.query_value(query, "missing") is None
    assert server_http.query_value(query, "missing", "open") == "open"
    # The flag of a parameter is a yes or a no.
    assert server_http.query_bool(query, "sync") is True
    assert server_http.query_bool(query, "missing") is False
    assert server_http.query_bool(query, "missing", True) is True


def test_the_number_of_a_parameter_of_the_query():
    query = server_http.query_of("/api/tasks?limit=10")
    assert server_http.query_int(query, "limit", 50) == 10
    assert server_http.query_int(query, "missing", 50) == 50
    with pytest.raises(ValueError):
        server_http.query_int(server_http.query_of("/api/tasks?limit=many"), "limit", 50)
