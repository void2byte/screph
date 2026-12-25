"""Generate Screph SVG, PNG and Windows icons from assets/branding/logo.svg.

Run with the project venv; --website-root optionally updates website assets.
No application or installer build is performed.
"""
from __future__ import annotations

import argparse
import copy
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET

from PIL import Image
from PySide6.QtCore import QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
NS = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", NS[1:-1])
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def variant(source: ET.Element, *, text: bool, animated: bool) -> bytes:
    svg = copy.deepcopy(source)
    for parent in list(svg.iter()):
        for child in list(parent):
            tag = child.tag.removeprefix(NS)
            if (not text and tag == "text") or (not animated and tag in {"animate", "animateTransform", "animateMotion", "set"}):
                parent.remove(child)
    if not text:
        # Header monitor bounds: x=34.25..70.75, y=31.75..67.5.
        svg.set("viewBox", "30 28 45 45")
        svg.set("width", "256")
        svg.set("height", "256")
    ET.indent(svg)
    return ET.tostring(svg, encoding="utf-8", xml_declaration=True) + b"\n"


def render(svg: Path, png: Path, width: int, height: int) -> None:
    renderer = QSvgRenderer(str(svg))
    if not renderer.isValid():
        raise ValueError(f"Invalid SVG: {svg}")
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    if not image.save(str(png)):
        raise RuntimeError(f"Could not save {png}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--website-root", type=Path)
    args = parser.parse_args()
    app = QGuiApplication.instance() or QGuiApplication([])
    brand = ROOT / "assets/branding"
    source = ET.parse(brand / "logo.svg").getroot()
    outputs = (("logo-static.svg", True, False), ("logo-mark.svg", False, True), ("logo-mark-static.svg", False, False))
    for name, text, animated in outputs:
        (brand / name).write_bytes(variant(source, text=text, animated=animated))
    mark = brand / "logo-mark-static.svg"
    shutil.copyfile(mark, ROOT / "assets/app_icon.svg")
    render(mark, ROOT / "assets/app_icon_256.png", 256, 256)
    render(mark, ROOT / "assets/custom_icon.png", 256, 256)
    render(mark, brand / "logo-mark-static.png", 512, 512)
    render(brand / "logo-static.svg", brand / "logo-static.png", 608, 224)
    with Image.open(ROOT / "assets/app_icon_256.png") as image:
        image.save(ROOT / "assets/app_icon.ico", sizes=[(size, size) for size in SIZES])
    shutil.copyfile(ROOT / "assets/app_icon.ico", ROOT / "assets/custom_icon.ico")
    for suffix in ("ico", "png"):
        shutil.copyfile(ROOT / f"assets/custom_icon.{suffix}", ROOT / f"installer/config/custom_icon.{suffix}")
    if args.website_root:
        static = args.website_root.resolve() / "src/static"
        for name in ("logo.svg", *(item[0] for item in outputs), "logo-static.png", "logo-mark-static.png"):
            shutil.copyfile(brand / name, static / "images" / name)
        shutil.copyfile(mark, static / "favicon.svg")
        shutil.copyfile(ROOT / "assets/app_icon.ico", static / "favicon.ico")
        render(mark, static / "apple-touch-icon.png", 180, 180)
    print("Generated static/animated SVG variants, transparent PNGs, multi-size ICO and installer icons.")


if __name__ == "__main__":
    main()
