"""The relative paths of the product, in the same form on every platform.

The vault, the skills and the notes of the agent are addressed with "/",
the way the vault itself writes them: a note of a project is
"projects/alex/architecture.md" on macOS and on Windows alike. The
separator is normalised here, where the path is read and written, and never
in the tests: a path that is stored, that is sent to a model or that is
written in a document is the same string on every platform.

Windows writes "projects\\alex\\architecture.md" when a path is built with
``str()``: that string is not the path of the vault, and it does not match
the links of the notes, the names of the projects or the rows of the
database.
"""
from __future__ import annotations

from pathlib import PurePath


def relative(path: PurePath, root: PurePath) -> str:
    """The path of ``path`` inside ``root``, with "/" as the separator.

    It raises ``ValueError`` when the path is not inside the root, exactly
    like ``Path.relative_to`` does.
    """
    return path.relative_to(root).as_posix()


def posix(path: PurePath) -> str:
    """The path itself, with "/" as the separator."""
    return path.as_posix()
