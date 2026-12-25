"""Regenerate approved SVG/ICO resources; run from the repository root.

    .venv/Scripts/python.exe -m scripts.dev.generate_ui_icons
    .venv/Scripts/pyside6-rcc.exe assets/icons.qrc -o assets/icons_rc.py

The runtime palette-aware QIcon engine and these static resources use the same
finite artwork catalog. No image service or additional dependency is needed.
"""

from io import BytesIO
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from ui_common.icon_artwork import SEMANTIC_COLORS, svg_bytes
from ui_common.icon_catalog import ASSET_GLYPHS

ROOT = Path(__file__).resolve().parents[2]


def ico_bytes(svg: bytes) -> bytes:
    """PNG-backed ICO entries rendered independently at Windows shell sizes."""
    images = []
    renderer = QSvgRenderer(svg)
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise RuntimeError("Cannot encode app icon")
        images.append((size, bytes(data)))
    output = BytesIO()
    output.write(struct.pack("<HHH", 0, 1, len(images)))
    offset = 6 + len(images) * 16
    for size, data in images:
        output.write(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0,
                                 1, 32, len(data), offset))
        offset += len(data)
    for _, data in images:
        output.write(data)
    return output.getvalue()


def main():
    app = QApplication.instance() or QApplication([])
    qrc = ROOT / "assets/icons.qrc"
    tree = ET.parse(qrc)
    resource = tree.find("qresource")
    paths = {}
    for node in resource.findall("file"):
        if node.attrib["alias"].startswith("nav_"):
            node.attrib["alias"] = node.attrib["alias"].replace(".png", ".svg")
            node.text = node.text.replace(".png", ".svg")
        paths[node.attrib["alias"]] = node.text
    for alias, (glyph, semantic) in ASSET_GLYPHS.items():
        relative = paths.get(alias, "icons/" + alias)
        if alias not in paths:
            ET.SubElement(resource, "file", alias=alias).text = relative
        ink = SEMANTIC_COLORS.get(semantic, ("#353535",))[0]
        # These static resources can also be consumed without the Qt theme engine.
        if alias.startswith("action_") and glyph in {
            "event", "keyboard", "key", "text", "mouse", "click", "pointer_move",
            "scroll", "boundary_start", "boundary_end", "state", "release",
        } or alias in {"action_session_start.svg", "action_session_stop.svg"}:
            ink = "#f8fafc"
        data = svg_bytes(glyph, ink, SEMANTIC_COLORS["brand"][0])
        target = ROOT / "assets" / relative
        target.write_bytes(ico_bytes(data) if alias.endswith(".ico") else data)
    ET.indent(tree, space="    ")
    qrc.write_text('<!DOCTYPE RCC>\n' + ET.tostring(tree.getroot(), encoding="unicode") + '\n', encoding="utf-8")
    print(f"Generated {len(ASSET_GLYPHS)} resources (including two multi-size ICOs).")


if __name__ == "__main__":
    main()
