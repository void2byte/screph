"""Independent, authored Qt holdout scenes; no matcher imports or evaluation.

Run from the project venv with --output-dir .tmp-py/gui1-holdout.
Truth is constructed from component identities and placements before rendering.
All artwork is vector QPainter work. Templates and scenes use separate widgets
and render calls; no image copying, cropping, external assets or dev helpers.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import random

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"
os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "0"

import numpy as np
import PySide6
from PySide6.QtCore import QPointF, QRectF, Qt, qVersion
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget


VERSION = "1.0.0"
SEED = 8102026
SCENE_SIZE = (720, 420)
SIZES = {"ribbon_chip": (176, 64), "split_badge": (152, 88)}
PALETTES = {
    "light": dict(bg="#e9e4d8", panel="#faf7ef", line="#b2aa99",
                  ink="#354753", accent="#247d86", detail="#d39b45"),
    "dark": dict(bg="#1e2930", panel="#293943", line="#526875",
                 ink="#e1e5de", accent="#57bac0", detail="#ddae69"),
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bgr_pixels(image: QImage) -> np.ndarray:
    """Explicit contiguous H,W,3 BGR uint8; exclude QImage row padding."""
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(
        rgb.height(), rgb.bytesPerLine())
    pixels = rows[:, :rgb.width() * 3].reshape(rgb.height(), rgb.width(), 3)
    return np.ascontiguousarray(pixels[:, :, ::-1])


class Component(QWidget):
    def __init__(self, family: str, theme: str, variant: str, scale: float,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.family, self.theme, self.variant, self.scale = family, theme, variant, scale
        width, height = SIZES[family]
        self.resize(round(width * scale), round(height * scale))
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setObjectName(f"{family}_{variant}")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.scale, self.scale)
        c = PALETTES[self.theme]
        p.fillRect(QRectF(0, 0, *SIZES[self.family]), QColor(c["panel"]))
        p.setPen(QPen(QColor(c["line"]), 1.2))
        p.setBrush(QColor(c["panel"]))
        if self.family == "ribbon_chip":
            self.ribbon(p, c)
        else:
            self.badge(p, c)
        p.end()

    def ribbon(self, p, c):
        p.drawRoundedRect(QRectF(1, 1, 174, 62), 9, 9)
        p.setPen(Qt.PenStyle.NoPen)
        accent = QColor(c["accent"])
        if self.variant == "target_muted":
            accent = accent.lighter(120) if self.theme == "dark" else accent.lighter(110)
        p.setBrush(accent)
        # A cut ribbon and an inset diamond form the semantic identity.
        tip = 38 if self.variant != "reverse_cut" else 15
        p.drawPolygon(QPolygonF([QPointF(12, 11), QPointF(48, 11),
                                 QPointF(48, 53), QPointF(tip, 43), QPointF(12, 53)]))
        p.setBrush(QColor(c["panel"]))
        center = 29 if self.variant != "shifted_seal" else 40
        p.drawPolygon(QPolygonF([QPointF(center, 19), QPointF(center + 7, 26),
                                 QPointF(center, 33), QPointF(center - 7, 26)]))
        p.setBrush(QColor(c["ink"]))
        for y, width in [(17, 87), (27, 63), (37, 76)]:
            p.drawRoundedRect(QRectF(63, y, width, 3), 1.5, 1.5)
        p.setBrush(QColor(c["detail"]))
        count = 3 if self.variant != "two_markers" else 2
        for i in range(count):
            p.drawEllipse(QRectF(64 + i * 11, 48, 5, 5))

    def badge(self, p, c):
        p.drawRoundedRect(QRectF(1, 1, 150, 86), 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        accent = QColor(c["accent"])
        if self.variant == "target_muted":
            accent = accent.darker(115) if self.theme == "dark" else accent.lighter(112)
        p.setBrush(accent)
        p.drawRoundedRect(QRectF(9, 9, 52, 70), 8, 8)
        p.setPen(QPen(QColor(c["panel"]), 3.5, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if self.variant == "cross_symbol":
            p.drawLine(QPointF(24, 32), QPointF(46, 55))
            p.drawLine(QPointF(46, 32), QPointF(24, 55))
        else:
            path = QPainterPath(QPointF(23, 43))
            path.lineTo(32, 53)
            path.lineTo(48, 31 if self.variant != "short_tick" else 47)
            p.drawPath(path)
        p.setPen(QPen(QColor(c["line"]), 1))
        p.drawLine(QPointF(69, 14), QPointF(69, 74))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["ink"]))
        for y, width in [(23, 58), (34, 43), (45, 53)]:
            p.drawRoundedRect(QRectF(79, y, width, 3), 1.5, 1.5)
        p.setBrush(QColor(c["detail"]))
        if self.variant == "square_status":
            p.drawRect(QRectF(81, 62, 9, 9))
        else:
            p.drawEllipse(QRectF(81, 62, 9, 9))
        p.setBrush(QColor(c["line"]))
        p.drawRoundedRect(QRectF(97, 65, 31, 3), 1.5, 1.5)


def plan_scene(family: str, theme: str, scale: float, kind: str, rng) -> dict:
    """Identity and half-open physical rectangles exist before any pixels."""
    scene_id = f"holdout_{family}_{theme}_{round(scale * 100)}_{kind}"
    target_identity = f"{family}:ribbon-diamond-three" if family == "ribbon_chip" else f"{family}:tick-round-status"
    variants = ("reverse_cut", "shifted_seal", "two_markers") if family == "ribbon_chip" else (
        "cross_symbol", "short_tick", "square_status")
    target_variants = {"positive": ["target"], "no_match": [],
                       "duplicate": ["target", "target_muted"]}[kind]
    # Placement jitter is author-seeded, independent of pixels and algorithms.
    slots = [(270 + rng.choice((-12, 0, 12)), 113), (472, 238),
             (264, 305), (474, 113), (38, 276)]
    objects = []
    for index, variant in enumerate(target_variants + list(variants)):
        x, y = slots[index]
        width, height = SIZES[family]
        target = variant in ("target", "target_muted")
        objects.append(dict(
            instance_id=f"{scene_id}:component-{index + 1}",
            component_identity=target_identity if target else f"{family}:{variant}",
            role="target" if target else "distractor", variant=variant,
            logical_xyxy=[x, y, x + width, y + height], scale=scale,
            bbox_xyxy=[round(v * scale) for v in (x, y, x + width, y + height)],
        ))
    return dict(id=scene_id, family=family, split="holdout", theme=theme,
                dpi_percent=round(scale * 100), scale=scale, kind=kind,
                template_component_identity=target_identity, template_scale=1.0,
                target_count=len(target_variants), objects=objects,
                targets=[o for o in objects if o["role"] == "target"],
                source_size=[round(v * scale) for v in SCENE_SIZE],
                template_size=list(SIZES[family]),
                source_rendered_separately=True)


class Scene(QWidget):
    def __init__(self, plan):
        super().__init__()
        self.plan = plan
        self.resize(*plan["source_size"])
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.components = []
        for obj in plan["objects"]:
            component = Component(plan["family"], plan["theme"], obj["variant"],
                                  obj["scale"], self)
            x1, y1, x2, y2 = obj["bbox_xyxy"]
            component.setGeometry(x1, y1, x2 - x1, y2 - y1)
            self.components.append(component)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.plan["scale"], self.plan["scale"])
        c = PALETTES[self.plan["theme"]]
        p.fillRect(QRectF(0, 0, *SCENE_SIZE), QColor(c["bg"]))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["panel"]))
        # Two different independently authored workspace compositions.
        if self.plan["family"] == "ribbon_chip":
            p.drawRoundedRect(QRectF(21, 26, 198, 223), 17, 17)
            p.drawRoundedRect(QRectF(244, 25, 453, 58), 13, 13)
            p.setBrush(QColor(c["accent"]))
            p.drawRoundedRect(QRectF(39, 48, 86, 9), 4, 4)
            p.setBrush(QColor(c["line"]))
            for i in range(5):
                p.drawRoundedRect(QRectF(39, 88 + i * 28, 142 - i * 9, 5), 2, 2)
        else:
            p.drawRoundedRect(QRectF(21, 24, 678, 57), 15, 15)
            p.drawRoundedRect(QRectF(22, 100, 194, 141), 15, 15)
            p.setBrush(QColor(c["detail"]))
            p.drawEllipse(QRectF(41, 122, 37, 37))
            p.setBrush(QColor(c["line"]))
            for i in range(4):
                p.drawRoundedRect(QRectF(42, 181 + i * 11, 139 - i * 18, 4), 2, 2)
        p.setBrush(QColor(c["line"]))
        for i in range(6):
            p.drawRoundedRect(QRectF(274 + i * 58, 48, 37, 6), 3, 3)
        p.end()


def render(widget: QWidget) -> QImage:
    widget.ensurePolished()
    assert not widget.isVisible()
    assert not widget.testAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    image = QImage(widget.size(), QImage.Format.Format_RGB32)
    image.fill(QColor("#000000"))
    painter = QPainter(image)
    widget.render(painter, QPointF(0, 0).toPoint())
    painter.end()
    assert widget.windowHandle() is None, "Renderer must never create native windows"
    return image


def save_artifact(image, path):
    assert image.save(str(path), "PNG")
    pixels = bgr_pixels(image)
    return dict(file=path.name, file_sha256=digest(path.read_bytes()),
                pixel_sha256=digest(pixels.tobytes(order="C")),
                shape=list(pixels.shape), dtype="uint8", channels="BGR")


def validate_manifest(manifest, output_dir):
    scenes = manifest["scenes"]
    assert len(scenes) == len({s["id"] for s in scenes}) == 36
    assert Counter(s["kind"] for s in scenes) == dict(positive=12, no_match=12, duplicate=12)
    assert Counter(s["family"] for s in scenes) == dict(ribbon_chip=18, split_badge=18)
    expected_ids = {f"holdout_{f}_{t}_{d}_{k}" for f in SIZES for t in PALETTES
                    for d in (100, 150, 200) for k in ("positive", "no_match", "duplicate")}
    assert {s["id"] for s in scenes} == expected_ids
    for scene in scenes:
        targets = [o for o in scene["objects"] if o["role"] == "target"]
        assert len(targets) == scene["target_count"] == {"positive": 1, "no_match": 0, "duplicate": 2}[scene["kind"]]
        assert all(o["component_identity"] == scene["template_component_identity"] for o in targets)
        assert all(o["component_identity"] != scene["template_component_identity"]
                   for o in scene["objects"] if o["role"] == "distractor")
        width, height = scene["source_size"]
        for obj in scene["objects"]:
            x1, y1, x2, y2 = obj["bbox_xyxy"]
            assert 0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height
            assert obj["bbox_xyxy"] == [round(v * scene["scale"]) for v in obj["logical_xyxy"]]
        for artifact, size in ((scene["source"], scene["source_size"]),
                               (scene["template"], scene["template_size"])):
            path = output_dir / artifact["file"]
            assert digest(path.read_bytes()) == artifact["file_sha256"]
            pixels = bgr_pixels(QImage(str(path)))
            assert list(pixels.shape) == artifact["shape"] == [size[1], size[0], 3]
            assert digest(pixels.tobytes(order="C")) == artifact["pixel_sha256"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    assert app.platformName() == "offscreen"
    rng = random.Random(SEED)
    plans = [plan_scene(family, theme, scale, kind, rng)
             for family in SIZES for theme in PALETTES for scale in (1.0, 1.5, 2.0)
             for kind in ("positive", "no_match", "duplicate")]
    # Freeze all identities and coordinates in memory before the first render.
    manifest = dict(
        schema_version=1, generator="holdout_qt.py", generator_version=VERSION,
        generator_sha256=digest(Path(__file__).read_bytes()), seed=SEED,
        versions=dict(qt=qVersion(), pyside6=PySide6.__version__, numpy=np.__version__),
        platform="offscreen", native_windows_created=False,
        provenance="Project-authored vector artwork; no external fonts, images, icons or dev fixtures.",
        scope="Small authored holdout set; does not represent all real applications.",
        authorship_independent_of_matcher=True, truth_defined_before_render=True,
        bbox_convention="half-open physical source pixels [x1,y1,x2,y2]",
        pixel_hash_spec="SHA256 of C-contiguous H,W,3 BGR uint8 bytes, no padding",
        family_split={family: "holdout" for family in SIZES},
        counts=dict(scenes=36, pngs=72, positive=12, no_match=12, duplicate=12),
        scenes=plans,
    )
    for plan in plans:
        source_widget = Scene(plan)
        template_widget = Component(plan["family"], plan["theme"], "target", 1.0)
        plan["source"] = save_artifact(render(source_widget), args.output_dir / f"{plan['id']}_source.png")
        plan["template"] = save_artifact(render(template_widget), args.output_dir / f"{plan['id']}_template.png")
        for component in source_widget.components:
            assert component.windowHandle() is None
        source_widget.deleteLater()
        template_widget.deleteLater()
    validate_manifest(manifest, args.output_dir)
    serialized = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (args.output_dir / "manifest.json").write_text(serialized, encoding="utf-8")
    Path(__file__).with_name("holdout_manifest.json").write_text(serialized, encoding="utf-8")
    print(json.dumps(dict(validated=True, **manifest["counts"], platform=app.platformName(),
                          native_windows_created=False, generator_sha256=manifest["generator_sha256"])))


if __name__ == "__main__":
    main()
