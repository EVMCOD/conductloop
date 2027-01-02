"""Setup readiness checklist — the 10 things to configure for a healthy
ConductLoop, each with a live pass/fail and how-to-fix. Powers the /setup
tutorial page and `ops setup`.

Every check is defensive: one failing check reports ``ok: False`` with a detail
instead of breaking the list.
"""
from __future__ import annotations

from datetime import UTC

from . import db, i18n

# The detail of each check, in the language of the person: the path, the
# count and — when something is missing — what to do about it. The state is
# the one the check found ("ok", "missing", ...).
_DETAIL_WORDS: dict[str, dict[str, dict[str, str]]] = {
    "vault": {
        "ok": {
            "en": "vault at {path}",
            "es": "carpeta de notas en {path}",
        },
        "missing": {
            "en": "not found: {path} — choose your folder in the setup wizard "
                  "or in Setup → Library",
            "es": "no existe: {path} — elige tu carpeta en el asistente de "
                  "configuración o en Ajustes → Biblioteca",
        },
    },
    "database": {
        "ok": {
            "en": "schema v{cur} (latest v{target})",
            "es": "esquema v{cur} (último v{target})",
        },
    },
    "provider": {
        "ok": {
            "en": "provider: {name}",
            "es": "proveedor: {name}",
        },
        "missing": {
            "en": "no AI provider yet — add your key in the setup wizard or in Credentials",
            "es": "todavía no hay proveedor de IA — añade tu clave en el asistente "
                  "de configuración o en Credenciales",
        },
    },
    "embeddings": {
        "ok": {
            "en": "sentence-transformers installed (semantic search on)",
            "es": "sentence-transformers instalado (búsqueda semántica activada)",
        },
        "desktop": {
            "en": "not in the desktop app: search matches words, not meaning",
            "es": "no viene en la app de escritorio: la búsqueda busca palabras, "
                  "no significado",
        },
        "missing": {
            "en": "pip install sentence-transformers for semantic search",
            "es": "pip install sentence-transformers para la búsqueda semántica",
        },
    },
    "secrets": {
        "ok": {
            "en": "secret store read/write OK — the keys live in {where}",
            "es": "almacén de secretos: lectura y escritura OK — las claves viven en {where}",
        },
        "not_writable": {
            "en": "secret store not writable",
            "es": "el almacén de secretos no admite escritura",
        },
        "keychain": {
            "en": "the keychain of this Mac",
            "es": "el llavero de este Mac",
        },
        "encrypted_file": {
            "en": "an encrypted file (this machine has no keychain)",
            "es": "un archivo cifrado (este ordenador no tiene llavero)",
        },
    },
    "logging": {
        "ok": {
            "en": "logs at {path}",
            "es": "registros en {path}",
        },
        "not_writable": {
            "en": "log dir not writable: {path}",
            "es": "la carpeta de registros no admite escritura: {path}",
        },
    },
    "projects": {
        "ok": {
            "en": "{n} project(s) configured",
            "es": "{n} proyecto(s) configurado(s)",
        },
        "missing": {
            "en": "none — projects group notes, repos and URLs by business; "
                  "they are defined in {path}",
            "es": "ninguno — los proyectos agrupan notas, repos y URLs por "
                  "negocio; se definen en {path}",
        },
    },
    "documents": {
        "ok": {
            "en": "{n} documents indexed",
            "es": "{n} documentos indexados",
        },
        "missing": {
            "en": "nothing indexed yet — press “Index now” in Setup → Library",
            "es": "todavía no hay nada indexado — pulsa «Indexar ahora» en "
                  "Ajustes → Biblioteca",
        },
    },
    "obsidian_sync": {
        "ok": {
            "en": "{n} memory notes in vault",
            "es": "{n} notas de memoria en el vault",
        },
        "missing": {
            "en": "not exported yet — press Export under “Obsidian memory” below",
            "es": "todavía no se ha exportado — pulsa «Exportar memoria → vault» "
                  "en «Sincronización de memoria con Obsidian», más abajo",
        },
    },
}


def _detail(cid: str, state: str, **values) -> str:
    """The detail of a check, in the language of the person.

    A template with a value it does not have returns the template: a sentence
    half written is better than a sentence that says nothing.
    """
    words = _DETAIL_WORDS.get(cid, {}).get(state, {})
    locale = i18n.current_locale()
    template = words.get(locale) or words.get("en", "")
    if not template:
        return state
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def _safe(fn):
    try:
        return fn()
    except Exception as e:  # never let one check break the page
        broken = f"la comprobación falló: {type(e).__name__}: {e}"
        return False, (broken if i18n.current_locale() == "es" else f"check errored: {type(e).__name__}: {e}")


def _vault():
    from pathlib import Path
    root = db.vault_root()
    ok = Path(root).exists()
    return ok, _detail("vault", "ok" if ok else "missing", path=root)


def _database():
    from . import migrations
    with db.get_connection() as conn:
        cur = migrations.current_version(conn)
    target = max([m[0] for m in migrations.MIGRATIONS] + [migrations.BASELINE])
    ok = cur >= target
    return ok, _detail("database", "ok", cur=cur, target=target)


def _provider():
    from . import brain
    p = brain.resolve_provider()
    ok = getattr(p, "name", "mock") != "mock"
    if ok:
        return True, _detail("provider", "ok", name=p.name)
    # No environment variables and no files to edit: the key goes in the app.
    return False, _detail("provider", "missing")


def _embeddings():
    try:
        import sentence_transformers  # noqa: F401
        return True, _detail("embeddings", "ok")
    except Exception:
        import sys
        if getattr(sys, "frozen", False):  # the desktop app ships without it
            return False, _detail("embeddings", "desktop")
        return False, _detail("embeddings", "missing")


def _secrets():
    from . import secrets_store
    probe = "__setup_probe__"
    secrets_store.set_secret(probe, "ok")
    got = secrets_store.get_secret(probe)
    if got != "ok":
        return False, _detail("secrets", "not_writable")
    try:
        from . import secret_vault

        where = secret_vault.backend()
    except Exception:
        where = "keychain"
    return True, _detail("secrets", "ok",
                         where=_detail("secrets", "keychain" if where == "keychain"
                                       else "encrypted_file"))


def _logging():
    import os

    from . import logging_setup
    d = logging_setup._log_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        ok = os.access(d, os.W_OK)
    except Exception:
        ok = False
    return ok, _detail("logging", "ok" if ok else "not_writable", path=d)


def _projects():
    from . import projects
    n = len(projects.PROJECTS)
    if n:
        return True, _detail("projects", "ok", n=n)
    from .app_paths import path as _app_path
    return False, _detail("projects", "missing", path=_app_path("projects.local.json"))


def _documents():
    with db.get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    return n > 0, _detail("documents", "ok" if n else "missing", n=n)


def _obsidian():
    from . import obsidian_sync
    s = obsidian_sync.status()
    ok = s["folder_exists"]
    return ok, _detail("obsidian_sync", "ok" if ok else "missing", n=s["note_count"])


# (id, label, fn) — order = the tutorial's steps 1..9. (The 'edition' step was
# removed on 2026-10-21: ConductLoop is free, there is nothing to resolve.)
# Extras someone who only brings their notes does without: shown, never
# counted against "ready".
OPTIONAL = frozenset({"embeddings", "projects", "obsidian_sync"})

# The name of each check, in the language of the person: the setup page and
# the progress bar of the wizard show it. The details that go with it (a
# path, a reason) stay as the code writes them.
_CHECK_WORDS: dict[str, dict[str, str]] = {
    "vault": {
        "en": "Folder for ConductLoop's own notes",
        "es": "Carpeta de las notas propias de ConductLoop",
    },
    "database": {
        "en": "Database initialized + migrated",
        "es": "Base de datos inicializada y actualizada",
    },
    "provider": {
        "en": "AI provider (BYOK) configured",
        "es": "Proveedor de IA (BYOK) configurado",
    },
    "embeddings": {
        "en": "Semantic-search embeddings available",
        "es": "Embeddings para la búsqueda semántica disponibles",
    },
    "secrets": {
        "en": "Secret store (keychain) working",
        "es": "Almacén de secretos (llavero) funcionando",
    },
    "logging": {
        "en": "Logging directory writable",
        "es": "Carpeta de registros con permiso de escritura",
    },
    "projects": {
        "en": "At least one project defined",
        "es": "Al menos un proyecto definido",
    },
    "documents": {
        "en": "Content indexed",
        "es": "Contenido indexado",
    },
    "obsidian_sync": {
        "en": "Obsidian memory sync set up",
        "es": "Sincronización de memoria con Obsidian configurada",
    },
}


def _label(cid: str, fallback: str, locale: str) -> str:
    """The name of a check, in the language of the person."""
    words = _CHECK_WORDS.get(cid)
    if not words:
        return fallback
    return words.get(locale, fallback)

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


# The required checks the person does in the setup. The other required ones
# (the database, the secret store, the logs) are the machine's own: they pass
# by themselves on a healthy install, and counting them made a fresh app say
# "50 %" before anybody had done anything.
PERSON_STEPS = ("vault", "provider", "documents")


def _percent(passed: int, total: int) -> int:
    """0-100, rounded. No steps means 0, never a division by zero."""
    if total <= 0:
        return 0
    return int(round(passed * 100 / total))


def checklist() -> dict:
    """Run all onboarding checks. Returns {ready, percent, passed, total,
    required, required_passed, checks:[...]}; ``ready`` and ``percent`` look
    at the required ones only."""
    items = []
    locale = i18n.current_locale()
    for step, (cid, label, fn) in enumerate(_CHECKS, start=1):
        ok, detail = _safe(fn)
        items.append({"step": step, "id": cid, "label": _label(cid, label, locale),
                      "ok": bool(ok), "detail": detail,
                      "optional": cid in OPTIONAL})
    passed = sum(1 for i in items if i["ok"])
    required = [i for i in items if not i["optional"]]
    required_passed = sum(1 for i in required if i["ok"])
    ready = required_passed == len(required)
    # The bar counts what the person has done. A check of the machine that
    # fails still keeps it below 100 %, and it is listed in what is missing.
    steps = [i for i in required if i["id"] in PERSON_STEPS]
    percent = _percent(sum(1 for i in steps if i["ok"]), len(steps))
    if percent >= 100 and not ready:
        percent = 99
    return {"ready": ready,
            "percent": percent,
            "passed": passed, "total": len(items),
            "required": len(required), "required_passed": required_passed, "checks": items}


def progress() -> dict:
    """How far the setup is: one percentage, and what is still missing.

    The percentage counts the steps the person takes (``PERSON_STEPS``): a
    fresh install starts at 0 %. The optional checks (the embeddings, the
    projects, the Obsidian sync) are extras: counting them would let the bar
    say "100 %" while something important is still missing. A required check
    of the machine that fails keeps the bar at 99 % at most.

    ``missing`` names what is left, in the order of the tutorial, with the
    reason it is not done yet — the page shows it, so the person knows what
    to do and not only how much is left.
    """
    c = checklist()
    missing = [{"id": i["id"], "label": i["label"], "detail": i["detail"]}
               for i in c["checks"] if not i["optional"] and not i["ok"]]
    optional_missing = [{"id": i["id"], "label": i["label"], "detail": i["detail"]}
                        for i in c["checks"] if i["optional"] and not i["ok"]]
    return {
        "percent": c["percent"],
        "ready": c["ready"],
        "passed": c["passed"],
        "total": c["total"],
        "required": c["required"],
        "required_passed": c["required_passed"],
        "missing": missing,
        "optional_missing": optional_missing,
    }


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
# The setup wizard is for someone who has just installed the app. "Just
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
