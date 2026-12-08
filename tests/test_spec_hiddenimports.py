"""The desktop build has to carry every module of the package.

The frozen app (the Tauri sidecar, built with PyInstaller from
``desktop/conductloop_server.spec``) is only as complete as the
``hiddenimports`` of that spec: the analyser of PyInstaller traces the
imports it can read in the source, and the route modules, the connectors
and the skills register themselves with a string import, so they are
invisible to it. A module that is missing from the list is a module that
is missing from the installed app, and the app does not say so: it simply
does not have the feature.

So the list of the modules of the package in the spec is complete, and this
file keeps it complete: a new module that is not in the spec fails here,
in CI, instead of in the hands of a user.

    pytest tests/test_spec_hiddenimports.py -v
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "desktop" / "conductloop_server.spec"
PACKAGE = ROOT / "ops_dashboard"

# The name of the list of the spec that holds the modules of the package.
LIST_NAME = "PACKAGE_MODULES"

# The two modules of the package that are not part of the list:
# __init__.py is the package itself (PyInstaller always bundles it) and
# __main__.py is the entry point of `python -m ops_dashboard` (the frozen
# app is started by desktop/server_entry.py, not by the package).
EXCLUDED = {"__init__", "__main__"}


def _spec_tree() -> ast.Module:
    """The spec parsed with the parser of the standard library.

    The spec is Python, so it is read with the parser and not with a grep:
    a grep would also find a name written in a comment.
    """
    return ast.parse(SPEC.read_text(encoding="utf-8"))


def _package_modules() -> list[str]:
    """The names of the top-level modules of the package."""
    return sorted(
        path.stem for path in PACKAGE.glob("*.py") if path.stem not in EXCLUDED
    )


def _declared_modules() -> list[str]:
    """The module names the spec declares in its list of the package."""
    for node in ast.walk(_spec_tree()):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == LIST_NAME
            for target in node.targets
        ):
            if not isinstance(node.value, ast.List):
                pytest.fail(f"{LIST_NAME} of the spec is not a list")
            return [
                element.value
                for element in node.value.elts
                if isinstance(element, ast.Constant)
                and isinstance(element.value, str)
            ]
    pytest.fail(f"the spec has no {LIST_NAME} list")


def test_the_spec_declares_the_modules_of_the_package() -> None:
    """The list exists and is not empty: a build without it ships nothing."""
    assert _declared_modules(), f"{LIST_NAME} of the spec is empty"
    assert len(_package_modules()) > 50, (
        "the package has far fewer modules than expected: the glob of the "
        "test does not see the package")


def test_every_module_of_the_package_is_in_the_spec() -> None:
    """The frozen app has to carry every module of the package."""
    declared = set(_declared_modules())
    missing = [
        name for name in _package_modules()
        if f"ops_dashboard.{name}" not in declared
    ]
    assert not missing, (
        "these modules of the package are not in the hiddenimports of "
        f"{SPEC.name}: the installed app would lose them -> {missing}")


def test_the_spec_names_no_module_that_does_not_exist() -> None:
    """A name in the list that is not a module is a typo, not a module."""
    declared = set(_declared_modules())
    modules = _package_modules()
    unknown = [
        name for name in sorted(declared)
        if not name.startswith("ops_dashboard.")
        or name.split(".", 1)[1] not in modules
    ]
    assert not unknown, (
        f"these names of {LIST_NAME} are not modules of the package -> {unknown}")


def test_the_list_is_sorted_and_has_no_duplicates() -> None:
    """Sorted and without repetitions: a new module is one added line."""
    declared = _declared_modules()
    assert declared == sorted(declared), (
        f"{LIST_NAME} of the spec is not sorted alphabetically")
    assert len(declared) == len(set(declared)), (
        f"{LIST_NAME} of the spec has a repeated module")


def test_the_list_reaches_the_hidden_imports_of_the_build() -> None:
    """A list that is not used by the build is a list that ships nothing."""
    for node in ast.walk(_spec_tree()):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "hidden"
            for target in node.targets
        ):
            used = any(
                isinstance(child, ast.Name) and child.id == LIST_NAME
                for child in ast.walk(node.value)
            )
            assert used, (
                f"the hiddenimports of the build do not use {LIST_NAME}")
            return
    pytest.fail("the spec has no hiddenimports list")
