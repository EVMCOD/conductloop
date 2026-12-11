"""The refusal of the platform, and the endpoints that carry it.

Windows has no OS sandbox, so the code of the agent sessions is turned off
there (``ops_dashboard/platform_caps.py``): the route that creates a code
session answers a clean 409 ``platform_unsupported`` before it looks at the
body of the request. The answer of the product is right — it says what is
wrong — so the tests that expect a 4xx of their own list accept that answer
where the platform gives it, and only there.

Nothing changes on macOS and Linux: the platform can run the code there, and
the routes answer what they always answered.
"""
from __future__ import annotations

from ops_dashboard import platform_caps

# The endpoints behind the gate: the ones that create a code session.
CODE_SESSION_ENDPOINTS = (("POST", "/api/sessions"),)

REFUSAL_STATUS = 409
REFUSAL_ERROR = platform_caps.PLATFORM_UNSUPPORTED


def refused() -> bool:
    """True where the platform cannot run the code of the agent sessions."""
    return not platform_caps.code_sessions_supported()


def refuses(method: str, path: str) -> bool:
    """True when this endpoint answers the refusal of the platform."""
    return refused() and (method.upper(), path) in CODE_SESSION_ENDPOINTS


def expected_codes(method: str, path: str, codes: tuple[int, ...]) -> tuple[int, ...]:
    """The statuses this endpoint may answer with on this platform.

    The refusal of the platform is a 4xx of the same family as the ones the
    test lists, so it belongs to the list where the platform gives it.
    """
    if refuses(method, path):
        return tuple(sorted({*codes, REFUSAL_STATUS}))
    return codes
