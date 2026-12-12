"""The media routes over the wire (task #133).

Two families of routes live in ``ops_dashboard/routes_media.py``, on the
shared route registry: ``/api/media/*`` — the images, the videos, the
speech, the narration and the library of what has been generated — and
``/api/voice/*``, the voice notes (the transcription of a recording).

Every route of the group is asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry: the good ones, the
empty ones, the broken ones (a body that is not JSON, a body that is not an
object, a number where a number does not belong) and the ids that are not
there. Every answer must be a status of its own (200, 400, 404), never a
500 with the traceback of the server: the media page asks these answers on
every visit, and the media spends real credits.

The engine of these tests is a fake that stays on this machine: no
provider, no key, no network and no credit are ever spent here. The people
in the fixtures are fictional on purpose (``alex``, ``northwind``): no name
of the team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from fake_home import fake_home

from ops_dashboard import media

# The routes of the module, as they are registered on the shared registry.
MEDIA_ROUTES = (
    ("GET", "/media"), ("GET", "/api/media/status"), ("GET", "/api/media/providers"),
    ("POST", "/api/media/providers/<key>"), ("DELETE", "/api/media/providers/<key>"),
    ("POST", "/api/media/image"), ("GET", "/api/media/presets"),
    ("POST", "/api/media/vary"), ("POST", "/api/media/video"),
    ("POST", "/api/media/animate"), ("GET", "/api/media/video/<job_id>"),
    ("POST", "/api/media/speech"), ("POST", "/api/media/assemble"),
    ("POST", "/api/media/voiceover"), ("GET", "/api/media/assets"),
    ("GET", "/api/media/file/<asset_id>"), ("DELETE", "/api/media/assets/<asset_id>"),
    ("GET", "/api/voice/available"), ("GET", "/api/voice/notes"),
    ("POST", "/api/voice/transcribe"),
    # The transcription answers for a GET too: the old chain answered it for
    # any method, and a GET must not start answering 404.
    ("GET", "/api/voice/transcribe"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"
NORTHWIND = "northwind"        # the names that are not there


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _body(payload) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(payload).encode()


def _library_file(name: str) -> str:
    """A file inside the media library of the test."""
    path = media.media_dir(NORTHWIND) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\nnorthwind")
    return str(path)


class _Engine(media.MediaEngine):
    """An engine that accepts everything and stays on this machine."""

    name = "fake"

    def available(self) -> bool:
        return True

    def generate_image(self, prompt, **kw):
        return media.MediaResult(ok=True, kind="image", path=_library_file("alex.png"))

    def submit_video(self, prompt, **kw):
        return media.MediaResult(ok=True, kind="video", task_id="task-northwind",
                                 status="queued", meta={"model": kw.get("model")})

    def poll_video(self, task_id, **kw):
        return media.MediaResult(ok=True, kind="video", task_id=task_id,
                                 status="succeeded", path=_library_file("clip.mp4"))

    def synthesize_speech(self, text, **kw):
        return media.MediaResult(ok=True, kind="audio", path=_library_file("voice.mp3"))


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own media library and its own secrets. The keychain of the
    machine that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard import voice
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "media.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    fake_home(monkeypatch, tmp_path / "home")
    (tmp_path / "home").mkdir()
    # The engine of the test: it accepts everything and spends nothing.
    monkeypatch.setattr(media, "_ENGINE", _Engine())
    # The transcription engine is off unless a test asks for it: the answer
    # of a machine without faster-whisper must not depend on the machine that
    # runs the tests.
    monkeypatch.setattr(voice, "is_available", lambda: False)
    servers: list[ThreadingHTTPServer] = []

    def start() -> str:
        class Handler(DashboardHandler):
            def log_message(self, *args):
                pass

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


def _add_asset(kind: str = "image", prompt: str = "an orb") -> int:
    """An asset of the library, with its file on disk."""
    from ops_dashboard import db_media

    return db_media.add_asset(kind=kind, prompt=prompt, project_key=NORTHWIND,
                              path=_library_file("alex.png"), status="ready")


# ── the group is registered, and it is this machine's own ─────────────────

def test_the_media_routes_are_registered():
    """The group lives on the shared registry."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in MEDIA_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_page_and_the_reads_of_the_engine(server):
    """The workbench, the status of the engine, the presets, the providers."""
    st, body, ctype = _req(server(), "/media")
    assert st == 200 and "html" in ctype and b"<html" in body.lower()
    st, body, ctype = _req(server(), "/api/media/status")
    assert st == 200 and "json" in ctype and json.loads(body)["available"] is True
    st, body, _ = _req(server(), "/api/media/presets")
    assert any(p["key"] == "app_icon" for p in json.loads(body)["presets"])
    st, body, _ = _req(server(), "/api/media/providers")
    assert json.loads(body)["providers"]


def test_the_media_is_not_reachable_from_another_machine(server):
    """The media spends real credits: only the pages of this Mac may call it."""
    st, _, _ = _req(server(), "/api/media/image", method="POST",
                    raw=_body({"prompt": "an orb"}), headers={"Host": "evil.example"})
    assert st in (403, 421)
    st, _, _ = _req(server(), "/api/media/assets", headers={"Host": "evil.example"})
    assert st in (403, 421)


# ── the generation, with the good bodies ──────────────────────────────────

def test_an_image_is_generated(server):
    st, body, _ = _req(server(), "/api/media/image", method="POST",
                       raw=_body({"prompt": "an orb", "project_key": NORTHWIND}))
    assert st == 200, body
    assert json.loads(body)["kind"] == "image"


def test_a_video_is_submitted_and_then_polled(server):
    """Video is asynchronous: the client gets a job id and polls it."""
    st, body, _ = _req(server(), "/api/media/video", method="POST",
                       raw=_body({"prompt": "a slow push-in"}))
    assert st == 200, body
    job_id = json.loads(body)["job_id"]
    st, body, _ = _req(server(), f"/api/media/video/{job_id}")
    assert st == 200, body
    assert json.loads(body)["job"]["status"] == "succeeded"


def test_the_speech_is_synthesized(server):
    st, body, _ = _req(server(), "/api/media/speech", method="POST",
                       raw=_body({"text": "the api is local-first"}))
    assert st == 200, body
    assert json.loads(body)["ok"] is True


def test_an_engine_that_fails_answers_502(server, monkeypatch):
    """The engine refused: the client is told, and nothing is charged twice."""
    def boom(self, prompt, **kw):
        raise media.MediaError("the account cannot pay for this model")

    monkeypatch.setattr(_Engine, "generate_image", boom)
    st, body, _ = _req(server(), "/api/media/image", method="POST",
                       raw=_body({"prompt": "an orb"}))
    assert st == 502
    assert json.loads(body)["error"] == "engine_error"


def test_a_variation_and_an_animation_of_an_asset(server):
    """The asset of the library is the reference of the new work."""
    asset_id = _add_asset()
    st, body, _ = _req(server(), "/api/media/vary", method="POST",
                       raw=_body({"asset_id": asset_id}))
    assert st == 200, body
    st, body, _ = _req(server(), "/api/media/animate", method="POST",
                       raw=_body({"asset_id": asset_id}))
    assert st == 200, body


# ── the library ───────────────────────────────────────────────────────────

def test_the_library_lists_the_assets_and_serves_the_files(server):
    asset_id = _add_asset()
    st, body, _ = _req(server(), "/api/media/assets")
    assert st == 200 and [r["id"] for r in json.loads(body)["rows"]] == [asset_id]
    st, body, ctype = _req(server(), f"/api/media/file/{asset_id}")
    assert st == 200 and ctype == "image/png" and body.startswith(b"\x89PNG")


def test_deleting_an_asset_takes_its_file_with_it(server):
    asset_id = _add_asset()
    st, body, _ = _req(server(), f"/api/media/assets/{asset_id}", method="DELETE")
    assert st == 200, body
    assert json.loads(body)["file_removed"] is True


# ── the voice notes ───────────────────────────────────────────────────────

def test_the_voice_engine_and_the_voice_notes_are_answered(server):
    from ops_dashboard import db as _db

    st, body, ctype = _req(server(), "/api/voice/available")
    assert st == 200 and "json" in ctype and "available" in json.loads(body)
    _db.add_voice_note(transcript="the api is local-first", project_key=NORTHWIND)
    st, body, _ = _req(server(), "/api/voice/notes")
    assert st == 200
    assert [r["transcript"] for r in json.loads(body)["rows"]] == ["the api is local-first"]
    # The body keeps the indented JSON of the old chain.
    assert body.startswith(b"{\n  ")


def test_the_transcription_without_the_engine_is_refused(server):
    """No faster-whisper: the answer says what to install."""
    st, body, _ = _req(server(), "/api/voice/transcribe", method="POST", raw=b"")
    assert st == 503
    assert json.loads(body)["error"] == "faster-whisper not installed"


def test_a_body_without_a_recording_is_refused(server, monkeypatch):
    """An empty body and a form without the audio part are both refused."""
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    st, body, _ = _req(server(), "/api/voice/transcribe", method="POST", raw=b"")
    assert st == 400 and json.loads(body)["error"] == "empty body"
    boundary = NORTHWIND
    raw = ("--" + boundary + "\r\n"
           'Content-Disposition: form-data; name="note"\r\n\r\n'
           "northwind\r\n--" + boundary + "--\r\n").encode()
    st, body, _ = _req(server(), "/api/voice/transcribe", method="POST", raw=raw,
                       headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    assert st == 400 and json.loads(body)["error"] == "no audio part"


def test_a_recording_is_transcribed(server, monkeypatch):
    """A recording of the browser, as multipart."""
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    monkeypatch.setattr(voice, "transcribe_bytes",
                        lambda audio_bytes, suffix=".webm", save_to_db=True: {
                            "id": 1, "transcript": "the api is local-first",
                            "language": "en", "duration_sec": 1.0,
                            "audio_path": "/tmp/" + ALEX + ".wav"})
    boundary = NORTHWIND
    raw = ("--" + boundary + "\r\n"
           'Content-Disposition: form-data; name="audio"; filename="alex.wav"\r\n'
           "Content-Type: audio/wav\r\n\r\n"
           "sound-bytes\r\n--" + boundary + "--\r\n").encode()
    st, body, _ = _req(server(), "/api/voice/transcribe", method="POST", raw=raw,
                       headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    assert st == 200, body
    assert json.loads(body)["transcript"] == "the api is local-first"


# ── the sweep: every route of the group, with every body ──────────────────

# Every route of the group with the bodies a request can carry: the good ones,
# the empty ones, the broken ones and the ids that are not there. The answer
# of each of them is a status of its own, never the traceback of the server.
SWEEP = (
    ("the page", "GET", "/media", None, 200, None),
    ("the status of the engine", "GET", "/api/media/status", None, 200, None),
    ("the presets", "GET", "/api/media/presets", None, 200, None),
    ("the providers", "GET", "/api/media/providers", None, 200, None),
    ("a provider that is not there", "POST", f"/api/media/providers/{NORTHWIND}", b"{}", 404, "not_found"),
    ("a provider with a priority that is not a number", "POST", "/api/media/providers/openai", b'{"priority": [1]}', 400, "bad_request"),
    ("a provider with a config that is not an object", "POST", "/api/media/providers/openai", b'{"config": "northwind"}', 400, "bad_request"),
    ("a provider that is switched off", "DELETE", "/api/media/providers/openai", None, 200, None),
    ("a provider that is not there to switch off", "DELETE", f"/api/media/providers/{NORTHWIND}", None, 404, "not_found"),
    ("the image without a prompt", "POST", "/api/media/image", b"{}", 400, "bad_request"),
    ("the image with a broken body", "POST", "/api/media/image", b"{not json", 400, "bad_request"),
    ("the image with a body that is not an object", "POST", "/api/media/image", b"[1, 2]", 400,
     "body must be a JSON object"),
    ("the image with a number that is not a number", "POST", "/api/media/image", b'{"prompt": "an orb", "n": [1]}', 400, "bad_request"),
    ("the image with a prompt and a preset", "POST", "/api/media/image", b'{"prompt": "an orb", "preset": "app_icon"}', 400, "bad_request"),
    ("the image with a preset that is not there", "POST", "/api/media/image", b'{"preset": "northwind", "subject": "an orb"}', 400, "bad_request"),
    ("the image with a keyframe that is not there", "POST", "/api/media/image", b'{"prompt": "an orb", "image_asset_id": 999999}', 400, "bad_request"),
    ("the variation without an asset", "POST", "/api/media/vary", b"{}", 400, "bad_request"),
    ("the variation of an asset that is not there", "POST", "/api/media/vary", b'{"asset_id": 999999}', 404, "not_found"),
    ("the video without a prompt", "POST", "/api/media/video", b"{}", 400, "bad_request"),
    ("the video with a duration that is not a number", "POST", "/api/media/video", b'{"prompt": "an orb", "duration": [6]}', 400, "bad_request"),
    ("the animation without an asset", "POST", "/api/media/animate", b"{}", 400, "bad_request"),
    ("the animation of an asset that is not there", "POST", "/api/media/animate", b'{"asset_id": 999999}', 404, "not_found"),
    ("a video job that is not a number", "GET", f"/api/media/video/{NORTHWIND}", None, 400, "bad_request"),
    ("a video job that is not there", "GET", "/api/media/video/999999", None, 404, "not_found"),
    ("a video job that is too big to be a row", "GET", "/api/media/video/99999999999999999999", None, 400, "bad_request"),
    ("the speech without a text", "POST", "/api/media/speech", b"{}", 400, "bad_request"),
    ("the assembly without clips", "POST", "/api/media/assemble", b"{}", 400, "bad_request"),
    ("the assembly with clips that are not a list", "POST", "/api/media/assemble", b'{"clips": "northwind"}', 400, "bad_request"),
    ("the narration without an asset", "POST", "/api/media/voiceover", b"{}", 400, "bad_request"),
    ("the narration of an asset that is not there", "POST", "/api/media/voiceover", b'{"asset_id": 999999}', 404, "not_found"),
    ("the assets", "GET", "/api/media/assets", None, 200, None),
    ("the assets with a limit that is not a number", "GET", "/api/media/assets?limit=northwind", None, 200, None),
    ("a file that is not a number", "GET", f"/api/media/file/{NORTHWIND}", None, 400, "bad_request"),
    ("a file that is not there", "GET", "/api/media/file/999999", None, 404, "not_found"),
    ("an asset to delete that is not a number", "DELETE", f"/api/media/assets/{NORTHWIND}", None, 400, "bad_request"),
    ("an asset to delete that is not there", "DELETE", "/api/media/assets/999999", None, 404, "not_found"),
    ("the voice engine", "GET", "/api/voice/available", None, 200, None),
    ("the voice notes", "GET", "/api/voice/notes", None, 200, None),
    ("the voice notes with a limit that is not a number", "GET", "/api/voice/notes?limit=northwind", None, 200, None),
    ("the transcription without the engine", "POST", "/api/voice/transcribe", b"", 503, "faster-whisper not installed"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP,
                         ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, label, method, path,
                                                            raw, status, error):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is a broken page of the
    media, and the media page asks for these answers on every visit."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    if path.startswith("/api/"):
        assert "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
        data = json.loads(text)
        assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
        if error is not None:
            assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:300]}"
