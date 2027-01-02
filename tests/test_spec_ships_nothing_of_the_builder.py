"""The installed app carries nothing of the machine that built it.

``collect_all("ops_dashboard")`` in ``desktop/conductloop_server.spec``
copies the install record of the app's own package into the bundle. That
record belongs to the checkout the build ran from: its ``direct_url.json``
names the folder of that checkout (so the home directory of whoever built
the release) and its version is the one of the last ``pip install -e``,
not the app's. Every user who installed the app received both.

So the spec drops that record before the analysis, and this file keeps it
that way. It reads the spec with the parser of the standard library and
never imports PyInstaller, so it runs fast and everywhere.

    pytest tests/test_spec_ships_nothing_of_the_builder.py -v
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "desktop" / "conductloop_server.spec"


def _tree() -> ast.Module:
    return ast.parse(SPEC.read_text(encoding="utf-8"))


def _own_metadata() -> re.Pattern[str]:
    """The pattern the spec uses for the app's own install record."""
    for node in _tree().body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "OWN_METADATA"):
            call = node.value
            assert isinstance(call, ast.Call) and call.args, "OWN_METADATA is not re.compile(...)"
            pattern = call.args[0]
            assert isinstance(pattern, ast.Constant) and isinstance(pattern.value, str)
            return re.compile(pattern.value)
    raise AssertionError("the spec has no OWN_METADATA pattern")


def _line_of(predicate) -> int:
    for node in _tree().body:
        if predicate(node):
            return node.lineno
    return -1


def test_the_pattern_names_the_app_record_and_nothing_else():
    own = _own_metadata()
    for dest in ("conductloop-1.2.27.dist-info",
                 "conductloop-1.2.53.dist-info",
                 "conductloop-1.2.53.dist-info/direct_url.json"):
        assert own.match(dest), dest
    for dest in ("ops_dashboard/web", "ops_dashboard/skills/packs",
                 "fastembed-0.7.3.dist-info", "onnxruntime-1.23.0.dist-info",
                 "huggingface_hub-0.35.0.dist-info", "conductloop_extra/readme.md"):
        assert not own.match(dest), dest


def test_the_record_leaves_the_bundle_after_the_analysis():
    """PyInstaller adds the record during the analysis (a version asked of
    importlib.metadata makes it collect the metadata on its own), so the
    filter has to run on ``a.datas``, after ``Analysis`` and before ``EXE``."""
    source = SPEC.read_text(encoding="utf-8")

    def drops_it(node: ast.stmt) -> bool:
        return (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Attribute)
                and node.targets[0].attr == "datas"
                and isinstance(node.value, ast.ListComp)
                and "OWN_METADATA" in (ast.get_source_segment(source, node.value) or ""))

    def calls(name: str):
        def check(node: ast.stmt) -> bool:
            return (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name) and node.value.func.id == name)
        return check

    drop, analysis, exe = _line_of(drops_it), _line_of(calls("Analysis")), _line_of(calls("EXE"))
    assert drop > 0, "the spec never filters a.datas with OWN_METADATA"
    assert analysis > 0 and exe > 0, "the spec has no Analysis or no EXE"
    assert analysis < drop < exe, "the record must be dropped after Analysis and before EXE"
    # Nothing puts data back between the filter and the executable.
    between = source.splitlines()[drop:exe - 1]
    assert not any(re.match(r"\s*a\.datas\s*(\+=|=)", line) for line in between)


def test_the_filter_keeps_every_other_entry():
    """``a.datas`` holds (destination, source, kind) entries."""
    own = _own_metadata()
    datas = [
        ("ops_dashboard/web/app.js", "/src/ops_dashboard/web/app.js", "DATA"),
        ("conductloop-1.2.27.dist-info/direct_url.json",
         "/venv/site-packages/conductloop-1.2.27.dist-info/direct_url.json", "DATA"),
        ("fastembed-0.7.3.dist-info/METADATA",
         "/venv/site-packages/fastembed-0.7.3.dist-info/METADATA", "DATA"),
        ("conductloop-1.2.53.dist-info\\RECORD", "C:\\venv\\conductloop-1.2.53.dist-info\\RECORD",
         "DATA"),
    ]
    kept = [e for e in datas if not own.match(str(e[0]).replace("\\", "/"))]
    assert kept == [datas[0], datas[2]]
