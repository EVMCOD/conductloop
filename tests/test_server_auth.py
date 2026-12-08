"""The trust of the local API: the loopback rule, the cookies and the CSRF token.

The rules live in ``ops_dashboard/server_auth.py`` now, and this file is their
guard: the addresses of the machine are local, a relayed request is not, a
write without a CSRF token is refused, and the server still says the same
thing as before the extraction.

    pytest tests/test_server_auth.py -v
"""
from __future__ import annotations

from types import SimpleNamespace

from ops_dashboard import origin_guard, server, server_auth


def _headers(*pairs):
    """The headers of a request, as the server reads them."""
    return dict(pairs)


def _handler(headers=None, peer=("127.0.0.1", 51234), command="POST"):
    """The handler of a request, without a socket behind it."""
    request = SimpleNamespace(
        headers=dict(headers or {}),
        client_address=peer,
        command=command,
    )
    # The fake is at the machine: it is a loopback request.
    request._is_local = lambda: True
    return request


def test_the_addresses_of_the_machine_are_local_and_the_others_are_not():
    for address in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"):
        assert server_auth.is_local_request((address, 51234))
    for address in ("10.0.0.5", "192.168.1.10", "203.0.113.7", "8.8.8.8"):
        assert not server_auth.is_local_request((address, 51234))
    # A request without a peer is not local either.
    assert server_auth.peer_address(None) == ""
    assert not server_auth.is_local_request(None)
    assert not server_auth.is_local_request(())


def test_the_peer_is_read_from_the_socket_only():
    # A header cannot change the peer: anybody on the network can send any
    # header it likes, so the peer is the socket and nothing else.
    assert server_auth.peer_is_loopback(("127.0.0.1", 51234))
    assert not server_auth.peer_is_loopback(("10.0.0.5", 51234))
    # A relay forwards the request of somebody else: the socket may say
    # loopback, the request is not local.
    assert not server_auth.is_local_request(("127.0.0.1", 51234), forwarded_for="10.0.0.5")
    assert not server_auth.is_local_request(("127.0.0.1", 51234), relay="1")
    # An empty header says nothing: the request is still local.
    assert server_auth.is_local_request(("127.0.0.1", 51234), forwarded_for="")


def test_the_credentials_of_the_request_are_read():
    header = "theme=dark; ops_session=abc123; other=1"
    assert server_auth.cookie_value(header, "ops_session") == "abc123"
    assert server_auth.cookie_value(header, "theme") == "dark"
    # A cookie that is not there gives the default.
    assert server_auth.cookie_value(header, "missing", "fallback") == "fallback"
    # A cookie that is there but empty is empty, not the default.
    assert server_auth.cookie_value("ops_session=; x=1", "ops_session", "fallback") == ""
    # "ops_csrf_extra" is not the cookie "ops_csrf".
    assert server_auth.cookie_value("ops_csrf_extra=1", "ops_csrf") == ""
    # The session token is a cookie of the header.
    assert server_auth.session_token("ops_session=abc123") == "abc123"
    assert server_auth.session_token("theme=dark; ops_session=abc123") == "abc123"
    assert server_auth.session_token("theme=dark") is None
    assert server_auth.session_token("") is None
    # The bearer token is a header of the request.
    assert server_auth.bearer_token("Bearer abc123") == "abc123"
    assert server_auth.bearer_token("Bearer  abc123 ") == "abc123"
    # An empty bearer is no bearer, and the scheme is exact.
    assert server_auth.bearer_token("Bearer ") is None
    assert server_auth.bearer_token("bearer abc123") is None
    assert server_auth.bearer_token("Basic abc123") is None


def test_a_read_needs_no_csrf_token_and_a_write_needs_one():
    for method in ("GET", "HEAD", "OPTIONS"):
        assert server_auth.csrf_valid(method)
    assert not server_auth.csrf_valid("POST")
    assert not server_auth.csrf_valid("PUT")
    assert not server_auth.csrf_valid("DELETE")
    # The cookie without the header is not enough, and the other way round.
    assert not server_auth.csrf_valid("POST", cookie_header="ops_csrf=abc")
    assert not server_auth.csrf_valid("POST", csrf_header="abc")


def test_a_write_with_the_same_token_twice_is_allowed():
    assert server_auth.csrf_valid("POST", cookie_header="ops_csrf=abc", csrf_header="abc")
    # Two different tokens are a forgery.
    assert not server_auth.csrf_valid("POST", cookie_header="ops_csrf=abc", csrf_header="xyz")
    # The API clients have no cookie to forge: a bearer token is enough.
    assert server_auth.csrf_valid("POST", authorization="Bearer abc123")


def test_the_token_must_belong_to_the_session():
    tokens = {}
    server_auth.issue_csrf_token("session-1", tokens)
    bound = tokens["session-1"]
    mine = "ops_session=session-1; ops_csrf=" + bound
    assert server_auth.csrf_valid("POST", cookie_header=mine, csrf_header=bound, tokens=tokens)
    # The token of another session is refused.
    other = "ops_session=session-2; ops_csrf=" + bound
    assert not server_auth.csrf_valid("POST", cookie_header=other, csrf_header=bound, tokens=tokens)
    # A session that never got a token is refused too.
    stranger = "ops_session=session-3; ops_csrf=" + bound
    assert not server_auth.csrf_valid("POST", cookie_header=stranger, csrf_header=bound, tokens=tokens)


def test_the_token_of_a_session_is_issued_and_forgotten():
    tokens = {}
    token = server_auth.issue_csrf_token("session-1", tokens)
    assert tokens["session-1"] == token
    assert len(token) >= 16
    server_auth.forget_csrf_token("session-1", tokens)
    assert "session-1" not in tokens
    # Forgetting a session that is not there is not a failure.
    server_auth.forget_csrf_token("session-1", tokens)


def test_a_foreign_origin_is_refused_and_its_write_has_no_token():
    handler = _handler(_headers(("Origin", "https://stranger.example")))
    # The allowlist of the app refuses the page of another origin, even from
    # this machine.
    assert origin_guard.rejection(handler) == "origin_not_allowed"
    # And the write it tries to make carries no CSRF token.
    assert not server_auth.csrf_valid("POST")


def test_the_server_uses_the_rules_of_the_module():
    handler = _handler()
    assert server.DashboardHandler._is_local(handler)
    assert server.DashboardHandler._peer_is_loopback(handler)
    remote = _handler(peer=("10.0.0.5", 51234))
    assert not server.DashboardHandler._is_local(remote)
    assert not server.DashboardHandler._peer_is_loopback(remote)
    # A relayed request is not local either.
    relayed = _handler(_headers(("X-Forwarded-For", "10.0.0.5")))
    assert not server.DashboardHandler._is_local(relayed)
    assert server.DashboardHandler._peer_is_loopback(relayed)


def test_the_server_reads_the_credentials_the_same_way():
    handler = _handler(_headers(("Cookie", "ops_session=abc123")))
    assert server.DashboardHandler._session_token(handler) == "abc123"
    assert server.DashboardHandler._get_cookie(handler, "ops_session") == "abc123"
    assert server.DashboardHandler._get_cookie(handler, "missing", "fallback") == "fallback"
    bearer = _handler(_headers(("Authorization", "Bearer abc123")))
    assert server.DashboardHandler._bearer_token(bearer) == "abc123"


def test_the_server_checks_the_csrf_token_the_same_way():
    token = server_auth.issue_csrf_token("session-1")
    header = "ops_session=session-1; ops_csrf=" + token
    handler = _handler(_headers(("Cookie", header), ("X-CSRF-Token", token)))
    assert server.DashboardHandler._check_csrf(handler)
    # Without the header the write is refused.
    bare = _handler(_headers(("Cookie", header)))
    assert not server.DashboardHandler._check_csrf(bare)
    server_auth.forget_csrf_token("session-1")
    # The server and the module share one store.
    assert server._CSRF_TOKENS is server_auth.CSRF_TOKENS
