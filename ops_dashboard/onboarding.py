"""Setup readiness checklist — the 10 things to configure for a healthy
ConductLoop, each with a live pass/fail and how-to-fix. Powers the /setup
tutorial page and `ops setup`.

Every check is defensive: one failing check reports ``ok: False`` with a detail
instead of breaking the list.
"""
from __future__ import annotations

from datetime import UTC

from . import db, i18n


def _safe(fn):
    try:
        return fn()
    except Exception as e:  # never let one check break the page
        return False, f"check errored: {type(e).__name__}: {e}"


def _vault():
    from pathlib import Path
    root = db.vault_root()
    ok = Path(root).exists()
    return ok, (f"vault at {root}" if ok else f"not found: {root} — choose your folder on the welcome page or in Setup → Library")


def _database():
    from . import migrations
    with db.get_connection() as conn:
        cur = migrations.current_version(conn)
    target = max([m[0] for m in migrations.MIGRATIONS] + [migrations.BASELINE])
    ok = cur >= target
    return ok, f"schema v{cur} (latest v{target})"


def _provider():
    from . import brain
    p = brain.resolve_provider()
    ok = getattr(p, "name", "mock") != "mock"
    if ok:
        return True, f"provider: {p.name}"
    # No environment variables and no files to edit: the key goes in the app.
    return False, "no AI provider yet — add your key on the welcome page or in Credentials"


def _embeddings():
    try:
        import sentence_transformers  # noqa: F401
        return True, "sentence-transformers installed (semantic search on)"
    except Exception:
        import sys
        if getattr(sys, "frozen", False):  # the desktop app ships without it
            return False, "not in the desktop app: search matches words, not meaning"
        return False, "pip install sentence-transformers for semantic search"


def _secrets():
    from . import secrets_store
    probe = "__setup_probe__"
    secrets_store.set_secret(probe, "ok")
    got = secrets_store.get_secret(probe)
    if got != "ok":
        return False, "secret store not writable"
    try:
        from . import secret_vault

        where = secret_vault.backend()
    except Exception:
        where = "keychain"
    detail = ("the keychain of this Mac" if where == "keychain"
              else "an encrypted file (this machine has no keychain)")
    return True, f"secret store read/write OK — the keys live in {detail}"


def _logging():
    import os

    from . import logging_setup
    d = logging_setup._log_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        ok = os.access(d, os.W_OK)
    except Exception:
        ok = False
    return ok, (f"logs at {d}" if ok else f"log dir not writable: {d}")


def _projects():
    from . import projects
    n = len(projects.PROJECTS)
    if n:
        return True, f"{n} project(s) configured"
    from .app_paths import path as _app_path
    return False, ("none — projects group notes, repos and URLs by business; "
                   f"they are defined in {_app_path('projects.local.json')}")


def _documents():
    with db.get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    return n > 0, (f"{n} documents indexed" if n else "nothing indexed yet — press “Index now” in Setup → Library")


def _obsidian():
    from . import obsidian_sync
    s = obsidian_sync.status()
    ok = s["folder_exists"]
    return ok, (f"{s['note_count']} memory notes in vault" if ok
                else "not exported yet — press Export under “Obsidian memory” below")


# (id, label, fn) — order = the tutorial's steps 1..9. (The 'edition' step was
# removed on 2026-10-21: ConductLoop is free, there is nothing to resolve.)
# Extras someone who only brings their notes does without: shown, never
# counted against "ready".
OPTIONAL = frozenset({"embeddings", "projects", "obsidian_sync"})
_CHECKS = [
    ("vault", "Folder for ConductLoop's own notes", _vault),
    ("database", "Database initialized + migrated", _database),
    ("provider", "AI provider (BYOK) configured", _provider),
    ("embeddings", "Semantic-search embeddings available", _embeddings),
    ("secrets", "Secret store (keychain) working", _secrets),
    ("logging", "Logging directory writable", _logging),
    ("projects", "At least one project defined", _projects),
    ("documents", "Content indexed", _documents),
    ("obsidian_sync", "Obsidian memory sync set up", _obsidian),
]


def checklist() -> dict:
    """Run all onboarding checks. Returns {ready, passed, total, required,
    required_passed, checks:[...]}; ``ready`` looks at the required ones only."""
    items = []
    for step, (cid, label, fn) in enumerate(_CHECKS, start=1):
        ok, detail = _safe(fn)
        items.append({"step": step, "id": cid, "label": label, "ok": bool(ok), "detail": detail,
                      "optional": cid in OPTIONAL})
    passed = sum(1 for i in items if i["ok"])
    required = [i for i in items if not i["optional"]]
    required_passed = sum(1 for i in required if i["ok"])
    return {"ready": required_passed == len(required), "passed": passed, "total": len(items),
            "required": len(required), "required_passed": required_passed, "checks": items}


# --- the setup wizard -------------------------------------------------------
# Three steps, sixty seconds, no jargon: connect an AI, point at the notes
# (optional), and start chatting. The person is never asked for a URL, a model
# name or a budget in euros: the app fills those in.

# The providers the wizard offers, in the order it offers them. The endpoint
# and the model are the ones this app recommends for each of them.
WIZARD_PROVIDERS = ("anthropic", "openai", "minimax")


def provider_choices() -> list[dict]:
    """What the wizard offers: the provider, its endpoint and its model.

    The endpoint and the model are shown to nobody: the wizard sends them
    along when the key is saved, so the person never has to know them.
    """
    from . import brain

    out = []
    for name in WIZARD_PROVIDERS:
        out.append({
            "provider": name,
            "base_url": brain.RECOMMENDED_BASE_URLS.get(name, ""),
            "model": brain.DEFAULT_MODELS.get(name, ""),
        })
    return out


def ollama_state() -> dict:
    """Is Ollama running on this Mac, and which models does it have?

    The wizard offers "free on your Mac" only when the answer is yes: the
    button detects the local server and picks the model it can answer with.
    """
    from . import brain

    models = brain.ollama_models()
    return {
        "running": bool(models),
        "models": models,
        "model": brain.ollama_pick() or (models[0] if models else ""),
        "base_url": brain.ollama_base_url(),
    }


def candidate_vaults(limit: int = 6) -> list[dict]:
    """Folders in ~/Documents that look like a notes vault.

    An Obsidian vault (a folder with a .obsidian folder in it) comes first,
    then any other folder with notes in it. The wizard offers them so the
    person picks one instead of typing a path.
    """
    from pathlib import Path

    docs = Path.home() / "Documents"
    out: list[dict] = []
    seen: set[str] = set()

    def add(path: Path, kind: str) -> None:
        key = str(path)
        if key in seen or len(out) >= limit:
            return
        seen.add(key)
        out.append({"path": key, "name": path.name, "kind": kind})

    if not docs.is_dir():
        return out
    try:
        children = sorted(p for p in docs.iterdir() if p.is_dir())
    except OSError:
        return out
    # The vaults of Obsidian itself, and the ones sitting in ~/Documents.
    for child in children:
        if (child / ".obsidian").is_dir():
            add(child, "obsidian")
    obsidian = docs / "Obsidian"
    if obsidian.is_dir():
        try:
            vaults = sorted(p for p in obsidian.iterdir() if p.is_dir())
        except OSError:
            vaults = []
        for vault in vaults:
            if (vault / ".obsidian").is_dir():
                add(vault, "obsidian")
    # Any other folder with notes in it.
    for child in children:
        try:
            notes = [p for p in child.iterdir() if p.suffix.lower() == ".md"]
        except OSError:
            notes = []
        if notes:
            add(child, "notes")
    return out


def connect_provider(provider: str, api_key: str | None = None) -> dict:
    """Connect an AI provider: store its key and fill in the rest.

    The wizard asks for two things only: which provider, and its key. The
    endpoint and the model are the ones this app recommends, written here so
    that the person never has to know what a base URL is. The key goes where
    it belongs (the keychain, or the encrypted file) and is never read back.

    Raises ``ValueError`` when the provider is unknown or the key is missing,
    and ``secret_vault.VaultLocked`` when this Mac has no keychain and the
    encrypted file has no passphrase yet.
    """
    from . import brain, credentials

    provider = (provider or "").lower().strip()
    if provider not in WIZARD_PROVIDERS + ("ollama",):
        raise ValueError(f"unknown provider: {provider}")
    if provider == "ollama":
        state = ollama_state()
        if not state["running"]:
            raise ValueError("Ollama is not running on this Mac")
        model = state["model"]
        base_url = state["base_url"]
    else:
        # The key is checked with an explicit "is None" so the type checker
        # knows it is a string from here on (the check itself is the same
        # one as before: a missing or blank key is refused).
        if api_key is None or not api_key.strip():
            raise ValueError("a key is needed")
        # The key goes to the keychain (or the encrypted file), never to
        # config.json in the open.
        credentials.set_secret(f"byok.{provider}.default", api_key)
        model = brain.DEFAULT_MODELS.get(provider, "")
        base_url = brain.RECOMMENDED_BASE_URLS.get(provider, "")
    brain.set_provider_key(provider, model=model, base_url=base_url, make_default=True)
    return {"provider": provider, "model": model, "base_url": base_url,
            "default_provider": provider}


# --- first run -------------------------------------------------------------
# The welcome page is for someone who has just installed the app. "Just
# installed" is decided from what is on the machine, never from a version
# number, so nobody who upgrades sees it: any notes indexed, any key, any folder
# chosen, or a vault set from the environment means they are already set up.


def _marker() -> dict:
    from . import brain
    m = brain._load_config().get("onboarding")
    return m if isinstance(m, dict) else {}


def _has_key() -> bool:
    """Is any AI key set up? Looks at the references in config.json and at the
    environment, never reads a secret and never probes the network."""
    import os

    from . import brain, byok_keys
    cfg = brain._load_config()
    return any(
        os.environ.get(byok_keys.ENV_VAR[p]) or cfg.get(byok_keys.REF_FIELD[p]) or cfg.get(byok_keys.PLAINTEXT_FIELD[p])
        for p in byok_keys.PROVIDERS
    )


def _document_counts() -> tuple[int, int]:
    """(total documents, documents that are not sample data)."""
    from .indexers.demo import DEMO_TAG

    try:
        with db.get_connection() as conn:
            total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            sample = conn.execute(
                "SELECT COUNT(*) FROM documents WHERE source = ?", (DEMO_TAG,)
            ).fetchone()[0]
        return int(total), int(sample)
    except Exception:
        return 0, 0


def demo_state() -> dict:
    """Is the workspace showing sample data, and how much of it is real?

    The sample data (a fictional second brain) exists so that someone who
    just installed the app can see what the product does before they have a
    vault or an API key. It is always tagged, so it can be removed again in
    one click, and it is never mixed with the user's own notes.
    """
    total, sample = _document_counts()
    from .indexers.demo import sample_lang
    return {
        "demo": bool(sample),
        "demo_documents": sample,
        "documents": total,
        "real_documents": max(0, total - sample),
        "demo_lang": sample_lang(),
    }


def seed_demo(lang: str = "en") -> dict:
    """Load the sample workspace into the current database.

    Only offered while the workspace holds no real notes, so the fixture can
    never end up mixed with the user's own material. ``lang`` picks the
    language the sample workspace is written in.
    """
    from .indexers import demo as demo_mod

    total, sample = _document_counts()
    if total - sample > 0:
        return {"ok": False, "error": "already_has_notes", **demo_state()}
    result = demo_mod.run_sample(lang=lang)
    return {"ok": True, "seeded": result, **demo_state()}


def clear_demo() -> dict:
    """Remove the sample data and nothing else."""
    from .indexers import demo as demo_mod

    demo_mod.clear()
    return {"ok": True, **demo_state()}


def state() -> dict:
    """What the welcome page needs: {fresh, dismissed, completed, vault_source,
    vault_exists, documents, has_key}. Never contains a key or any secret."""
    from . import library

    marker = _marker()
    dismissed = bool(marker.get("dismissed_at"))
    completed = bool(marker.get("completed_at"))
    documents, sample = _document_counts()
    from .indexers.demo import sample_lang
    has_key = _has_key()
    source = db.vault_root_source()
    from . import brain

    # Any setting already in config.json (a provider, a folder, a vault...) means
    # this is not a first run; the marker of this very page does not count.
    # Neither does the language: choosing it is part of the first run, not a
    # sign that the app is already set up. Nor does dismissing the BYOK
    # banner: saying "not now" to a prompt configures nothing, and counting
    # it made the app forget it was on its first run (2026-11-15, P0-3).
    from .byok_keys import PROMPT_FIELD
    settings = [k for k in brain._load_config()
                if k not in ("onboarding", i18n.CONFIG_KEY, PROMPT_FIELD)]
    configured = source != "default" or bool(library.index_folders()) or bool(settings)
    fresh = not (dismissed or completed or documents or has_key or configured)
    return {
        "fresh": fresh,
        "dismissed": dismissed,
        "completed": completed,
        "vault_source": source,
        "vault_exists": db.vault_root().is_dir(),
        "documents": documents,
        "has_key": bool(has_key),
        "demo": bool(sample),
        "demo_documents": sample,
        "real_documents": max(0, documents - sample),
        "demo_lang": sample_lang(),
    }


def mark(kind: str) -> None:
    """Remember that the welcome page was finished ("completed") or left
    ("dismissed"), so it is not shown again."""
    from datetime import datetime

    from . import brain
    if kind not in ("completed", "dismissed"):
        raise ValueError(kind)
    cfg = brain._load_config()
    current = cfg.get("onboarding")
    marker: dict = current if isinstance(current, dict) else {}
    marker[f"{kind}_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    cfg["onboarding"] = marker
    brain._save_config(cfg)
