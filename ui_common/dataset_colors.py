"""Stable palette helpers for dataset annotations shown in selector UI."""

from __future__ import annotations

import hashlib

from PySide6.QtGui import QColor


def dataset_color(dataset_id: str) -> QColor:
    """Return a stable, readable hue derived only from ``dataset_id``.

    A cryptographic digest avoids Python's process-randomised ``hash`` and keeps
    the same dataset visually consistent across sessions and machines.
    """

    identity = str(dataset_id or "").strip().encode("utf-8")
    digest = hashlib.sha256(identity).digest()
    hue = int.from_bytes(digest[:4], "big") / 2**32
    # Keep blue/violet as readable as warmer hues on dark imagery. Small
    # saturation/lightness variations avoid limiting identities to 360 colors.
    saturation = 0.62 + 0.18 * digest[4] / 255
    lightness = 0.58 + 0.07 * digest[5] / 255
    return QColor.fromHslF(hue, saturation, lightness)
