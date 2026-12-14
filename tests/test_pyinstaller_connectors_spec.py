"""The connectors of the frozen app have to be in the frozen app.

The installed app is a PyInstaller binary built from
``desktop/conductloop_server.spec``. The analyser of PyInstaller only
traces the imports it can read in the source, and the connectors register
themselves with a **string import**
(``ops_dashboard/connectors_token/__init__.py`` imports each module by
name), so the analyser never sees them. A module that is not named in the
spec is a module that is missing from the installed app: the page shows an
empty catalogue and nothing raises.

So the spec names every connector module, and this file keeps it that
way: a connector added to ``ops_dashboard/connectors_token/`` and
forgotten in the spec fails here, in CI, instead of in the hands of a
user.

The same is true of the MCP catalogue (``ops_dashboard/mcp_catalog.py``)
and of the installer (``ops_dashboard/mcp_install.py``): they are reached
by a name and not by an import, so they have to be named too.

This test is static on purpose — it reads the spec with the parser of the
standard library and never imports PyInstaller — so it runs fast and it
runs everywhere.

    pytest tests/test_pyinstaller_connectors_spec.py -v
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "desktop" / "conductloop_server.spec"
PACKAGE = ROOT / "ops_dashboard"
CONNECTORS = PACKAGE / "connectors_token"

# The list of the spec that holds the connector modules of the token
# package, and the list that holds the top-level modules of the package
# (where the MCP catalogue and its installer live).
CONNECTOR_LIST = "CONNECTOR_TOKEN_MODULES"
PACKAGE_LIST = "PACKAGE_MODULES"

# The modules of the package that are reached by a name and have to be in
# the hiddenimports of the spec.
MCP_MODULES = ("mcp_catalog", "mcp_install")


def _spec_tree() -> ast.Module:
    """The spec parsed with the parser of the standard library.

    The spec is Python, so it is read with the parser and not with a
    grep: a grep would also find a name written in a comment.
    """
    return ast.parse(SPEC.read_text(encoding="utf-8"))


def _declared(list_name: str) -> list[str]:
    """The names the spec declares in the given list."""
    for node in ast.walk(_spec_tree()):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == list_name
            for target in node.targets
        ):
            if not isinstance(node.value, ast.List):
                pytest.fail(list_name + " of the spec is not a list")
            return [
                element.value
                for element in node.value.elts
                if isinstance(element, ast.Constant)
                and isinstance(element.value, str)
            ]
    pytest.fail("the spec has no " + list_name + " list")


def _connector_modules() -> list[str]:
    """The names of the connector modules of the token package.

    ``__init__.py`` is the package itself: PyInstaller always bundles it
    and it is not a connector.
    """
    return sorted(
        path.stem for path in CONNECTORS.glob("*.py") if path.stem != "__init__"
    )


def _hidden_imports() -> set[str]:
    """Every module name the spec hands to PyInstaller."""
    names = set()
    for node in ast.walk(_spec_tree()):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.startswith("ops_dashboard.")
        ):
            names.add(node.value)
    return names


def test_the_spec_declares_the_connector_modules() -> None:
    """The list exists and is not empty: a build without it ships nothing."""
    declared = _declared(CONNECTOR_LIST)
    assert declared, CONNECTOR_LIST + " of the spec is empty"
    assert len(_connector_modules()) > 40, (
        "the connectors folder has far fewer modules than expected: the "
        "glob of the test does not see the package")


def test_every_connector_module_is_in_the_spec() -> None:
    """The frozen app has to carry every connector of the package."""
    declared = set(_declared(CONNECTOR_LIST))
    missing = [
        "ops_dashboard.connectors_token." + name
        for name in _connector_modules()
        if "ops_dashboard.connectors_token." + name not in declared
    ]
    assert not missing, (
        "these connector modules are not in the hiddenimports of "
        + SPEC.name + ": the installed app would lose them -> "
        + str(missing))


def test_the_spec_names_no_connector_that_does_not_exist() -> None:
    """A name in the list that is not a module is a typo, not a module."""
    declared = set(_declared(CONNECTOR_LIST))
    modules = set(_connector_modules())
    unknown = [
        name
        for name in sorted(declared)
        if not name.startswith("ops_dashboard.connectors_token.")
        or name.split(".", 2)[2] not in modules
    ]
    assert not unknown, (
        "these names of " + CONNECTOR_LIST
        + " are not connector modules -> " + str(unknown))


def test_the_connector_list_is_sorted_and_has_no_duplicates() -> None:
    """Sorted and without repetitions: a new connector is one added line."""
    declared = _declared(CONNECTOR_LIST)
    assert declared == sorted(declared), (
        CONNECTOR_LIST + " of the spec is not sorted alphabetically")
    assert len(declared) == len(set(declared)), (
        CONNECTOR_LIST + " of the spec has a repeated module")


@pytest.mark.parametrize("module", MCP_MODULES)
def test_the_mcp_modules_are_in_the_hidden_imports(module: str) -> None:
    """The catalogue and its installer are reached by a name."""
    name = "ops_dashboard." + module
    assert (PACKAGE / (module + ".py")).is_file(), (
        "ops_dashboard/" + module + ".py does not exist")
    assert name in _hidden_imports(), (
        name + " is not in the hiddenimports of the spec: the installed app "
        "would lose it")
    assert name in set(_declared(PACKAGE_LIST)), (
        name + " is not in " + PACKAGE_LIST + " of the spec: the frozen app "
        "would lose the MCP catalogue")


def test_the_lists_reach_the_hidden_imports_of_the_build() -> None:
    """A list that is not used by the build is a list that ships nothing."""
    for node in ast.walk(_spec_tree()):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "hidden"
            for target in node.targets
        ):
            used = set()
            for child in ast.walk(node.value):
                if isinstance(child, ast.Name):
                    used.add(child.id)
            for list_name in (CONNECTOR_LIST, PACKAGE_LIST):
                assert list_name in used, (
                    "the hiddenimports of the build do not use " + list_name)
            return
    pytest.fail("the spec has no hiddenimports list")


def test_the_build_fails_loudly_when_the_connectors_are_missing() -> None:
    """The collection of the sub-package is guarded, not hoped for.

    ``collect_submodules`` returns an empty list — without raising — when
    the package is not found, so the build would ship a binary with zero
    connectors and say nothing about it.
    """
    src = SPEC.read_text(encoding="utf-8")
    assert 'collect_submodules("ops_dashboard.connectors_token")' in src, (
        "the spec does not collect the sub-package of the connectors: a "
        "connector added later and forgotten in the list would be lost")
    assert "assert _token_submodules" in src, (
        "the spec collects the connectors and ignores the result: an empty "
        "collection means a binary with no connectors, and the build says OK")
