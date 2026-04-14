from pathlib import Path

from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QFileDialog

from screen_selector.cv.widgets.overlay import update_overlay
from vision.cv_store.svg import write_contours_svg, write_filled_svg


def export_svg(panel):
    if (
        not getattr(panel, "last_contours", None)
        or getattr(panel, "last_roi_rect", None) is None
    ):
        return
    base = panel.mw.canvas_view.base_pixmap
    if not base or base.isNull():
        return
    path, _ = QFileDialog.getSaveFileName(
        panel, panel.tr("Экспорт SVG"), "contours.svg", "SVG (*.svg)"
    )
    if not path:
        return
    write_contours_svg(
        panel.last_contours,
        int(panel.last_roi_rect.x()),
        int(panel.last_roi_rect.y()),
        base.width(),
        base.height(),
        Path(path),
        stroke_width=int(panel.stroke_width.value()),
    )


def export_mask_svg(panel):
    if (
        not getattr(panel, "last_contours", None)
        or getattr(panel, "last_roi_rect", None) is None
    ):
        return
    base = panel.mw.canvas_view.base_pixmap
    if not base or base.isNull():
        return
    path, _ = QFileDialog.getSaveFileName(
        panel, panel.tr("Экспорт Маски SVG"), "mask.svg", "SVG (*.svg)"
    )
    if not path:
        return
    fill = f"#{panel.color_r.value():02x}{panel.color_g.value():02x}{panel.color_b.value():02x}"
    write_filled_svg(
        panel.last_contours,
        int(panel.last_roi_rect.x()),
        int(panel.last_roi_rect.y()),
        base.width(),
        base.height(),
        Path(path),
        fill_color=fill,
        fill_opacity=max(0.0, min(1.0, float(panel.alpha_slider.value()) / 255.0)),
    )


def export_mask_png(panel):
    if getattr(panel, "last_mask", None) is None:
        return
    if hasattr(panel, "_numpy_mask_to_qimage"):
        qimg = panel._numpy_mask_to_qimage(panel.last_mask)
    else:
        return
    path, _ = QFileDialog.getSaveFileName(
        panel, panel.tr("Экспорт Маски PNG"), "mask.png", "PNG (*.png)"
    )
    if not path:
        return
    qimg.save(path, "PNG")


def export_overlay_png(panel):
    base = panel.mw.canvas_view.base_pixmap
    overlay = panel.mw.canvas_view.cv_overlay_image
    if not base or base.isNull():
        return
    if overlay is None and getattr(panel, "last_mask", None) is not None:
        update_overlay(panel)
        overlay = panel.mw.canvas_view.cv_overlay_image
    if overlay is None:
        return
    path, _ = QFileDialog.getSaveFileName(
        panel, panel.tr("Экспорт PNG"), "overlay.png", "PNG (*.png)"
    )
    if not path:
        return
    out = QImage(base.width(), base.height(), QImage.Format.Format_ARGB32)
    painter = QPainter(out)
    try:
        painter.drawPixmap(0, 0, base)
        painter.drawImage(0, 0, overlay)
    finally:
        painter.end()
    out.save(path, "PNG")


