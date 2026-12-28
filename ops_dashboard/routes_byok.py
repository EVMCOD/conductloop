"""BYOK key-storage routes (route registry; imported by routes_meta).

GET  /api/brain/keys/status   banner state (no key values, ever)
POST /api/brain/keys/migrate  {"consent": true[, "providers": [...]]}  LOCAL ONLY
POST /api/brain/keys/revert   {"consent": true[, "providers": [...]]}  LOCAL ONLY
POST /api/brain/keys/dismiss  user said "not now" to the migration prompt
"""
from __future__ import annotations

import functools
import json
import logging
import threading

from . import brain, byok_keys
from .routing import router

log = logging.getLogger(__name__)

_cfg_lock = threading.Lock()


def _send(handler, code: int, obj: dict) -> None:
    handler._send(code, json.dumps(obj).encode(), "application/json")


def _guarded(fn):
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and the
    client gets a clean answer: the banner of the keys is asked on every
    visit of the dashboard.
    """
    @functools.wraps(fn)
    def wrapper(handler, *args, **kwargs):
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception:
            log.warning("the route %s failed", getattr(handler, "path", "?"),
                        exc_info=True)
            _send(handler, 503, {"ok": False, "error": "unavailable"})
    return wrapper


def _local_only(handler) -> bool:
    if not handler._is_local():
        _send(handler, 403, {"ok": False, "error": "local only"})
        return False
    return True


def _providers(data: dict) -> list[str] | None:
    raw = data.get("providers")
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(p, str) for p in raw):
        raise ValueError("providers must be a list of provider names")
    return raw


@router.get("/api/brain/keys/status")
@_guarded
def keys_status(handler) -> None:
    _send(handler, 200, byok_keys.status(brain._load_config()))


def _consented_op(handler, op) -> None:
    if not _local_only(handler):
        return
    data = handler._read_json()
    if not isinstance(data, dict):
        _send(handler, 400, {"ok": False, "error": "body must be a JSON object"})
        return
    if data.get("consent") is not True:
        _send(handler, 400, {"ok": False, "error": "consent required"})
        return
    try:
        providers = _providers(data)
        with _cfg_lock:
            cfg = brain._load_config()
            result = op(cfg, consent=True, providers=providers)
            if result.get("moved") or result.get("restored"):
                brain._save_config(cfg)
            state = byok_keys.status(cfg)
    except ValueError as e:
        _send(handler, 400, {"ok": False, "error": str(e)})
        return
    _send(handler, 200, {**result, "status": state})


@router.post("/api/brain/keys/migrate")
@_guarded
def keys_migrate(handler) -> None:
    _consented_op(handler, byok_keys.migrate_to_keychain)


@router.post("/api/brain/keys/revert")
@_guarded
def keys_revert(handler) -> None:
    _consented_op(handler, byok_keys.revert_to_config)


@router.post("/api/brain/keys/dismiss")
@_guarded
def keys_dismiss(handler) -> None:
    if not _local_only(handler):
        return
    with _cfg_lock:
        cfg = brain._load_config()
        byok_keys.dismiss_prompt(cfg)
        brain._save_config(cfg)
    _send(handler, 200, {"ok": True, "status": byok_keys.status(cfg)})
