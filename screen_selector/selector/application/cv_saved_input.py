"""Publish an unsaved Selector source before a saved CV dispatch captures it."""

from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication

logger = logging.getLogger(__name__)


def prepare_saved_cv_input(main_window, panel) -> bool:
    """Return False after publication: its new debounce owns the fresh input."""
    context = panel.current_selection_context_token()
    if not context.element_id or context.source_ref:
        return True
    canvas = getattr(main_window, "canvas_controller", None)
    data_manager = getattr(canvas, "data_manager", None)
    saver = getattr(data_manager, "save_auto_save_now", None)
    try:
        if not callable(saver):
            raise RuntimeError("Selector source publication owner is unavailable")
        ok, _path = saver()
        if not ok:
            diagnostics = getattr(data_manager, "current_save_diagnostics", {}) or {}
            raise RuntimeError(str(diagnostics.get("error") or "Source publication failed"))
        published = panel.current_selection_context_token()
        if published.element_id != context.element_id or not published.source_ref:
            raise RuntimeError("Saved source was not published to the selected Canvas region")
    except (RuntimeError, ValueError, OSError) as exc:
        logger.warning("Saved CV input preparation failed: %s", exc, exc_info=True)
        automatic = getattr(panel, "automatic_compute", None)
        if automatic is not None:
            automatic.invalidate()
        message = QCoreApplication.translate(
            "CVSavedInputPreparation",
            "Не удалось сохранить источник области перед обработкой: {error}",
        ).format(error=str(exc))
        metrics = getattr(panel, "metrics_label", None)
        if metrics is not None:
            metrics.setText(message)
        status = getattr(main_window, "update_status_bar", None)
        if callable(status):
            status(message)
        return False
    router = getattr(panel, "roi_source_router", None)
    if router is not None:
        router.refresh()
    # Source publication emits the ordinary source/material signals. Ensure
    # debounce uses the final context after all their synchronous slots return,
    # including history restore slots that suspend recalculation temporarily.
    request = getattr(panel, "request_auto_recalculate_result", None)
    if callable(request):
        request("source_published")
    return False
