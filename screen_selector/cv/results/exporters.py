from pathlib import Path
from copy import deepcopy

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QFileDialog

from screen_selector.cv.widgets.overlay import canonical_overlay_target, update_overlay
from screen_selector.cv.utils.source_image_guard import real_source_pixmap
from screen_selector.cv.utils.selection_context_guard import (
    require_current_selection_context,
)
from screen_selector.cv.result_store.svg import write_contours_svg, write_filled_svg


def export_svg(panel):
    if not require_current_selection_context(
        panel, operation="export_svg", show_dialog=True
    ):
        return
    if (
        not getattr(panel, "last_contours", None)
        or getattr(panel, "last_roi_rect", None) is None
    ):
        return
    base = real_source_pixmap(
        panel,
        operation="export_svg",
        show_dialog=True,
    )
    if base is None:
        return
    contours = deepcopy(panel.last_contours)
    offset = (int(panel.last_roi_rect.x()), int(panel.last_roi_rect.y()))
    image_size = (base.width(), base.height())
    stroke_width = int(panel.stroke_width.value())
    path, _ = QFileDialog.getSaveFileName(
        panel,
        QCoreApplication.translate('CVResultExporters', "Экспорт SVG"),
        "contours.svg",
        QCoreApplication.translate('CVResultExporters', "SVG (*.svg)"),
    )
    if not path:
        return
    write_contours_svg(
        contours,
        *offset,
        *image_size,
        Path(path),
        stroke_width=stroke_width,
    )


def export_mask_svg(panel):
    if not require_current_selection_context(
        panel, operation="export_mask_svg", show_dialog=True
    ):
        return
    if (
        not getattr(panel, "last_contours", None)
        or getattr(panel, "last_roi_rect", None) is None
    ):
        return
    base = real_source_pixmap(
        panel,
        operation="export_mask_svg",
        show_dialog=True,
    )
    if base is None:
        return
    contours = deepcopy(panel.last_contours)
    offset = (int(panel.last_roi_rect.x()), int(panel.last_roi_rect.y()))
    image_size = (base.width(), base.height())
    fill = f"#{panel.color_r.value():02x}{panel.color_g.value():02x}{panel.color_b.value():02x}"
    opacity = max(0.0, min(1.0, float(panel.alpha_slider.value()) / 255.0))
    path, _ = QFileDialog.getSaveFileName(
        panel,
        QCoreApplication.translate('CVResultExporters', "Экспорт Маски SVG"),
        "mask.svg",
        QCoreApplication.translate('CVResultExporters', "SVG (*.svg)"),
    )
    if not path:
        return
    write_filled_svg(
        contours,
        *offset,
        *image_size,
        Path(path),
        fill_color=fill,
        fill_opacity=opacity,
    )


def export_mask_png(panel):
    if not require_current_selection_context(
        panel, operation="export_mask_png", show_dialog=True
    ):
        return
    if getattr(panel, "last_mask", None) is None:
        return
    if hasattr(panel, "_numpy_mask_to_qimage"):
        qimg = panel._numpy_mask_to_qimage(panel.last_mask)
    else:
        return
    path, _ = QFileDialog.getSaveFileName(
        panel,
        QCoreApplication.translate('CVResultExporters', "Экспорт Маски PNG"),
        "mask.png",
        QCoreApplication.translate('CVResultExporters', "PNG (*.png)"),
    )
    if not path:
        return
    qimg.save(path, "PNG")


def export_overlay_png(panel):
    if not require_current_selection_context(
        panel, operation="export_overlay_png", show_dialog=True
    ):
        return
    base = real_source_pixmap(
        panel,
        operation="export_overlay_png",
        show_dialog=True,
    )
    target = canonical_overlay_target(panel)
    overlay = getattr(target, "cv_overlay_image", None)
    if base is None:
        return
    if overlay is None and getattr(panel, "last_mask", None) is not None:
        update_overlay(panel)
        target = canonical_overlay_target(panel)
        overlay = getattr(target, "cv_overlay_image", None)
    if overlay is None:
        return
    path, _ = QFileDialog.getSaveFileName(
        panel,
        QCoreApplication.translate('CVResultExporters', "Экспорт PNG"),
        "overlay.png",
        QCoreApplication.translate('CVResultExporters', "PNG (*.png)"),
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

