"""Message texts in the language of the host program, without a Qt dependency.

Modules that also run in scripts, services and generated programs cannot import
Qt to translate an error text. ``translate`` uses the translator of the host
program when Qt is already loaded there and returns the source text otherwise.
"""

from __future__ import annotations

import sys


def translate(context: str, text: str) -> str:
    """Return ``text`` in the language selected in the host program.

    Both arguments must be literals at the call, otherwise ``lupdate`` does not
    extract the message. Put values in with ``.format(...)`` after the call. Do
    not call it while a module is imported: the language is not selected yet.
    """
    if not text:
        return text
    qt = sys.modules.get("PySide6.QtCore")
    application = getattr(qt, "QCoreApplication", None)
    return text if application is None else application.translate(context, text)


def QT_TRANSLATE_NOOP(context: str, text: str) -> str:  # noqa: N802 - name known to lupdate
    """Mark a literal of a module-level table; ``translate`` it where it is shown."""
    return text
