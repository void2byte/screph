import cv2
import numpy as np
from PySide6.QtGui import QImage

from screen_selector.cv.utils.source_image_guard import real_source_pixmap


def _roi_input_token(panel):
    token = getattr(panel, "_last_roi_input_token", None)
    if isinstance(token, dict) and token:
        return token
    return None


def has_routed_roi_input(panel) -> bool:
    return _roi_input_token(panel) is not None


def _presentation_scope(token) -> dict:
    return {
        "scope": "presentation",
        "source_revision": int(token.get("source_revision", 0)),
        "context_revision": int(token.get("context_revision", 0)),
        "presentation_id": str(token.get("presentation_id", "")),
        "material_revision": int(token.get("material_revision", 0)),
    }


def canonical_overlay_target(panel, *, overlay_name: str = "cv"):
    """Resolve the revision-matched canonical overlay target, never active view."""

    main_window = getattr(panel, "mw", None)
    controller = getattr(main_window, "canvas_controller", None)
    hub = getattr(controller, "projection_hub", None)
    resolver = getattr(hub, "resolve_overlay_target", None)
    if callable(resolver):
        return resolver(
            overlay_name,
            scope="canonical",
            source_revision=int(getattr(controller, "source_revision", 0)),
            context_revision=int(getattr(controller, "context_revision", 0)),
        )
    # Compatibility fallback remains the canonical primary alias.
    return getattr(main_window, "canvas_view", None)


def publish_overlay_image(panel, image) -> bool:
    token = _roi_input_token(panel)
    target = canonical_overlay_target(panel) if token is None else None
    payload = (
        image,
        int(panel.alpha_slider.value()),
        int(panel.stroke_width.value()),
        bool(panel.fill_overlay_chk.isChecked()),
    )
    controller = getattr(getattr(panel, "mw", None), "canvas_controller", None)
    hub = getattr(controller, "projection_hub", None)
    publisher = getattr(hub, "publish_named_overlay", None)
    if callable(publisher):
        if token is not None:
            return bool(publisher("cv", payload, **_presentation_scope(token)))
        return bool(
            publisher(
                "cv",
                payload,
                scope="canonical",
                source_revision=int(getattr(controller, "source_revision", 0)),
                context_revision=int(getattr(controller, "context_revision", 0)),
            )
        )
    if target is None:
        return False
    target.cv_overlay_image = image
    target.update()
    return True


def update_overlay(panel):
    if panel.last_mask is None:
        return
    token = _roi_input_token(panel)
    if token is not None:
        geometry = tuple(token.get("geometry", ()))
        if len(geometry) != 2:
            return
        width, height = int(geometry[0]), int(geometry[1])
    else:
        base = real_source_pixmap(
            panel,
            operation="update_cv_overlay_widget",
            check_selected_area=False,
        )
        if base is None:
            return
        width, height = base.width(), base.height()
    image = _render_cv_overlay(
        width,
        height,
        panel.last_roi_rect,
        panel.last_mask,
        panel.last_contours,
        (panel.color_b.value(), panel.color_g.value(), panel.color_r.value()),
        alpha=int(panel.alpha_slider.value()),
        stroke_width=int(panel.stroke_width.value()),
        fill=bool(panel.fill_overlay_chk.isChecked()),
    )
    publish_overlay_image(panel, image)


def clear_overlay(panel):
    token = _roi_input_token(panel)
    if token is not None:
        clear_overlay_for_token(panel, token)
        return
    target = canonical_overlay_target(panel)
    if target is not None:
        target.clear_cv_overlay()


def clear_overlay_for_token(panel, token) -> bool:
    if not isinstance(token, dict):
        converter = getattr(token, "to_dict", None)
        token = converter() if callable(converter) else None
    if not isinstance(token, dict) or not token:
        return False
    controller = getattr(getattr(panel, "mw", None), "canvas_controller", None)
    hub = getattr(controller, "projection_hub", None)
    clearer = getattr(hub, "clear_named_overlay", None)
    if callable(clearer):
        return bool(clearer("cv", **_presentation_scope(token)))
    return False


def _render_cv_overlay(
    base_width,
    base_height,
    roi_rect,
    mask,
    contours,
    color_bgr,
    *,
    alpha,
    stroke_width,
    fill,
):
    overlay = np.zeros((int(base_height), int(base_width), 4), dtype=np.uint8)
    if mask is not None and roi_rect is not None:
        x, y = int(roi_rect.x()), int(roi_rect.y())
        mask_array = np.asarray(mask)
        height, width = mask_array.shape[:2]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(base_width, x + width), min(base_height, y + height)
        if x1 > x0 and y1 > y0:
            mx0, my0 = x0 - x, y0 - y
            view = mask_array[my0 : my0 + (y1 - y0), mx0 : mx0 + (x1 - x0)]
            b, g, r = (int(value) for value in color_bgr)
            area = overlay[y0:y1, x0:x1]
            area[..., 0], area[..., 1], area[..., 2] = r, g, b
            if fill:
                area[..., 3] = (view > 0).astype(np.uint8) * int(alpha)
    if contours and roi_rect is not None:
        offset = np.array([int(roi_rect.x()), int(roi_rect.y())])
        b, g, r = (int(value) for value in color_bgr)
        shifted = [
            np.asarray(contour).reshape(-1, 2) + offset for contour in contours
        ]
        for points in shifted:
            cv2.polylines(
                overlay,
                [points.astype(np.int32)],
                True,
                (r, g, b, 255),
                int(stroke_width),
            )
    return QImage(
        overlay.data,
        int(base_width),
        int(base_height),
        overlay.strides[0],
        QImage.Format.Format_RGBA8888,
    ).copy()
