"""CV-owned input scope changes without implicitly launching processing."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSignalBlocker

from .roles import CVPanelRole


def capture_input_scope(panel, scope: str):
    if scope not in {"full_image", "selection"}:
        raise ValueError("Unknown CV input scope")
    if getattr(panel, "_cv_shutdown", False):
        raise ValueError("CV panel is closed")
    role = getattr(getattr(panel, "execution_context", None), "role", None)
    if role is CVPanelRole.PRESENTATION_FULL_IMAGE and scope != "full_image":
        raise ValueError(QCoreApplication.translate("CVInputScope", "This CV panel processes the full presentation material."))
    checkbox = panel.apply_to_full_image_chk
    if role is not CVPanelRole.PRESENTATION_FULL_IMAGE and not checkbox.isEnabled():
        raise ValueError(QCoreApplication.translate("CVInputScope", "Choose an available CV operation before changing its input scope."))
    port = panel.context_ports.input
    snapshot = port.capture_full_image(panel) if scope == "full_image" else port.capture_selected_roi(panel)
    if snapshot is None:
        raise ValueError(QCoreApplication.translate("CVInputScope", "The requested CV input material is unavailable."))
    return snapshot


def set_input_scope(panel, scope: str) -> None:
    """Use the panel's actual input control and invalidate pending calculation.

    Unlike the interactive checkbox gesture, this prepared action does not run
    CV. The caller can inspect the new input and submit a separate reviewed run.
    """
    capture_input_scope(panel, scope)
    checkbox = panel.apply_to_full_image_chk
    full = scope == "full_image"
    if checkbox.isChecked() == full:
        return
    from screen_selector.cv.segmentation.modes import disable_segment_click_mode, _refresh_auto_tune_ui
    from .settings_access import save_cv_panel_apply_to_full_image_for_panel

    panel.automatic_compute.invalidate()
    with QSignalBlocker(checkbox):
        checkbox.setChecked(full)
    disable_segment_click_mode(panel)
    panel._clear_full_image_data()
    save_cv_panel_apply_to_full_image_for_panel(panel, full)
    _refresh_auto_tune_ui(panel)
