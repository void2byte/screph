"""Words of the program on a control, told apart from names that a person gave.

A tab may be named after a project and a menu command after a file. Only text that
the shipped translation catalogs contain, as a source or as a translation, is the
program's own. Everything else, including a caption with a number or a name inserted
into it, gives no caption.
"""

from __future__ import annotations

from functools import lru_cache
import mmap
import re
import struct

from utils.app_paths import get_resource_file

from .contracts import MAX_CAPTION

# Records of a compiled Qt catalog: a tag, a length and the text itself.
_TRANSLATION, _SOURCE = 3, 6


def _record(tag: int, data: bytes) -> bytes:
    return struct.pack(">BI", tag, len(data)) + data


def _in_catalogs(text: str) -> bool:
    records = _record(_SOURCE, text.encode("utf-8")), _record(_TRANSLATION, text.encode("utf-16-be"))
    for path in sorted(get_resource_file("i18n").glob("*_auto.qm")):
        # Mapped only for the search: a mapped file cannot be replaced by an update.
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as catalog:
            if any(catalog.find(record) >= 0 for record in records):
                return True
    return False


def _visible(text: str) -> str:
    text = re.sub(r"\(&\w\)", "", text)  # The mnemonic form of Asian translations.
    return " ".join(re.sub(r"&(.)", r"\1", text).split())


@lru_cache(maxsize=256)
def program_caption(text: str) -> str | None:
    """The visible one-line caption, or None when the text is not the program's own."""
    text = text.partition("\t")[0]  # A menu command carries its shortcut after a tab.
    caption = _visible(text)
    if not 1 <= len(caption) <= MAX_CAPTION or not caption.isprintable():
        return None
    try:
        return caption if any(_in_catalogs(value) for value in dict.fromkeys((text, caption))) else None
    except (OSError, ValueError):
        return None
