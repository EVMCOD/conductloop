# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the bundled ConductLoop server (Tauri sidecar).

Build from the repo root:
    cd ~/ops-dashboard
    .venv/bin/pyinstaller desktop/conductloop_server.spec --noconfirm

Output: dist/conductloop-server/  (onedir) with the launcher binary +
the ops_dashboard package and its web/ assets bundled.
"""
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (  # noqa: F821
    collect_all, collect_dynamic_libs, collect_submodules)

ROOT = Path(SPECPATH).parent  # repo root (spec lives in desktop/)  # noqa: F821

# PyInstaller runs this spec with SPECPATH (desktop/) at the front of
# sys.path — NOT the repo root. So `import ops_dashboard` fails here, and
# collect_all/collect_submodules find NOTHING: they return empty lists
# without raising. The build succeeds, the app ships, and every module that
# is only reached by a string import is missing from the frozen binary.
#
# That is how the connectors disappeared: they register themselves by
# importing their own module by name, and those modules were never in the
# bundle. The installed app had zero connectors and said nothing about it.
sys.path.insert(0, str(ROOT))

# Collect the whole app package (string-imported submodules aren't traced).
pkg_datas, pkg_binaries, pkg_hidden = collect_all("ops_dashboard")

# A guard, not a hope: if the package cannot be found from here, the build
# must fail. Shipping a binary that silently lost a feature is worse than
# not shipping.
_pkg_submodules = collect_submodules("ops_dashboard")
assert _pkg_submodules, (
    "collect_submodules('ops_dashboard') found nothing — is the repo root on "
    "sys.path? A frozen build without these modules loses every feature that "
    "is only reached by a string import."
)
assert any(m.startswith("ops_dashboard.connectors_native.") for m in _pkg_submodules), (
    "the connector modules are not in the bundle's hidden imports: the "
    "installed app would have zero connectors."
)

# The web UI (html/js/json/i18n) is plain-file data — make sure it's bundled at
# ops_dashboard/web so STATIC_DIR = Path(__file__).parent/"web" resolves.
web_src = ROOT / "ops_dashboard" / "web"
# The shipped skill catalog (L7): Markdown folders under skills/packs. This is
# a data subdirectory that is NOT a Python package, so collect_all() does not
# pick it up — without this entry the app runs, the pack list is empty, and
# nothing says why. Ship the whole tree: the discovery code walks the folder
# structure and reads pack.json per role.
packs_src = ROOT / "ops_dashboard" / "skills" / "packs"
datas = pkg_datas + [
    (str(web_src), "ops_dashboard/web"),
    (str(packs_src), "ops_dashboard/skills/packs"),
]

# Every top-level module of the package, one per line and sorted
# alphabetically.
#
# The analyser of PyInstaller only finds the imports it can read in the
# source. The route modules, the connectors and the skills register
# themselves with a string import, so without this list they are missing
# from the frozen binary and the installed app loses the feature without
# saying anything (that is how the connectors disappeared once).
#
# The list is complete on purpose: tests/test_spec_hiddenimports.py fails
# when a module of the package is not in it, so a new feature can never be
# left out of the shipped app by accident.
PACKAGE_MODULES = [
    "ops_dashboard.action_trust",
    "ops_dashboard.agent_jobs",
    "ops_dashboard.app_paths",
    "ops_dashboard.app_token_guard",
    "ops_dashboard.backups",
    "ops_dashboard.boardroom",
    "ops_dashboard.boardroom_context",
    "ops_dashboard.boardroom_roles",
    "ops_dashboard.bounded",
    "ops_dashboard.brain",
    "ops_dashboard.brain_analytics",
    "ops_dashboard.brain_cache",
    "ops_dashboard.brain_citations",
    "ops_dashboard.brain_context",
    "ops_dashboard.brain_documents",
    "ops_dashboard.brain_local",
    "ops_dashboard.brain_memories",
    "ops_dashboard.brain_registry",
    "ops_dashboard.briefing",
    "ops_dashboard.browse_tools",
    "ops_dashboard.business_goals",
    "ops_dashboard.byok_keys",
    "ops_dashboard.calendar_sync",
    "ops_dashboard.capture",
    "ops_dashboard.ceo_channels",
    "ops_dashboard.chat_projects",
    "ops_dashboard.cli",
    "ops_dashboard.code_delegate",
    "ops_dashboard.connector_actions",
    "ops_dashboard.connector_health",
    "ops_dashboard.connector_oauth",
    "ops_dashboard.connector_registry",
    "ops_dashboard.connector_schedule",
    "ops_dashboard.connector_store",
    "ops_dashboard.connector_tokens",
    "ops_dashboard.connector_tools",
    "ops_dashboard.connectors",
    "ops_dashboard.credentials",
    "ops_dashboard.csv_export",
    "ops_dashboard.daily",
    "ops_dashboard.db",
    "ops_dashboard.db_agents",
    "ops_dashboard.db_approvals",
    "ops_dashboard.db_auth",
    "ops_dashboard.db_brain",
    "ops_dashboard.db_brainmem",
    "ops_dashboard.db_codetodos",
    "ops_dashboard.db_connections",
    "ops_dashboard.db_costs",
    "ops_dashboard.db_decisions",
    "ops_dashboard.db_documents",
    "ops_dashboard.db_fts",
    "ops_dashboard.db_ga",
    "ops_dashboard.db_github",
    "ops_dashboard.db_graph",
    "ops_dashboard.db_gsc",
    "ops_dashboard.db_hierarchy",
    "ops_dashboard.db_ideas",
    "ops_dashboard.db_jobs",
    "ops_dashboard.db_leads",
    "ops_dashboard.db_mcp",
    "ops_dashboard.db_media",
    "ops_dashboard.db_notelinks",
    "ops_dashboard.db_playbook",
    "ops_dashboard.db_revenue",
    "ops_dashboard.db_search",
    "ops_dashboard.db_sentry",
    "ops_dashboard.db_snapshots",
    "ops_dashboard.db_tags",
    "ops_dashboard.db_tasks",
    "ops_dashboard.db_tasktemplates",
    "ops_dashboard.db_teams",
    "ops_dashboard.db_todos",
    "ops_dashboard.db_urlchanges",
    "ops_dashboard.db_usertodos",
    "ops_dashboard.db_voice",
    "ops_dashboard.discord_bridge",
    "ops_dashboard.duty",
    "ops_dashboard.email_connector",
    "ops_dashboard.email_inbox",
    "ops_dashboard.embeddings",
    "ops_dashboard.external_jobs",
    "ops_dashboard.fileperms",
    "ops_dashboard.google_oauth",
    "ops_dashboard.host_guard",
    "ops_dashboard.i18n",
    "ops_dashboard.inbound_webhooks",
    "ops_dashboard.leads_outreach",
    "ops_dashboard.library",
    "ops_dashboard.logging_setup",
    "ops_dashboard.loop_budget",
    "ops_dashboard.mcp",
    "ops_dashboard.mcp_catalog",
    "ops_dashboard.mcp_client",
    "ops_dashboard.mcp_hub",
    "ops_dashboard.mcp_install",
    "ops_dashboard.mcp_server",
    "ops_dashboard.media",
    "ops_dashboard.media_backends",
    "ops_dashboard.media_providers",
    "ops_dashboard.memory_ai",
    "ops_dashboard.migrations",
    "ops_dashboard.network_access",
    "ops_dashboard.night",
    "ops_dashboard.notes_graph",
    "ops_dashboard.notes_parser",
    "ops_dashboard.notes_structure",
    "ops_dashboard.now",
    "ops_dashboard.nudges",
    "ops_dashboard.obsidian_sync",
    "ops_dashboard.onboarding",
    "ops_dashboard.open_work",
    "ops_dashboard.orchestrator",
    "ops_dashboard.org_defaults",
    "ops_dashboard.origin_guard",
    "ops_dashboard.outreach_queue",
    "ops_dashboard.parent_watch",
    "ops_dashboard.platform_caps",
    "ops_dashboard.plugins",
    "ops_dashboard.privacy",
    "ops_dashboard.project_workspace",
    "ops_dashboard.projects",
    "ops_dashboard.provider_errors",
    "ops_dashboard.redact",
    "ops_dashboard.relpaths",
    "ops_dashboard.routes_agent_skills",
    "ops_dashboard.routes_agents",
    "ops_dashboard.routes_alerts",
    "ops_dashboard.routes_analytics",
    "ops_dashboard.routes_backups",
    "ops_dashboard.routes_boardroom",
    "ops_dashboard.routes_brain",
    "ops_dashboard.routes_browser",
    "ops_dashboard.routes_byok",
    "ops_dashboard.routes_channels",
    "ops_dashboard.routes_chat",
    "ops_dashboard.routes_connectors",
    "ops_dashboard.routes_connectors_token",
    "ops_dashboard.routes_credentials",
    "ops_dashboard.routes_duty",
    "ops_dashboard.routes_email",
    "ops_dashboard.routes_health",
    "ops_dashboard.routes_holding_ceo",
    "ops_dashboard.routes_jobs",
    "ops_dashboard.routes_leads",
    "ops_dashboard.routes_learning",
    "ops_dashboard.routes_lessons",
    "ops_dashboard.routes_library",
    "ops_dashboard.routes_locale",
    "ops_dashboard.routes_marks",
    "ops_dashboard.routes_mcp",
    "ops_dashboard.routes_media",
    "ops_dashboard.routes_meta",
    "ops_dashboard.routes_mobile",
    "ops_dashboard.routes_night",
    "ops_dashboard.routes_notes",
    "ops_dashboard.routes_onboarding",
    "ops_dashboard.routes_ops_ledger",
    "ops_dashboard.routes_pairing",
    "ops_dashboard.routes_project_workspace",
    "ops_dashboard.routes_projects",
    "ops_dashboard.routes_safety",
    "ops_dashboard.routes_search",
    "ops_dashboard.routes_servers",
    "ops_dashboard.routes_sessions",
    "ops_dashboard.routes_settings",
    "ops_dashboard.routes_skill_proposals",
    "ops_dashboard.routes_skills",
    "ops_dashboard.routes_skills_from_run",
    "ops_dashboard.routes_skills_url",
    "ops_dashboard.routes_skills_workshop",
    "ops_dashboard.routes_system",
    "ops_dashboard.routes_taskflows",
    "ops_dashboard.routes_teams_org",
    "ops_dashboard.routes_urls",
    "ops_dashboard.routes_vault",
    "ops_dashboard.routes_webhooks",
    "ops_dashboard.routes_workflows",
    "ops_dashboard.routing",
    "ops_dashboard.safety_policy",
    "ops_dashboard.scheduler",
    "ops_dashboard.scheduler_cron",
    "ops_dashboard.scheduler_daemon",
    "ops_dashboard.scheduler_execution",
    "ops_dashboard.secret_vault",
    "ops_dashboard.secrets_store",
    "ops_dashboard.seed_agents",
    "ops_dashboard.server",
    "ops_dashboard.server_auth",
    "ops_dashboard.server_boot",
    "ops_dashboard.server_http",
    "ops_dashboard.server_static",
    "ops_dashboard.servers",
    "ops_dashboard.site_credentials",
    "ops_dashboard.skills_url_import",
    "ops_dashboard.slack_bridge",
    "ops_dashboard.snapshots",
    "ops_dashboard.sync_bundle",
    "ops_dashboard.system_jobs",
    "ops_dashboard.system_update",
    "ops_dashboard.task_templates",
    "ops_dashboard.taskflows",
    "ops_dashboard.team_chat",
    "ops_dashboard.templates",
    "ops_dashboard.ticker",
    "ops_dashboard.tools",
    "ops_dashboard.trend",
    "ops_dashboard.url_qa",
    "ops_dashboard.vault_conventions",
    "ops_dashboard.vault_pages",
    "ops_dashboard.voice",
    "ops_dashboard.voice_autofile",
    "ops_dashboard.web_ask",
    "ops_dashboard.web_clip",
    "ops_dashboard.webhooks",
    "ops_dashboard.workflows_catalog",
]

# Every connector module of the token package, one per line and sorted
# alphabetically.
#
# These modules live in a SUB-package (ops_dashboard/connectors_token/),
# so the PACKAGE_MODULES list above — which holds the top-level modules of
# the package — does not name them. They register themselves with a string
# import (connectors_token/__init__.py imports them by name), so the
# analyser of PyInstaller never sees them: without this list the frozen
# app has zero connectors and says nothing about it.
#
# The list is complete on purpose: tests/test_pyinstaller_connectors_spec.py
# fails when a module of the folder is not in it, so a connector added
# later can never be left out of the shipped app by accident.
CONNECTOR_TOKEN_MODULES = [
    "ops_dashboard.connectors_token.airtable",
    "ops_dashboard.connectors_token.asana",
    "ops_dashboard.connectors_token.attio",
    "ops_dashboard.connectors_token.base",
    "ops_dashboard.connectors_token.beehiiv",
    "ops_dashboard.connectors_token.betterstack",
    "ops_dashboard.connectors_token.bitbucket",
    "ops_dashboard.connectors_token.brevo",
    "ops_dashboard.connectors_token.buildkite",
    "ops_dashboard.connectors_token.calcom",
    "ops_dashboard.connectors_token.calendly",
    "ops_dashboard.connectors_token.checkly",
    "ops_dashboard.connectors_token.circleci",
    "ops_dashboard.connectors_token.clickup",
    "ops_dashboard.connectors_token.clockify",
    "ops_dashboard.connectors_token.cloudflare",
    "ops_dashboard.connectors_token.coda",
    "ops_dashboard.connectors_token.confluence",
    "ops_dashboard.connectors_token.customerio",
    "ops_dashboard.connectors_token.datadog",
    "ops_dashboard.connectors_token.digitalocean",
    "ops_dashboard.connectors_token.discord",
    "ops_dashboard.connectors_token.dropbox",
    "ops_dashboard.connectors_token.dub",
    "ops_dashboard.connectors_token.figma",
    "ops_dashboard.connectors_token.flyio",
    "ops_dashboard.connectors_token.freshdesk",
    "ops_dashboard.connectors_token.front",
    "ops_dashboard.connectors_token.ghost",
    "ops_dashboard.connectors_token.github",
    "ops_dashboard.connectors_token.gitlab",
    "ops_dashboard.connectors_token.gumroad",
    "ops_dashboard.connectors_token.harvest",
    "ops_dashboard.connectors_token.helpscout",
    "ops_dashboard.connectors_token.honeycomb",
    "ops_dashboard.connectors_token.hubspot",
    "ops_dashboard.connectors_token.intercom",
    "ops_dashboard.connectors_token.jira",
    "ops_dashboard.connectors_token.kit",
    "ops_dashboard.connectors_token.launchdarkly",
    "ops_dashboard.connectors_token.lemonsqueezy",
    "ops_dashboard.connectors_token.linear",
    "ops_dashboard.connectors_token.loops",
    "ops_dashboard.connectors_token.mailchimp",
    "ops_dashboard.connectors_token.miro",
    "ops_dashboard.connectors_token.monday",
    "ops_dashboard.connectors_token.neon",
    "ops_dashboard.connectors_token.netlify",
    "ops_dashboard.connectors_token.notion",
    "ops_dashboard.connectors_token.paddle",
    "ops_dashboard.connectors_token.pagerduty",
    "ops_dashboard.connectors_token.pipedrive",
    "ops_dashboard.connectors_token.plane",
    "ops_dashboard.connectors_token.plausible",
    "ops_dashboard.connectors_token.posthog",
    "ops_dashboard.connectors_token.postmark",
    "ops_dashboard.connectors_token.productboard",
    "ops_dashboard.connectors_token.railway",
    "ops_dashboard.connectors_token.raindrop",
    "ops_dashboard.connectors_token.readwise",
    "ops_dashboard.connectors_token.render",
    "ops_dashboard.connectors_token.resend",
    "ops_dashboard.connectors_token.rss",
    "ops_dashboard.connectors_token.sendgrid",
    "ops_dashboard.connectors_token.sentry",
    "ops_dashboard.connectors_token.shopify",
    "ops_dashboard.connectors_token.shortcut",
    "ops_dashboard.connectors_token.statuspage",
    "ops_dashboard.connectors_token.stripe",
    "ops_dashboard.connectors_token.supabase",
    "ops_dashboard.connectors_token.tinybird",
    "ops_dashboard.connectors_token.todoist",
    "ops_dashboard.connectors_token.toggl",
    "ops_dashboard.connectors_token.trello",
    "ops_dashboard.connectors_token.turso",
    "ops_dashboard.connectors_token.typeform",
    "ops_dashboard.connectors_token.vercel",
    "ops_dashboard.connectors_token.vimeo",
    "ops_dashboard.connectors_token.webflow",
    "ops_dashboard.connectors_token.wistia",
    "ops_dashboard.connectors_token.zendesk",
]

# Every module of the other sub-packages of the app, one per line and sorted
# alphabetically.
#
# The list of the package above holds the TOP-LEVEL modules: the modules of
# a sub-package have a dotted name and cannot live there. They are reached
# the same way — some of them register themselves with a string import (the
# sessions, the indexers, the skills workshop) — so they are named here for
# the same reason, and collect_submodules("ops_dashboard") is the second,
# independent way to get them into the bundle.
#
# The connectors of the token package are not here: they have a list of
# their own above, with a guard of their own. The evals harness is not here
# either: it is a development tool, not a feature of the installed app.
SUBPACKAGE_MODULES = [
    "ops_dashboard.channels.discord",
    "ops_dashboard.channels.store",
    "ops_dashboard.channels.telegram",
    "ops_dashboard.connectors_native._google",
    "ops_dashboard.connectors_native._ingest",
    "ops_dashboard.connectors_native.gmail",
    "ops_dashboard.connectors_native.google_calendar",
    "ops_dashboard.connectors_native.google_drive",
    "ops_dashboard.connectors_native.microsoft365",
    "ops_dashboard.connectors_native.slack",
    "ops_dashboard.indexers.ai_summary",
    "ops_dashboard.indexers.anomalies",
    "ops_dashboard.indexers.backlinks",
    "ops_dashboard.indexers.code_todos",
    "ops_dashboard.indexers.demo",
    "ops_dashboard.indexers.digest",
    "ops_dashboard.indexers.ga",
    "ops_dashboard.indexers.github",
    "ops_dashboard.indexers.gsc",
    "ops_dashboard.indexers.live_urls",
    "ops_dashboard.indexers.memory",
    "ops_dashboard.indexers.note_ai",
    "ops_dashboard.indexers.obsidian",
    "ops_dashboard.indexers.playbook",
    "ops_dashboard.indexers.repos",
    "ops_dashboard.indexers.revenue",
    "ops_dashboard.indexers.risk",
    "ops_dashboard.indexers.sentry",
    "ops_dashboard.indexers.skills",
    "ops_dashboard.indexers.todos",
    "ops_dashboard.learning.evals_history",
    "ops_dashboard.learning.evals_view",
    "ops_dashboard.learning.history",
    "ops_dashboard.learning.impact",
    "ops_dashboard.learning.lessons",
    "ops_dashboard.learning.metrics",
    "ops_dashboard.learning.observations",
    "ops_dashboard.learning.ranker",
    "ops_dashboard.learning.store",
    "ops_dashboard.learning.timeline",
    "ops_dashboard.sessions.agent_cli",
    "ops_dashboard.sessions.browser",
    "ops_dashboard.sessions.browser_effects",
    "ops_dashboard.sessions.browser_runner",
    "ops_dashboard.sessions.checkpoints",
    "ops_dashboard.sessions.code_tools",
    "ops_dashboard.sessions.commits",
    "ops_dashboard.sessions.cycles",
    "ops_dashboard.sessions.gate",
    "ops_dashboard.sessions.handover",
    "ops_dashboard.sessions.limits",
    "ops_dashboard.sessions.livediff",
    "ops_dashboard.sessions.objective",
    "ops_dashboard.sessions.paths",
    "ops_dashboard.sessions.plans",
    "ops_dashboard.sessions.preflight",
    "ops_dashboard.sessions.preview",
    "ops_dashboard.sessions.price",
    "ops_dashboard.sessions.providers",
    "ops_dashboard.sessions.reconcile",
    "ops_dashboard.sessions.runner",
    "ops_dashboard.sessions.sandbox",
    "ops_dashboard.sessions.spans",
    "ops_dashboard.sessions.store",
    "ops_dashboard.sessions.supervisor",
    "ops_dashboard.sessions.trace",
    "ops_dashboard.sessions.worktrees",
    "ops_dashboard.skills.catalog",
    "ops_dashboard.skills.from_run",
    "ops_dashboard.skills.import_folder",
    "ops_dashboard.skills.lint",
    "ops_dashboard.skills.packs",
    "ops_dashboard.skills.parse",
    "ops_dashboard.skills.propose",
    "ops_dashboard.skills.store",
    "ops_dashboard.skills.suggest_from_run",
    "ops_dashboard.skills.validate",
    "ops_dashboard.skills.workshop",
]

# The collection of the sub-package is a second, independent way to get the
# same modules into the bundle: if a module is added to the folder and
# forgotten in the list above, the collection still finds it. The guard
# below fails the build when the two disagree, so nothing is lost silently.
_token_submodules = collect_submodules("ops_dashboard.connectors_token")
assert _token_submodules, (
    "collect_submodules('ops_dashboard.connectors_token') found nothing — "
    "is the repo root on sys.path? A frozen build without these modules "
    "loses every connector."
)
_missing_token = [m for m in CONNECTOR_TOKEN_MODULES if m not in _token_submodules]
assert not _missing_token, (
    "these connector modules are named in the spec but not found in the "
    f"package: the build would fail later -> {_missing_token}"
)

# The same guard for the other sub-packages: a name that does not exist is
# a typo, and a typo in a hidden import is a module the frozen app loses
# without saying anything.
_missing_subpackage = [
    m for m in SUBPACKAGE_MODULES
    if not (ROOT / Path(m.replace(".", "/") + ".py")).is_file()
]
assert not _missing_subpackage, (
    "these sub-package modules are named in the spec but not found in the "
    f"package: the build would fail later -> {_missing_subpackage}"
)

hidden = (
    pkg_hidden
    + _pkg_submodules
    + _token_submodules
    + [
        "typer", "rich", "httpx", "segno", "sqlite3",
    ]
    + PACKAGE_MODULES
    + CONNECTOR_TOKEN_MODULES
    + SUBPACKAGE_MODULES
)

# The local embedding engine: ONNX instead of torch, so the app embeds
# offline without carrying a 2 GB runtime. The model itself is downloaded
# once, on demand, into the data dir.
for _mod in ("fastembed", "onnxruntime", "tokenizers", "huggingface_hub"):
    _d, _b, _h = collect_all(_mod)
    datas += _d
    pkg_binaries += _b
    hidden += _h
pkg_binaries += collect_dynamic_libs("onnxruntime")
# fastembed imports these lazily, so the analyser never sees them: without
# them the engine cannot load a model.
hidden += ["numpy", "PIL", "PIL.Image", "PIL.ImageOps"]

a = Analysis(
    [str(ROOT / "desktop" / "server_entry.py")],
    pathex=[str(ROOT)],
    binaries=pkg_binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    # torch is out (GB of runtime for a model that runs on ONNX just as
    # well); numpy, PIL and the tokenizers stay, because the ONNX engine
    # needs them. embeddings.py degrades to keyword search if the engine is
    # missing all the same.
    excludes=[
        "tkinter", "matplotlib", "pandas",
        "torch", "torchvision", "torchaudio",
        "sentence_transformers", "transformers",
        "sklearn", "scipy", "matplotlib",
    ],
    noarchive=False,
)

# The install record of the app's own package stays out of the bundle.
# PyInstaller collects it by itself (routes_health asks importlib.metadata for
# the version of "conductloop", and collect_all copies it too), from the
# checkout the build ran from: its direct_url.json names the folder of that
# checkout (the home directory of whoever built it) and its version is the
# one of the last `pip install -e`, not the app's. Nothing at runtime needs
# it: the server reads its version from CONDUCTLOOP_APP_VERSION. It is dropped
# here, after the analysis, because that is where PyInstaller has added it.
OWN_METADATA = re.compile(r"^conductloop-[^/]*\.dist-info(/|$)")
a.datas = [entry for entry in a.datas
           if not OWN_METADATA.match(str(entry[0]).replace("\\", "/"))]

pyz = PYZ(a.pure)

# Windows only: run the frozen interpreter in UTF-8 mode (the same as
# python -X utf8; PyInstaller bakes it into the executable).
# Without it open() without an encoding uses the ANSI code page (cp1252) there.
# The macOS and Linux builds get no options, as before.
options = [("X utf8", None, "OPTION")] if sys.platform == "win32" else []

# onefile: a single executable, so Tauri can ship it as an externalBin sidecar.
exe = EXE(
    pyz,
    a.scripts,
    options,
    a.binaries,
    a.datas,
    [],
    name="conductloop-server",
    console=True,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
