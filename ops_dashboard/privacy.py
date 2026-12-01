"""Privacy helpers: local paths and secrets never reach the history.

Two things must not travel with a piece of text that other people will read
(the git history of a repository, a commit message, the local learning log):

* the **absolute paths** of the machine — ``/Users/<name>/…``, ``/home/<name>/…``,
  ``C:\\Users\\<name>\\…``, ``\\\\server\\share\\…`` — they carry the name of the
  person and the shape of their machine;
* the **credentials** — they are credentials wherever they land.

Both are replaced here by a placeholder, so the text stays readable without
carrying anything personal. The paths are recognised by their *shape* (a home
directory, a Windows drive, a network share, ``~/``), never by a hard-coded
list of names: a relative path (``src/app.py``) and a URL (``/api/learning``)
are left alone on purpose.
"""
from __future__ import annotations

import re

from . import redact

PATH_PLACEHOLDER = "[path]"

# A local path:
#   /Users/<name>/...   /home/<name>/...   /root/...   /Volumes/<name>/...
#   C:\Users\...        C:/Users/...
#   ~/...
#   \\server\share\...
#
# The lookbehind keeps the URLs out: in "https://example.com/home/x" the "/home"
# is preceded by a letter, so it is not a path. The character class stops
# before the punctuation that usually follows a path in a sentence, and the
# first segment of a home directory (the user name) is always part of the
# match, so it never survives.
_LOCAL_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:"
    r"/(?:Users|home|root|Volumes)(?:/[^\s\"'<>)\]},;:]*)?"
    r"|[A-Za-z]:[\\/][^\s\"'<>)\]},;:]*"
    r"|~/(?:[^\s\"'<>)\]},;:]*)"
    r"|\\\\[^\s\\\"'<>)\]},;:]+\\[^\s\"'<>)\]},;:]*"
    r")",
    re.IGNORECASE,
)


def strip_local_paths(text: str | None) -> str:
    """The text with every local path replaced by ``[path]``."""
    if not text:
        return ""
    return _LOCAL_PATH_RE.sub(PATH_PLACEHOLDER, str(text))


def scrub(text: str | None) -> str:
    """The text without local paths and without credentials."""
    if not text:
        return ""
    return strip_local_paths(redact.redact_secrets(str(text)))


def one_line(text: str | None) -> str:
    """The text in a single line: the newlines and the repeated spaces go."""
    if not text:
        return ""
    return " ".join(str(text).split())


def shorten(text: str | None, max_len: int) -> str:
    """The text in one clean line of at most ``max_len`` characters.

    A text that does not fit is cut at a word boundary (never in the middle of
    a word when there is one) and ends with an ellipsis, so the reader knows
    there was more.
    """
    clean = one_line(text)
    if max_len <= 0 or len(clean) <= max_len:
        return clean
    cut = clean[:max_len].rstrip()
    space = cut.rfind(" ")
    if space >= max_len // 2:
        cut = cut[:space].rstrip()
    if len(cut) > max_len - 1:
        cut = cut[:max_len - 1].rstrip()
    return (cut + "…") if cut else clean[:max_len]
