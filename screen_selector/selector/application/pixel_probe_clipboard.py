"""Clipboard serialization for selector pixel probes."""

from __future__ import annotations

import json

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QClipboard, QGuiApplication

from screen_selector.selector.domain.pixel_probe import PixelProbe


PIXEL_PROBE_MIME = "application/x-screph-pixel-probe+json"


def probe_plain_text(probe: PixelProbe) -> str:
    if not probe.available or not probe.inside_image or probe.rgba is None:
        raise ValueError(
            "A valid in-image pixel probe is required for copying."
        )
    r, g, b, alpha = probe.rgba
    hue, saturation, value = probe.hsv_degrees or (0, 0, 0)
    source = probe.source_ref or "SRC"
    return (
        f"x={probe.x} y={probe.y} rgb=({r},{g},{b}) "
        f"hsv=({hue}deg,{saturation}%,{value}%) hex={probe.hex_color} "
        f"alpha={alpha} source={source}"
    )


def probe_tsv(probe: PixelProbe) -> str:
    if not probe.available or not probe.inside_image or probe.rgba is None:
        raise ValueError(
            "A valid in-image pixel probe is required for copying."
        )
    r, g, b, alpha = probe.rgba
    hue, saturation, value = probe.hsv_degrees or (0, 0, 0)
    source = probe.source_ref or "SRC"
    return (
        "x\ty\tr\tg\tb\talpha\thex\th\ts_percent\tv_percent\tsource\n"
        f"{probe.x}\t{probe.y}\t{r}\t{g}\t{b}\t{alpha}\t{probe.hex_color}\t"
        f"{hue}\t{saturation}\t{value}\t{source}"
    )


def build_probe_mime_data(probe: PixelProbe) -> QMimeData:
    mime = QMimeData()
    mime.setText(probe_plain_text(probe))
    mime.setData("text/tab-separated-values", probe_tsv(probe).encode("utf-8"))
    mime.setData(
        PIXEL_PROBE_MIME,
        json.dumps(
            probe.to_payload(),
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8"),
    )
    return mime


def copy_probe(
    probe: PixelProbe,
    *,
    clipboard: QClipboard | None = None,
) -> None:
    target = clipboard or QGuiApplication.clipboard()
    if target is None:
        raise RuntimeError("Qt clipboard is unavailable.")
    target.setMimeData(build_probe_mime_data(probe), QClipboard.Mode.Clipboard)
