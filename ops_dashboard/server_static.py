"""Static assets of the dashboard: the MIME types, the safe paths and the
security headers of the files the server serves.

Why: the server (``ops_dashboard/server.py``) answers with the files of the
web folder and writes the security headers on every answer. Those three
things — the type of a file, the place a request is allowed to read, and the
headers that go with every answer — are rules, not plumbing: they say what
the browser may do with what the server sends. Rules that live in the middle
of a long request router are rules nobody reads twice, so they live here,
alone, and the server calls them.

The module is pure: it imports nothing from the package, so it can be
imported from anywhere (the server, the routes, the tests) without a cycle.

What it holds:

* :data:`STATIC_DIR` — the folder of the web assets.
* :data:`STATIC_PAGES` — the paths of the dashboard that are a file of that
  folder, and the file that answers them.
* :func:`content_type_for` — the Content-Type of a file.
* :func:`resolve_static_path` and :func:`static_file_for` — the file a
  request path may read, and the refusal of the paths that climb out of the
  folder (``../``).
* :data:`SECURITY_HEADERS` and :func:`send_security_headers` — the headers
  every answer of the server carries.
* :data:`LEGACY_PAGE_CSP` — the policy of the pages that still use inline
  code.
"""
from __future__ import annotations

import mimetypes
from collections.abc import Callable
from pathlib import Path

# The folder of the web assets (html, js, css, the translations). It sits next
# to this file, so it travels with the package (and with the frozen app: the
# spec bundles ops_dashboard/web).
STATIC_DIR: Path = Path(__file__).resolve().parent / "web"

# The pages that are a file of the web directory, served as they are: the
# path the browser asks for -> the file that answers it.
# "/settings" is the same page as "/setup": the nav calls that group
# "Settings", so the name people type has to work too.
STATIC_PAGES: dict[str, str] = {
    "/ai": "ai.html",
    "/runs": "runs.html",
    "/setup": "setup.html",
    "/settings": "setup.html",
    "/brain": "brain.html",
    "/servers": "servers.html",
    "/credentials": "credentials.html",
}

# The Content-Type of the assets of the dashboard, written down here so the
# answer is the same on every machine: the mime database of the system is not
# (a .js is "application/javascript" in the browsers of today and
# "text/javascript" on some systems, and the page must not depend on that).
# What this table does not know is asked to the standard library; what that
# does not know either is an opaque binary.
DEFAULT_CONTENT_TYPE = "application/octet-stream"

CONTENT_TYPES: dict[str, str] = {
    ".css": "text/css; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".gif": "image/gif",
    ".htm": "text/html; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".xml": "application/xml; charset=utf-8",
}

# The security headers of every answer of the server (audit 2026-07-16).
# They are written down once, so every answer carries the same ones:
# - X-Content-Type-Options: nosniff prevents MIME-type sniffing attacks.
# - X-Frame-Options: DENY prevents clickjacking via iframes.
# - Referrer-Policy: no-referrer stops the Referer header leaking paths
#   (which often contain tokens or project slugs) to third-party assets.
SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}

# Content-Security-Policy of the dashboard pages that are not on the strict policy
# yet. The desktop window loads the UI from this server (http://localhost:7777),
# so `app.security.csp` in tauri.conf.json does NOT apply to it (Tauri only adds
# that policy to the assets it serves itself, i.e. the loading page): this
# header is the policy that governs the real UI. See docs/CSP.md.
#
# script-src has no 'unsafe-inline': no page of the dashboard has an inline
# <script> block or an on*= handler any more (the scripts are files of their
# own and the handlers are listeners, see tests/test_csp_static.py and
# tests/test_i18n_and_csp_global.py).
#
# 'unsafe-inline' stays in style-src ONLY because these pages still have
# <style> blocks and style= attributes (tests/test_csp_static.py counts them
# and fails if a page gets more). The settings page (/setup) ships no inline
# code of its own, but it stays here: its folder picker calls the Tauri IPC
# (window.__TAURI_INTERNALS__.invoke), and the strict policy allows no ipc: in
# connect-src. Nothing
# else is open: no external origins, no eval, no frames, no plugins. `ipc:` and
# `http://ipc.localhost` are the Tauri IPC transports used by the in-app
# browser tab bar (window.__TAURI_INTERNALS__.invoke).
LEGACY_PAGE_CSP: str = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "media-src 'self' blob:",
    "font-src 'self'",
    "connect-src 'self' ipc: http://ipc.localhost",
    "manifest-src 'self'",
    "frame-src 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))


def content_type_for(path: str | Path) -> str:
    """The Content-Type of a static asset.

    The table of the module answers first, so the answer does not depend on
    the mime database of the machine. What the table does not know is asked
    to the standard library; what that does not know either is an opaque
    binary, which the browser downloads instead of running.
    """
    name = str(path).split("?", 1)[0].split("#", 1)[0]
    suffix = Path(name).suffix.lower()
    known = CONTENT_TYPES.get(suffix)
    if known:
        return known
    guessed, _encoding = mimetypes.guess_type(name)
    if guessed:
        return guessed
    return DEFAULT_CONTENT_TYPE


def _parts_of(rel: str) -> list[str] | None:
    """The pieces of a path inside the static folder, or None when it is not one.

    None is the refusal: the path climbs out of the folder (".."), it names a
    drive ("C:") or it is empty. The pieces are the ones that stay inside;
    the empty ones ("", ".") are dropped.
    """
    cleaned = str(rel).split("?", 1)[0].split("#", 1)[0].strip()
    if not cleaned:
        return None
    parts: list[str] = []
    for part in cleaned.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        if ":" in part:
            # A drive ("C:") or an alternate data stream: not a path of the
            # folder, and on Windows it would leave it.
            return None
        parts.append(part)
    return parts or None


def is_safe_relative_path(rel: str) -> bool:
    """True when the path stays inside the static folder.

    A path that climbs out of it ("../"), that names a drive ("C:") or that
    is empty is not a path of the folder: it is a path of the machine.
    """
    return _parts_of(rel) is not None


def resolve_static_path(rel: str, base: Path | None = None) -> Path | None:
    """The file of the static folder the path points to, or None.

    None is the refusal: the path climbs out of the folder ("../"), it names
    a drive, or it lands outside of it (a symlink of the folder that points
    out). A leading "/" is the root of the folder, the way the paths of the
    requests are written.
    """
    root = (base if base is not None else STATIC_DIR).resolve()
    parts = _parts_of(rel)
    if not parts:
        return None
    target = (root / Path(*parts)).resolve()
    if not target.is_relative_to(root):
        return None
    return target


def static_file_for(rel: str, base: Path | None = None) -> Path | None:
    """The existing file of the static folder the path points to, or None.

    None means the same as in :func:`resolve_static_path` (the path is not
    allowed) and also that there is no file there: the server answers 404 to
    both.
    """
    target = resolve_static_path(rel, base)
    if target is None or not target.is_file():
        return None
    return target


def static_page_for(path: str) -> str | None:
    """The file of the folder that answers a path of the dashboard, or None."""
    return STATIC_PAGES.get(path)


def security_headers() -> dict[str, str]:
    """The security headers of every answer of the server (a copy of them)."""
    return dict(SECURITY_HEADERS)


def send_security_headers(send_header: Callable[[str, str], None]) -> None:
    """Write the security headers with the writer of the answer.

    The writer is the one of the handler (handler.send_header), so the
    headers go out exactly like the other ones of the answer.
    """
    for name, value in SECURITY_HEADERS.items():
        send_header(name, value)
