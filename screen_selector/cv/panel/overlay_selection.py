import cv2
import numpy as np
from PySide6.QtGui import QImage

from screen_selector.cv.utils.source_image_guard import real_source_pixmap
from screen_selector.cv.widgets.overlay import (
    canonical_overlay_target,
    publish_overlay_image,
)


def render_roi_overlay(panel, roi_rect, mask_np, contours, hover_idx=None) -> None:
    target = canonical_overlay_target(panel)
    base_pixmap = real_source_pixmap(
        panel,
        operation="render_roi_overlay",
        check_selected_area=False,
    )
    if target is None or base_pixmap is None:
        return
    base_w, base_h = base_pixmap.width(), base_pixmap.height()
    overlay = np.zeros((base_h, base_w, 4), dtype=np.uint8)
    if mask_np is not None and roi_rect is not None:
        x = int(roi_rect.x())
        y = int(roi_rect.y())
        h = mask_np.shape[0]
        w = mask_np.shape[1]
        if w > 0 and h > 0:
            x0 = max(0, x)
            y0 = max(0, y)
            x1 = min(base_w, x + w)
            y1 = min(base_h, y + h)
            ww = x1 - x0
            hh = y1 - y0
            if ww > 0 and hh > 0:
                mx0 = x0 - x
                my0 = y0 - y
                mx1 = mx0 + ww
                my1 = my0 + hh
                mask_view = mask_np[my0:my1, mx0:mx1]
                b, g, r = (
                    int(panel.color_b.value()),
                    int(panel.color_g.value()),
                    int(panel.color_r.value()),
                )
                area = overlay[y0:y1, x0:x1]
                area[..., 0] = b
                area[..., 1] = g
                area[..., 2] = r
                if (
                    getattr(panel, "fill_overlay_chk", None)
                    and panel.fill_overlay_chk.isChecked()
                ):
                    area[..., 3] = (mask_view > 0).astype(np.uint8) * int(
                        panel.alpha_slider.value()
                    )
    if contours and roi_rect is not None:
        x = int(roi_rect.x())
        y = int(roi_rect.y())
        b, g, r = (
            int(panel.color_b.value()),
            int(panel.color_g.value()),
            int(panel.color_r.value()),
        )
        pts = []
        for c in contours:
            pts.append(c.reshape(-1, 2) + np.array([x, y]))
        for p in pts:
            cv2.polylines(
                overlay,
                [p.astype(np.int32)],
                True,
                (b, g, r, 255),
                int(panel.stroke_width.value()),
            )
        if hover_idx is not None and hover_idx < len(contours):
            hp = contours[hover_idx].reshape(-1, 2) + np.array([x, y])
            cv2.polylines(
                overlay,
                [hp.astype(np.int32)],
                True,
                (0, 255, 255, 255),
                max(2, int(panel.stroke_width.value()) + 1),
            )
    qimg = QImage(
        overlay.data,
        overlay.shape[1],
        overlay.shape[0],
        overlay.strides[0],
        QImage.Format.Format_RGBA8888,
    )
    publish_overlay_image(panel, qimg.copy())


def render_selected_contours(panel, contours, indices, hover_idx=None) -> None:
    if contours is None:
        return
    base = real_source_pixmap(
        panel,
        operation="render_selected_contours",
        check_selected_area=False,
    )
    if base is None:
        return
    h, w = base.height(), base.width()
    overlay = np.zeros((h, w, 4), dtype=np.uint8)
    selected_fill = (255, 100, 100, 120)
    selected_stroke = (255, 50, 50, 255)
    hover_fill = (0, 255, 0, 150)
    hover_stroke = (0, 255, 255, 255)
    for idx in indices:
        if idx < len(contours):
            contour = contours[idx]
            cv2.drawContours(overlay, [contour], -1, selected_fill, -1)
            cv2.drawContours(overlay, [contour], -1, selected_stroke, 2)
    if hover_idx is not None and hover_idx < len(contours) and hover_idx not in indices:
        contour = contours[hover_idx]
        cv2.drawContours(overlay, [contour], -1, hover_fill, -1)
        cv2.drawContours(overlay, [contour], -1, hover_stroke, 2)
    qimg = QImage(overlay.data, w, h, overlay.strides[0], QImage.Format.Format_RGBA8888)
    publish_overlay_image(panel, qimg.copy())


def render_all_contours(panel, contours, alpha: int = 100) -> None:
    if contours is None:
        return
    base = real_source_pixmap(
        panel,
        operation="render_all_contours",
        check_selected_area=False,
    )
    if base is None:
        return
    h, w = base.height(), base.width()
    overlay = np.zeros((h, w, 4), dtype=np.uint8)
    colors = [
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 0),
        (255, 0, 255),
        (0, 255, 255),
        (255, 128, 0),
        (128, 0, 255),
    ]
    for idx, contour in enumerate(contours):
        color = colors[idx % len(colors)]
        cv2.drawContours(overlay, [contour], -1, (*color, alpha), -1)
        cv2.drawContours(overlay, [contour], -1, (*color, 255), 1)
    qimg = QImage(overlay.data, w, h, overlay.strides[0], QImage.Format.Format_RGBA8888)
    publish_overlay_image(panel, qimg.copy())


def render_single_contour(panel, contours, contour_idx: int) -> None:
    if contours is None or contour_idx < 0 or contour_idx >= len(contours):
        return
    base = real_source_pixmap(
        panel,
        operation="render_single_contour",
        check_selected_area=False,
    )
    if base is None:
        return
    h, w = base.height(), base.width()
    overlay = np.zeros((h, w, 4), dtype=np.uint8)
    contour = contours[contour_idx]
    cv2.drawContours(overlay, [contour], -1, (0, 255, 0, 180), -1)
    cv2.drawContours(overlay, [contour], -1, (255, 255, 0, 255), 2)
    qimg = QImage(overlay.data, w, h, overlay.strides[0], QImage.Format.Format_RGBA8888)
    publish_overlay_image(panel, qimg.copy())
