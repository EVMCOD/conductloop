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

import os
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


def name(path: str) -> str:
    """The last part of a path, whatever separator it was written with.

    A path of the disk is written with "/" by the product and with "\\" by
    Windows, and the name of the file is the same either way: a title made
    of "C:\\Users\\ana\\architecture.md" is not a title, it is a path.
    """
    text = str(path).replace("\\", "/").rstrip("/")
    return text.rsplit("/", 1)[-1]


def is_under(root: str, path: str, *, flavour=os.path) -> bool:
    """Is this path under that root? The spelling is the platform's.

    A path of Windows is "C:\\vault\\repo\\a.md" and one of macOS is
    "/srv/repo/a.md": the separator, the case and the way the root
    was written are the business of the platform, not of the product. The
    comparison is made with the rules of the platform (``os.path.normcase``
    and its separator), so a repository path written with "/" still owns
    its files on Windows — and a file of "/repo" is not a file of
    "/repo-two".

    ``flavour`` is the module that holds the rules of the platform
    (``posixpath`` or ``ntpath``); it is a parameter so that the answer of
    Windows can be proved on any machine.
    """
    root_n = flavour.normcase(str(root)).rstrip("/" + flavour.sep)
    if not root_n:
        return False
    path_n = flavour.normcase(str(path))
    return path_n == root_n or path_n.startswith(root_n + flavour.sep)
