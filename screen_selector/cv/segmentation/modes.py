"""
Segmentation operating modes: applying to the whole image and selecting segments by click.
"""

import logging

from .constants import SEGMENTATION_CLICK_MODES
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.panel.settings_access import (
    save_cv_panel_apply_to_full_image_for_panel,
)
from screen_selector.cv.utils.source_image_guard import require_real_source_image
from screen_selector.cv.widgets.overlay import clear_overlay

logger = logging.getLogger(__name__)


def _refresh_auto_tune_ui(panel) -> None:
    try:
        from screen_selector.cv.auto_tune import refresh_panel_auto_tune_ui

        refresh_panel_auto_tune_ui(panel)
    except Exception:
        logger.debug("CVPanel: failed to refresh auto-tune UI", exc_info=True)


def on_apply_to_full_image_toggled(panel, checked: bool):
    """
    Handler for toggling the "Full image" mode of the CV panel.
    """
    from ..pipeline.authoring_scope import active_trial_scope
    scope = active_trial_scope(panel)
    if scope is not None:
        scope.authored()
        return
    if checked:
        source_result = require_real_source_image(
            panel,
            operation="apply_to_full_image",
            show_dialog=True,
        )
        if not source_result.ok:
            logger.warning(
                "CVPanel: full image mode rejected: %s",
                source_result.code,
            )
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(False)
            panel.apply_to_full_image_chk.blockSignals(False)
            _refresh_auto_tune_ui(panel)
            return
        mode = get_current_algo_mode_key(panel)
        if mode == "без обработки":
            logger.warning("CVPanel: Select a processing algorithm")
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(False)
            panel.apply_to_full_image_chk.blockSignals(False)
            _refresh_auto_tune_ui(panel)
            return
        logger.info("CVPanel: 'Full image' mode enabled. Applying %s...", mode)
        panel.apply()
        if mode in SEGMENTATION_CLICK_MODES:
            enable_segment_click_mode(panel)
    else:
        disable_segment_click_mode(panel)
        panel._clear_full_image_data()
        logger.info("CVPanel: 'Full image' mode disabled, full mask cleared")
    try:
        save_cv_panel_apply_to_full_image_for_panel(
            panel,
            panel.apply_to_full_image_chk.isChecked(),
        )
    except Exception:
        pass
    _refresh_auto_tune_ui(panel)


def enable_segment_click_mode(panel):
    """
    Turns on segment selection by click and switches the toolbar to SELECT mode.
    """
    panel._segment_click_handler.enable()
    try:
        if hasattr(panel.mw, "set_mode"):
            panel.mw.set_mode("select")
            logger.debug(
                "CVPanel: Toolbar switched to SELECT mode for segment selection"
            )
    except Exception as e:
        logger.warning(
            "CVPanel: Failed to switch the toolbar mode: %s", e
        )


def disable_segment_click_mode(panel):
    """
    Turns off segment selection by click and clears the overlay.
    """
    panel._segment_click_handler.disable()
    clear_overlay(panel)


def is_segment_click_mode_active(panel) -> bool:
    """
    Checks whether segment selection by click is active.
    """
    return panel._segment_click_handler.is_active


def on_toolbar_mode_changed(panel, new_mode: str):
    """
    Reacts to a toolbar mode change — disables segment selection for non-select modes.
    """
    if not panel._segment_click_handler.is_active:
        return
    non_select_modes = [
        "resize",
        "move",
        "create",
        "create_ellipse",
        "create_polygon",
        "create_lasso",
        "hierarchy",
    ]
    if new_mode.lower() in non_select_modes:
        logger.info(
            "CVPanel: Toolbar mode changed to '%s', turning off segment selection mode",
            new_mode,
        )
        disable_segment_click_mode(panel)
