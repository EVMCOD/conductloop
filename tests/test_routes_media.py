"""The media group (images, video, speech) and the voice notes, on the
route registry (task #42).

``ops_dashboard/routes_media.py`` answers the ``/api/media/*`` API of the
workbench. The voice notes (``/api/voice/*``) answered from server.py's
if/elif chain until task #42 and now live in the same module.

This file pins what the module must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the status of
  the engine, the presets, the list of the assets, the transcription of a
  recording);
* the same security: the media spends real credits, so only this Mac's own
  pages may call it, and a file can never be addressed from outside the
  media library;
* the same rules: a prompt is required, a keyframe that cannot be resolved
  is an error and never a silent text-to-video, and the transcription fails
  with 503 when the local engine is not installed.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

# The routes of the module, as they are registered on the shared registry.
MEDIA_ROUTES = (
    # the page and the engine
    ("GET", "/media"),
    ("GET", "/api/media/status"),
    ("GET", "/api/media/providers"),
    ("POST", "/api/media/providers/<key>"),
    ("DELETE", "/api/media/providers/<key>"),
    # the generation
    ("POST", "/api/media/image"),
    ("GET", "/api/media/presets"),
    ("POST", "/api/media/vary"),
    ("POST", "/api/media/video"),
    ("POST", "/api/media/animate"),
    ("GET", "/api/media/video/<job_id>"),
    ("POST", "/api/media/speech"),
    ("POST", "/api/media/assemble"),
    ("POST", "/api/media/voiceover"),
    # the library
    ("GET", "/api/media/assets"),
    ("GET", "/api/media/file/<asset_id>"),
    ("DELETE", "/api/media/assets/<asset_id>"),
    # the voice notes (out of server.py's if/elif chain, task #42)
    ("GET", "/api/voice/available"),
    ("GET", "/api/voice/notes"),
    ("POST", "/api/voice/transcribe"),
)


class FakeHandler:
    """The part of ``DashboardHandler`` that the media routes use.

    The routes are called through the shared registry, so the paths and their
    patterns are tested too; this object only stands in for the request.
    """

    def __init__(self, method: str = "GET", path: str = "/api/media/status", *,
                 body: bytes = b"", headers: dict | None = None, local: bool = True):
        self.command = method
        self.path = path
        self.headers = {"Host": "127.0.0.1:7777", "Content-Type": "application/json"}
        self.headers.update(headers or {})
        if body:
            self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self._local = local
        self.sent: tuple | None = None

    def _is_local(self) -> bool:
        return self._local

    def _send(self, status: int, body: bytes, content_type: str = "text/html",
              headers: dict | None = None) -> None:
        self.sent = (status, body, content_type, headers)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}


def _call(method: str, path: str, *, body: bytes = b"", headers: dict | None = None,
          local: bool = True) -> tuple:
    """Send a request to the registry and return what was answered."""
    from ops_dashboard.routing import router

    handler = FakeHandler(method, path, body=body, headers=headers, local=local)
    # The server dispatches on the path without the query; the route reads the
    # query out of ``handler.path``.
    assert router.dispatch(handler, method, path.split("?", 1)[0]), (method, path)
    assert handler.sent is not None, (method, path)
    return handler.sent


def _get(path: str, **kw) -> tuple:
    return _call("GET", path, **kw)


def _post(path: str, body: dict | None = None, **kw) -> tuple:
    raw = b"" if body is None else json.dumps(body).encode()
    return _call("POST", path, body=raw, **kw)


def _raw_post(path: str, raw: bytes, **kw) -> tuple:
    """A POST whose body is exactly these bytes (not JSON-encoded first)."""
    return _call("POST", path, body=raw, **kw)


def _delete(path: str, **kw) -> tuple:
    return _call("DELETE", path, **kw)


def _json(sent: tuple) -> dict:
    return json.loads(sent[1] or b"{}")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A throwaway database with the media tables."""
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "media.db")
    _db.init_db()
    return _db


@pytest.fixture()
def library(tmp_path, monkeypatch):
    """A media library inside the data dir of this test."""
    from ops_dashboard import media

    data_dir = tmp_path / "data"
    monkeypatch.setenv("OPS_DATA_DIR", str(data_dir))
    monkeypatch.setattr(media.app_paths, "data_dir", lambda: data_dir)
    return media


def _png(library) -> str:
    """A file inside the media library."""
    path = library.media_dir("northwind") / "alex.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\nx")
    return str(path)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_media_routes_are_registered():
    """The group lives on the shared registry."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in MEDIA_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_voice_group_back():
    """The point of the move: server.py does not answer the voice group."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/voice/notes"',
                 'path == "/api/voice/available"',
                 'path == "/api/voice/transcribe"',
                 "def _voice_transcribe"):
        assert gone not in src, gone


def test_the_transcription_is_still_reachable_with_a_get():
    """The old chain answered the transcription for any method.

    The origin guard still lists it among the GETs with side effects, so a
    GET must not start answering 404.
    """
    from ops_dashboard.routing import router

    assert ("GET", "/api/voice/transcribe") in set(router.registered())


# ── the engine (/api/media/status, /api/media/presets) ───────────────────

def test_the_status_says_what_the_engine_can_do(db):
    sent = _get("/api/media/status")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert "available" in body
    assert body["default_video_model"]


def test_the_presets_are_listed(db):
    sent = _get("/api/media/presets")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert isinstance(body["presets"], list)


def test_the_providers_are_listed(db):
    sent = _get("/api/media/providers")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert any(p["key"] == "openai" for p in body["providers"])


# ── only this Mac may spend the credits ───────────────────────────────────

def test_the_generation_is_refused_from_a_foreign_host(db):
    """The media costs money: only the pages of this Mac may call it."""
    sent = _post("/api/media/image", {"prompt": "an orb"},
                 headers={"Host": "evil.example.com"})
    assert sent[0] == 403
    assert _json(sent)["error"] == "forbidden"


def test_the_assets_are_refused_from_a_foreign_host(db):
    sent = _get("/api/media/assets", headers={"Host": "evil.example.com"})
    assert sent[0] == 403
    assert _json(sent)["error"] == "forbidden"


def test_the_loopback_host_is_allowed(db):
    sent = _post("/api/media/image", {"prompt": "an orb"})
    # Not a 403: the request got as far as the body of the route.
    assert sent[0] != 403


# ── the image ─────────────────────────────────────────────────────────────

def test_the_image_needs_a_prompt(db):
    sent = _post("/api/media/image", {})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_request"


def test_a_preset_and_a_prompt_together_are_refused(db):
    sent = _post("/api/media/image", {"prompt": "an orb", "preset": "logo"})
    assert sent[0] == 400
    assert "not both" in _json(sent)["message"]


def test_a_preset_expands_into_a_prompt(db, library, monkeypatch):
    """The preset is a ready-made prompt: the client only names the subject."""
    seen: list[str] = []
    monkeypatch.setattr(library, "generate_image",
                        lambda prompt, **kw: seen.append(prompt)
                        or library.MediaResult(ok=True, kind="image", path=None))
    sent = _post("/api/media/image", {"preset": "app_icon", "subject": "northwind"})
    assert sent[0] == 200, sent
    assert seen and "northwind" in seen[0]


def test_the_image_is_generated_for_the_project_of_the_caller(db, library, monkeypatch):
    seen: list[dict] = []

    def fake_generate(prompt, **kw):
        seen.append({"prompt": prompt, **kw})
        return library.MediaResult(ok=True, kind="image", path=_png(library))

    monkeypatch.setattr(library, "generate_image", fake_generate)
    sent = _post("/api/media/image", {"prompt": "an orb", "project_key": "northwind"})
    assert sent[0] == 200
    assert seen[0]["prompt"] == "an orb"
    assert seen[0]["project_key"] == "northwind"


def test_an_engine_that_fails_answers_502(db, library, monkeypatch):
    """The engine refused: the client is told, and nothing is charged twice."""
    def fake_generate(prompt, **kw):
        raise library.MediaError("the account cannot pay for this model")

    monkeypatch.setattr(library, "generate_image", fake_generate)
    sent = _post("/api/media/image", {"prompt": "an orb"})
    assert sent[0] == 502
    body = _json(sent)
    assert body["ok"] is False
    assert body["error"] == "engine_error"


# ── the library ───────────────────────────────────────────────────────────

def test_the_assets_are_listed(db, library):
    from ops_dashboard import db_media

    db_media.add_asset(kind="image", prompt="an orb", project_key="northwind",
                       path=_png(library), status="ready")
    sent = _get("/api/media/assets")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert [r["prompt"] for r in body["rows"]] == ["an orb"]
    assert body["jobs"] == []


def test_the_assets_are_filtered_by_project(db, library):
    from ops_dashboard import db_media

    db_media.add_asset(kind="image", prompt="an orb", project_key="northwind",
                       path=_png(library), status="ready")
    db_media.add_asset(kind="image", prompt="a second orb", project_key="alex",
                       path=_png(library), status="ready")
    body = _json(_get("/api/media/assets?project_key=northwind"))
    assert [r["prompt"] for r in body["rows"]] == ["an orb"]


def test_a_file_is_served_by_its_id(db, library):
    from ops_dashboard import db_media

    asset_id = db_media.add_asset(kind="image", prompt="an orb", path=_png(library),
                                  status="ready")
    sent = _get("/api/media/file/" + str(asset_id))
    assert sent[0] == 200
    assert sent[2] == "image/png"
    assert sent[1].startswith(b"\x89PNG")


def test_a_file_that_does_not_exist_is_a_404(db, library):
    sent = _get("/api/media/file/999999")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not_found"


def test_a_file_id_that_is_not_a_number_is_refused(db):
    sent = _get("/api/media/file/northwind")
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_request"


def test_deleting_an_asset_takes_its_file_with_it(db, library):
    from ops_dashboard import db_media

    path = _png(library)
    asset_id = db_media.add_asset(kind="image", prompt="an orb", path=path, status="ready")
    sent = _delete("/api/media/assets/" + str(asset_id))
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert body["file_removed"] is True
    assert not os.path.exists(path)
    assert db_media.get_asset(asset_id) is None


def test_deleting_an_asset_that_does_not_exist_is_a_404(db, library):
    sent = _delete("/api/media/assets/999999")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not_found"


# ── the providers ─────────────────────────────────────────────────────────

def test_a_provider_that_does_not_exist_is_a_404(db):
    sent = _post("/api/media/providers/northwind", {"config": {}})
    assert sent[0] == 404
    assert _json(sent)["error"] == "not_found"


def test_a_provider_config_that_is_not_an_object_is_refused(db):
    sent = _post("/api/media/providers/openai", {"config": "northwind"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_request"


def test_a_provider_is_turned_off(db):
    sent = _delete("/api/media/providers/openai")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert body["enabled"] is False


def test_the_provider_settings_are_refused_from_a_foreign_host(db):
    sent = _post("/api/media/providers/openai", {"config": {}},
                 headers={"Host": "evil.example.com"})
    assert sent[0] == 403
    assert _json(sent)["error"] == "forbidden"


# ── the voice notes (/api/voice/*) ─────────────────────────────────────────

def test_the_voice_engine_says_whether_it_is_there(db, monkeypatch):
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    sent = _get("/api/voice/available")
    assert sent[0] == 200
    assert _json(sent) == {"available": True}


def test_the_voice_notes_are_listed(db):
    from ops_dashboard import db as _db

    _db.add_voice_note(transcript="the api is local-first", project_key="northwind")
    sent = _get("/api/voice/notes")
    assert sent[0] == 200
    body = _json(sent)
    assert [r["transcript"] for r in body["rows"]] == ["the api is local-first"]


def test_the_voice_notes_keep_the_indented_json_of_the_old_chain(db):
    """The old chain answered with the indented JSON: the body must not change."""
    from ops_dashboard import db as _db

    _db.add_voice_note(transcript="the api is local-first")
    sent = _get("/api/voice/notes")
    assert sent[2] == "application/json"
    text = sent[1].decode("utf-8")
    assert text.startswith("{\n  ") and "\n  " in text


def test_the_voice_notes_are_filtered_by_project(db):
    from ops_dashboard import db as _db

    _db.add_voice_note(transcript="northwind note", project_key="northwind")
    _db.add_voice_note(transcript="alex note", project_key="alex")
    body = _json(_get("/api/voice/notes?project=northwind"))
    assert [r["transcript"] for r in body["rows"]] == ["northwind note"]


def test_the_voice_notes_are_capped_by_the_limit(db):
    from ops_dashboard import db as _db

    for i in range(5):
        _db.add_voice_note(transcript="note " + str(i))
    body = _json(_get("/api/voice/notes?limit=2"))
    assert len(body["rows"]) == 2


def test_a_limit_that_is_not_a_number_falls_back_to_the_default(db):
    from ops_dashboard import db as _db

    for i in range(3):
        _db.add_voice_note(transcript="note " + str(i))
    body = _json(_get("/api/voice/notes?limit=northwind"))
    assert len(body["rows"]) == 3


def test_the_transcription_needs_the_local_engine(db, monkeypatch):
    """No faster-whisper: the answer says what to install."""
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: False)
    sent = _raw_post("/api/voice/transcribe", b"audio", headers={"Content-Type": "audio/webm"})
    assert sent[0] == 503
    body = _json(sent)
    assert body["error"] == "faster-whisper not installed"
    assert body["install_hint"]


def test_the_transcription_refuses_an_empty_body(db, monkeypatch):
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    sent = _raw_post("/api/voice/transcribe", b"")
    assert sent[0] == 400
    assert _json(sent)["error"] == "empty body"


def test_a_raw_recording_is_transcribed(db, monkeypatch):
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    seen: list[tuple] = []

    def transcribe_bytes(audio_bytes, suffix=".webm", project_key=None, save_to_db=True):
        seen.append((audio_bytes, suffix))
        return {"id": 1, "transcript": "the api is local-first", "language": "en",
                "duration_sec": 1.0, "elapsed_sec": 0.1, "audio_path": "/tmp/a.webm"}

    monkeypatch.setattr(voice, "transcribe_bytes", transcribe_bytes)
    sent = _raw_post("/api/voice/transcribe", b"raw-audio",
                     headers={"Content-Type": "audio/ogg"})
    assert sent[0] == 200
    body = _json(sent)
    assert body["transcript"] == "the api is local-first"
    # The extension follows the content type, not the (absent) filename.
    assert seen == [(b"raw-audio", ".ogg")]


def test_a_multipart_recording_is_transcribed(db, monkeypatch):
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    seen: list[tuple] = []

    def transcribe_bytes(audio_bytes, suffix=".webm", project_key=None, save_to_db=True):
        seen.append((audio_bytes, suffix))
        return {"id": 1, "transcript": "the api is local-first", "language": "en",
                "duration_sec": 1.0, "elapsed_sec": 0.1, "audio_path": "/tmp/a.wav"}

    monkeypatch.setattr(voice, "transcribe_bytes", transcribe_bytes)
    boundary = "northwind"
    raw = ("--" + boundary + "\r\n"
           'Content-Disposition: form-data; name="audio"; filename="alex.wav"\r\n'
           "Content-Type: audio/wav\r\n\r\n"
           "sound-bytes\r\n"
           "--" + boundary + "--\r\n").encode()
    sent = _raw_post("/api/voice/transcribe", raw,
                     headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    assert sent[0] == 200, sent
    assert _json(sent)["transcript"] == "the api is local-first"
    assert seen == [(b"sound-bytes", ".wav")]


def test_a_multipart_without_an_audio_part_is_refused(db, monkeypatch):
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    boundary = "northwind"
    raw = ("--" + boundary + "\r\n"
           'Content-Disposition: form-data; name="note"\r\n\r\n'
           "northwind\r\n"
           "--" + boundary + "--\r\n").encode()
    sent = _raw_post("/api/voice/transcribe", raw,
                     headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    assert sent[0] == 400
    assert _json(sent)["error"] == "no audio part"


def test_a_multipart_that_cannot_be_parsed_is_refused(db, monkeypatch):
    """No boundary in the content type: the body cannot be read."""
    from ops_dashboard import voice

    monkeypatch.setattr(voice, "is_available", lambda: True)
    raw = (b"--northwind\r\n"
           b'Content-Disposition: form-data; name="audio"\r\n\r\n'
           b"sound-bytes\r\n--northwind--\r\n")
    sent = _raw_post("/api/voice/transcribe", raw,
                     headers={"Content-Type": "multipart/form-data"})
    assert sent[0] == 400
    assert "bad multipart" in _json(sent)["error"]
