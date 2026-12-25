import cv2
from PySide6.QtCore import Qt

from screen_selector.cv.methods.core.output_modes import (
    build_single_output_preview_qimage,
    build_output_preview_bundle,
    normalize_output_modes,
    output_mode_labels,
)
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.utils import get_logger

logger = get_logger(__name__)


def _build_preview_output_items(panel, output_modes: tuple[str, ...]) -> list[dict]:
    from ..pipeline.result_identity import ResultDisplay, displayed_publication
    publication = displayed_publication(panel)
    if not output_modes:
        return []

    fallback_preview = None
    try:
        pixmap = getattr(panel, "preview", None).pixmap() if getattr(panel, "preview", None) else None
        if pixmap is not None and not pixmap.isNull():
            fallback_preview = pixmap.toImage()
    except Exception as exc:
        logger.debug("Segmentation UI: failed to build fallback preview: %s", exc)
        fallback_preview = None

    roi = getattr(panel, "last_roi", None)
    mask = getattr(panel, "last_mask", None)
    from ..frame_trials.runtime import active_trials, trial_publication
    trials = active_trials(panel)
    if trials is not None:
        result = trials.selected_result
        if result is None:
            return []
        roi, mask = result.input_image, result.frame.mask
        fallback_preview = result.frame.preview_qimg
        publication = trial_publication(trials)
    labels = output_mode_labels(output_modes, default=())
    outputs: list[dict] = []
    for mode, label in zip(output_modes, labels):
        preview_qimg = None
        try:
            preview_qimg = build_single_output_preview_qimage(
                roi,
                mask,
                mode,
                fallback_preview=fallback_preview,
            )
        except Exception as exc:
            logger.debug("Segmentation UI: failed to build preview tile mode=%s: %s", mode, exc)
            preview_qimg = fallback_preview
        outputs.append(
            {
                "mode": mode,
                "label": label,
                "preview_qimg": preview_qimg,
                "result_display": (ResultDisplay(publication, "result", "output", mode,
                                                  "mask" if mode == "binary" else "image")
                                   if publication is not None and preview_qimg is not None else None),
            }
        )
    return outputs


def refresh_selected_outputs_bar(panel, mode: str | None = None, params: dict | None = None):
    bar = getattr(panel, "preview_outputs_bar", None)
    if bar is None:
        return
    editor = getattr(panel, "method_params_editor", None)
    if editor is None:
        try:
            bar.set_output_modes(())
        except Exception as exc:
            logger.debug("Segmentation UI: failed to clear output modes bar: %s", exc)
        return

    current_mode = str(mode or "").strip() or str(get_current_algo_mode_key(panel) or "").strip()
    try:
        if current_mode:
            editor.set_mode(current_mode)
    except Exception as exc:
        logger.debug("Segmentation UI: failed to switch editor mode=%s: %s", current_mode, exc)

    try:
        has_output_mode = bool(editor.has_param("output_mode"))
    except Exception as exc:
        logger.debug("Segmentation UI: failed to inspect output_mode param: %s", exc)
        has_output_mode = False
    if not has_output_mode:
        bar.set_preview_outputs(())
        return

    current_params = dict(params or {})
    if not current_params:
        try:
            current_params = editor.get_params()
        except Exception as exc:
            logger.debug("Segmentation UI: failed to read current params mode=%s: %s", current_mode, exc)
            current_params = {}
    output_modes = normalize_output_modes(current_params.get("output_mode"), default=())
    bar.set_preview_outputs(_build_preview_output_items(panel, output_modes))

def remove_selected_output_mode(panel, mode: str):
    editor = getattr(panel, "method_params_editor", None)
    if editor is None:
        return
    try:
        current_mode = get_current_algo_mode_key(panel)
    except Exception as exc:
        logger.debug("Segmentation UI: failed to get current algo mode: %s", exc)
        current_mode = ""
    try:
        if current_mode:
            editor.set_mode(current_mode)
    except Exception as exc:
        logger.debug("Segmentation UI: failed to switch editor before removing output mode=%s: %s", current_mode, exc)
    try:
        changed = editor.set_multi_choice_choice_state("output_mode", mode, False)
    except Exception as exc:
        logger.debug("Segmentation UI: failed to disable output mode=%s: %s", mode, exc)
        changed = False
    if not changed:
        refresh_selected_outputs_bar(panel, current_mode)
        return
    refresh_selected_outputs_bar(panel, current_mode)
    try:
        request_recalculate = getattr(panel, "request_auto_recalculate_result", None)
        if callable(request_recalculate):
            request_recalculate("selected_outputs_changed")
    except Exception as exc:
        logger.debug("Segmentation UI: failed to reapply after removing output mode=%s: %s", mode, exc)


def activate_pipette(panel):
    """Activates eyedropper mode (simple or enhanced)."""
    panel.pipette_active = True

    # Activate the enhanced eyedropper if available
    if hasattr(panel, "_enhanced_pipette"):
        panel._enhanced_pipette.activate()
        # Set the tolerances from the UI
        panel._enhanced_pipette.set_tolerances(
            panel.dH.value(), panel.dS.value(), panel.dV.value()
        )
        # Set the source image for the preview
        if panel.last_roi is not None:
            panel._enhanced_pipette.set_source_image(panel.last_roi)


def on_preview_click(panel, event):
    """Handle a click on the preview to pick a color."""
    if not panel.pipette_active or panel.last_roi is None:
        return

    pos = event.pos()
    lbl_w = max(1, panel.preview.width())
    lbl_h = max(1, panel.preview.height())
    roi_h, roi_w = panel.last_roi.shape[:2]
    x = int(pos.x() * roi_w / lbl_w)
    y = int(pos.y() * roi_h / lbl_h)

    try:
        editor = getattr(panel, "method_params_editor", None)
        params = editor.get_params() if editor is not None else {}
    except Exception as exc:
        logger.debug("Segmentation UI: failed to read params for preview click: %s", exc)
        params = {}
    output_modes = normalize_output_modes(
        dict(params or {}).get("output_mode"),
        default=("binary",),
    )
    if len(output_modes) > 1 and getattr(panel, "last_mask", None) is not None:
        try:
            preview_qimg, tiles = build_output_preview_bundle(
                panel.last_roi,
                panel.last_mask,
                output_modes,
            )
            pixmap = panel.preview.pixmap()
            if (
                preview_qimg is not None
                and tiles
                and pixmap is not None
                and not pixmap.isNull()
            ):
                pix_w = max(1, pixmap.width())
                pix_h = max(1, pixmap.height())
                offset_x = max(0, (lbl_w - pix_w) // 2)
                offset_y = max(0, (lbl_h - pix_h) // 2)
                local_x = int(pos.x()) - offset_x
                local_y = int(pos.y()) - offset_y
                if 0 <= local_x < pix_w and 0 <= local_y < pix_h:
                    preview_x = int(local_x * preview_qimg.width() / pix_w)
                    preview_y = int(local_y * preview_qimg.height() / pix_h)
                    matched_tile = False
                    for tile in tiles:
                        tx, ty, tw, th = tile.get("rect", (0, 0, 0, 0))
                        if tw <= 0 or th <= 0:
                            continue
                        if not (tx <= preview_x < tx + tw and ty <= preview_y < ty + th):
                            continue
                        matched_tile = True
                        rel_x = (preview_x - tx) / max(1, tw)
                        rel_y = (preview_y - ty) / max(1, th)
                        x = int(rel_x * roi_w)
                        y = int(rel_y * roi_h)
                        break
                    if not matched_tile:
                        return
        except Exception:
            logger.debug("Segmentation UI: failed to map click inside multi-output preview", exc_info=True)
    x = max(0, min(roi_w - 1, x))
    y = max(0, min(roi_h - 1, y))

    # Check the modifiers for the enhanced eyedropper
    modifiers = event.modifiers()
    shift_pressed = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    ctrl_pressed = bool(modifiers & Qt.KeyboardModifier.ControlModifier)

    # Use the enhanced eyedropper if available
    if hasattr(panel, "_enhanced_pipette") and panel._enhanced_pipette.is_active:
        hsv_range = panel._enhanced_pipette.pick_color(
            x, y, panel.last_roi, shift_pressed=shift_pressed, ctrl_pressed=ctrl_pressed
        )

        if hsv_range is not None:
            # Apply the range to the widgets
            panel._enhanced_pipette.apply_to_widgets(panel)

            # If NOT Shift, end eyedropper mode
            if not shift_pressed:
                panel.pipette_active = False
                panel._enhanced_pipette.deactivate()
                panel.apply()
        return

    # Fallback: the old logic
    hsv = cv2.cvtColor(panel.last_roi, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[y, x]
    dH = panel.dH.value()
    dS = panel.dS.value()
    dV = panel.dV.value()
    editor = getattr(panel, "method_params_editor", None)
    if editor:
        try:
            editor.set_mode("Color")
            editor.update_params(
                {
                    "h_min": max(0, int(h) - dH),
                    "h_max": min(179, int(h) + dH),
                    "s_min": max(0, int(s) - dS),
                    "s_max": min(255, int(s) + dS),
                    "v_min": max(0, int(v) - dV),
                    "v_max": min(255, int(v) + dV),
                }
            )
        except Exception as exc:
            logger.debug("Segmentation UI: failed to apply pipette params: %s", exc)
    panel.pipette_active = False
    panel.apply()


def set_hover_segment(panel, idx):
    panel._hover_suggested_idx = idx if idx is not None else None
    if not panel.apply_to_full_image_chk.isChecked():
        return
    if not panel.is_segment_click_mode():
        return
    from screen_selector.cv.segmentation.segment_extractor import (
        update_suggested_roi_overlay,
    )

    update_suggested_roi_overlay(panel)
from PySide6.QtCore import QCoreApplication
