"""Clipboard and CSV serialization for explicitly layered line profiles."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QClipboard, QGuiApplication

from screen_selector.selector.domain.line_profile import LineProfile


def profile_tsv(profile: LineProfile) -> str:
    return _serialize_profile(profile, delimiter="\t")


def profile_csv(profile: LineProfile) -> str:
    return _serialize_profile(profile, delimiter=",")


def copy_profile(
    profile: LineProfile,
    *,
    clipboard: QClipboard | None = None,
) -> None:
    target = clipboard or QGuiApplication.clipboard()
    if target is None:
        raise RuntimeError("Qt clipboard is unavailable.")
    mime = QMimeData()
    tsv = profile_tsv(profile)
    mime.setText(tsv)
    mime.setData("text/tab-separated-values", tsv.encode("utf-8"))
    mime.setData("text/csv", profile_csv(profile).encode("utf-8"))
    target.setMimeData(mime, QClipboard.Mode.Clipboard)


def write_profile_csv(profile: LineProfile, path: str | Path) -> None:
    target = Path(path)
    target.write_text(profile_csv(profile), encoding="utf-8", newline="")


def _serialize_profile(profile: LineProfile, *, delimiter: str) -> str:
    if not profile.available:
        raise ValueError("A sampled line profile is required.")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
    writer.writerow(
        (
            "distance_px",
            "x",
            "y",
            "red",
            "green",
            "blue",
            "luminance",
            "sampled_layer",
            "source_ref",
        )
    )
    for row in zip(
        profile.distance,
        profile.x,
        profile.y,
        profile.red,
        profile.green,
        profile.blue,
        profile.luminance,
    ):
        distance, x, y, red, green, blue, luminance = row
        writer.writerow(
            (
                f"{distance:.4f}",
                x,
                y,
                red,
                green,
                blue,
                f"{luminance:.4f}",
                profile.sampled_layer,
                profile.source_ref,
            )
        )
    return stream.getvalue()
