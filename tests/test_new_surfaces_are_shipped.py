"""The modules of the newest surfaces have to be shipped and to be typed.

Two lists decide what the app is in the frozen binary and what is type
checked in CI, and a module that is in neither is a module that quietly
does not exist in the installed app:

* ``desktop/conductloop_server.spec`` — the ``hiddenimports`` of the
  PyInstaller build. A module that is only reached by a string import
  (the route modules register themselves that way) is not traced by the
  analyser, so it has to be named here or the installed app loses the
  feature without saying anything.
* ``scripts/mypy-ratchet.txt`` — the typed-module list. A module that is
  not in it is not type checked, so a name that does not exist is only
  found when the app is run.

The newest surfaces are the Mini-CRM (``/leads``), the email connector
(``/api/email/*``), the Business Workflows (``/workflows``), the QA of a
URL and the CSV exports. They are new, they are local, and a release that
does not ship them (or does not type check them) is a release with a
feature that works on the machine of the developer and nowhere else.

    pytest tests/test_new_surfaces_are_shipped.py -v
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "desktop" / "conductloop_server.spec"
RATCHET = ROOT / "scripts" / "mypy-ratchet.txt"

# The modules of the newest surfaces, without the package: the name of the
# module inside ``ops_dashboard``.
NEW_MODULES = (
    # the Mini-CRM (/leads)
    "db_leads",
    "routes_leads",
    # the email connector (/api/email/*)
    "email_connector",
    "email_inbox",
    "routes_email",
    # the Business Workflows (/workflows)
    "workflows_catalog",
    "routes_workflows",
    # the QA of a URL and the CSV exports
    "url_qa",
    "csv_export",
    # the numbers of the day
    "briefing",
    # the cron arithmetic of the scheduler
    "scheduler_cron",
    # the execution of a built-in job
    "scheduler_execution",
    # the jobs of the agent (the work of an agent, on a schedule)
    "agent_jobs",
    # the report of the night (what the loop did while nobody watched)
    "night",
    "routes_night",
)


def _hidden_imports() -> set[str]:
    """The names the spec hands to PyInstaller as hidden imports.

    The spec is Python, so it is read with the parser of the standard
    library: the names are the string constants of the file, and not a
    grep that would also find a name written in a comment.
    """
    tree = ast.parse(SPEC.read_text(encoding="utf-8"))
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("ops_dashboard.")
    }


def _ratchet() -> set[str]:
    """The paths of the typed-module list (one per line, nothing else)."""
    return {
        line.strip()
        for line in RATCHET.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }


@pytest.mark.parametrize("module", NEW_MODULES)
def test_the_module_exists_in_the_package(module: str) -> None:
    """The list is not a wish: every name of it is a file of the app."""
    assert (ROOT / "ops_dashboard" / f"{module}.py").is_file(), (
        f"ops_dashboard/{module}.py does not exist")


@pytest.mark.parametrize("module", NEW_MODULES)
def test_the_module_is_in_the_hidden_imports_of_the_spec(module: str) -> None:
    """The frozen app has to carry it: the analyser does not find it."""
    assert f"ops_dashboard.{module}" in _hidden_imports(), (
        f"ops_dashboard.{module} is not in the hiddenimports of the spec: "
        "the installed app would lose it")


@pytest.mark.parametrize("module", NEW_MODULES)
def test_the_module_is_in_the_typed_module_ratchet(module: str) -> None:
    """The ratchet is what CI type checks: a module out of it is unchecked."""
    assert f"ops_dashboard/{module}.py" in _ratchet(), (
        f"ops_dashboard/{module}.py is not in scripts/mypy-ratchet.txt: "
        "the module would not be type checked")
