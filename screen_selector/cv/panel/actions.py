import logging
from PySide6.QtCore import QCoreApplication

from screen_selector.cv import results as cv_results
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.utils.selection_context_guard import (
    require_current_selection_context,
)


logger = logging.getLogger(__name__)


def _set_metrics_text_safely(panel, text: str) -> None:
    try:
        panel.metrics_label.setText(text)
    except Exception as exc:
        logger.debug("CVPanel actions: failed to update metrics label: %s", exc)


def save_segments_to_results(panel):
    if not require_current_selection_context(
        panel,
        operation="save_segments_to_results",
        show_dialog=True,
    ):
        return
    if panel.apply_to_full_image_chk.isChecked() and panel.is_segment_click_mode():
        try:
            mode = get_current_algo_mode_key(panel)
        except Exception as exc:
            logger.debug("CVPanel actions: failed to resolve current algo mode: %s", exc)
            mode = ""
        try:
            indices = list(panel._segment_click_handler.selected_segment_indices or [])
        except Exception as exc:
            logger.debug(
                "CVPanel actions: failed to read selected segment indices: %s", exc
            )
            indices = []
        if not indices:
            if mode == "Text / OCR":
                _set_metrics_text_safely(
                    panel,
                    QCoreApplication.translate(
                        "CVPanelActions",
                        "Нет выбранных рамок. Используйте Ctrl+Click.",
                    ),
                )
            else:
                _set_metrics_text_safely(
                    panel,
                    QCoreApplication.translate(
                        "CVPanelActions",
                        "Нет выбранных объектов. Используйте Ctrl+Click.",
                    ),
                )
            return
        try:
            panel._segment_extractor.extract_multiple_segments(indices)
        finally:
            try:
                panel._segment_click_handler.clear_selection()
            except Exception as exc:
                logger.debug(
                    "CVPanel actions: failed to clear segment selection after save: %s",
                    exc,
                )
            try:
                from screen_selector.cv.segmentation.segment_extractor import (
                    update_suggested_roi_overlay,
                )

                panel._hover_suggested_idx = None
                update_suggested_roi_overlay(panel)
            except Exception as exc:
                logger.debug(
                    "CVPanel actions: failed to refresh suggested ROI overlay after save: %s",
                    exc,
                )
        return

    return cv_results.save_segments_to_results(panel)
