"""First run: the setup wizard, the welcome page and the state they need.

GET  /wizard                    the 3-step wizard (strict CSP: no inline code,
                                 nothing remote)
GET  /wizard.css
GET  /wizard.js
GET  /welcome                   302 -> /wizard (one onboarding, one address)
GET  /api/onboarding/state      {fresh, dismissed, completed, vault_source, ...}
GET  /api/onboarding/progress   {percent, missing:[...], ready, ...}
GET  /api/onboarding/providers  the providers the wizard offers
GET  /api/onboarding/ollama     is Ollama running here, and with what models
GET  /api/onboarding/vaults     the note folders found in ~/Documents
POST /api/onboarding/connect    {provider, api_key?} — stores the key and fills
                                 in the endpoint and the model
POST /api/onboarding/dismiss    "not now": do not show the page again
POST /api/onboarding/complete   the user went through it

Local only, like the other settings routes. Nothing here ever carries a key:
the AI key is put in through the encrypted store of the app (the keychain, or
the encrypted file) and its value is never read back.

``/welcome`` was a second page for the same first run. It was retired on
2026-12-15 and now redirects to the wizard: two addresses for one setup meant
two UIs to keep, and the wizard is the one that ships (it also has the
progress bar and the folder for the app's own notes). The quick tour stays
on ``/tour``.
"""
from __future__ import annotations

from . import onboarding, secret_vault
from .routes_learning import PAGE_CSP, _body, _err, _local_only, _send_json, _serve_web
from .routing import router

router.add("GET", "/wizard", _serve_web("wizard.html", "text/html; charset=utf-8",
                                        {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/wizard.css", _serve_web("wizard.css", "text/css; charset=utf-8"))
router.add("GET", "/wizard.js", _serve_web("wizard.js", "text/javascript; charset=utf-8"))


@router.get("/welcome")
@_local_only
def welcome_to_wizard(handler) -> None:
    """One onboarding, one address: /welcome goes to the wizard.

    The old welcome page is gone (retired 2026-12-15). Anything that still
    points at /welcome — a bookmark, the phone, a note — lands on the setup
    that ships instead of on a page that no longer exists.
    """
    handler._send(302, b"", "text/html", {"Location": "/wizard"})


@router.get("/api/onboarding/state")
@_local_only
def onboarding_state(handler) -> None:
    _send_json(handler, 200, {"ok": True, **onboarding.state()})


@router.get("/api/onboarding/progress")
@_local_only
def onboarding_progress(handler) -> None:
    """How far the setup is: 0-100 %, and what is still missing.

    The bar of the wizard and the bar of the setup page read this, so the two
    can never tell the person two different stories.
    """
    _send_json(handler, 200, {"ok": True, **onboarding.progress()})


@router.get("/api/onboarding/providers")
@_local_only
def onboarding_providers(handler) -> None:
    """The providers the wizard offers, with the endpoint and the model it
    uses for each of them (the wizard never asks the person for those)."""
    _send_json(handler, 200, {"ok": True, "providers": onboarding.provider_choices()})


@router.get("/api/onboarding/ollama")
@_local_only
def onboarding_ollama(handler) -> None:
    """Is the local Ollama running, and which models does it have?"""
    _send_json(handler, 200, {"ok": True, **onboarding.ollama_state()})


@router.get("/api/onboarding/vaults")
@_local_only
def onboarding_vaults(handler) -> None:
    """The note folders found in ~/Documents, so the wizard can offer them."""
    _send_json(handler, 200, {"ok": True, "vaults": onboarding.candidate_vaults()})


@router.post("/api/onboarding/connect")
@_local_only
def onboarding_connect(handler) -> None:
    """Connect an AI provider. Body: {provider, api_key?}.

    The key goes to the keychain (or the encrypted file); the endpoint and
    the model are the ones this app recommends, so the wizard asks for two
    things only. The key is never read back and never leaves this Mac.
    """
    body = _body(handler)
    if body is None:
        return  # the body was refused and the answer is already on the wire
    provider = str(body.get("provider") or "").strip()
    api_key = body.get("api_key")
    try:
        result = onboarding.connect_provider(provider,
                                             str(api_key).strip() if isinstance(api_key, str) else None)
    except ValueError as e:
        _err(handler, 400, "bad_request", str(e))
        return
    except secret_vault.VaultLocked as e:
        # This Mac has no keychain and the encrypted file has no passphrase
        # yet: the wizard asks for one and comes back.
        _err(handler, 423, "vault_locked", str(e))
        return
    except Exception as e:
        _err(handler, 500, "could_not_connect", f"{type(e).__name__}")
        return
    _send_json(handler, 200, {"ok": True, **result})


def _mark(handler, kind: str) -> None:
    try:
        onboarding.mark(kind)
    except Exception as e:
        _err(handler, 500, "could_not_save", f"{type(e).__name__}")
        return
    _send_json(handler, 200, {"ok": True, **onboarding.state()})


@router.post("/api/onboarding/dismiss")
@_local_only
def onboarding_dismiss(handler) -> None:
    _mark(handler, "dismissed")


@router.post("/api/onboarding/complete")
@_local_only
def onboarding_complete(handler) -> None:
    _mark(handler, "completed")


@router.get("/api/onboarding/demo")
@_local_only
def onboarding_demo_state(handler) -> None:
    """Is the workspace showing sample data?"""
    _send_json(handler, 200, {"ok": True, **onboarding.demo_state()})


@router.post("/api/onboarding/demo")
@_local_only
def onboarding_demo_seed(handler) -> None:
    """Load the sample workspace, so a first-time user can see the product
    before they have a vault or an API key. Refused once there are real notes:
    the fixture must never end up mixed with the user's own material."""
    body = _body(handler)
    if body is None:
        return  # the body was refused and the answer is already on the wire
    lang = body.get("lang")
    if not isinstance(lang, str) or lang.lower() not in ("es", "en"):
        lang = "en"
    try:
        result = onboarding.seed_demo(lang=lang)
    except Exception as e:
        _err(handler, 500, "could_not_seed", f"{type(e).__name__}")
        return
    if not result.get("ok"):
        _err(handler, 409, str(result.get("error") or "could_not_seed"),
             "the workspace already holds your own notes")
        return
    _send_json(handler, 200, result)


@router.post("/api/onboarding/demo/clear")
@_local_only
def onboarding_demo_clear(handler) -> None:
    """Remove the sample data. Only ever touches rows tagged as sample data."""
    try:
        result = onboarding.clear_demo()
    except Exception as e:
        _err(handler, 500, "could_not_clear", f"{type(e).__name__}")
        return
    _send_json(handler, 200, result)
