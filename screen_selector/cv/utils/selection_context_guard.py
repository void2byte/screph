from __future__ import annotations

from ui_common import notifications

import logging

from PySide6.QtCore import QCoreApplication

logger = logging.getLogger(__name__)


def require_current_selection_context(
    panel: object,
    *,
    operation: str,
    show_dialog: bool = False,
) -> bool:
    """Block actions that would consume CV output from an old or draft ROI."""
    trials = getattr(panel, "frame_trials", None)
    if trials is not None and (trials.viewing or trials.is_running):
        label = getattr(panel, "metrics_label", None)
        if label is not None:
            label.setText(QCoreApplication.translate(
                "CVSelectionContextGuard", "Для действий с обработкой вернитесь к обычному просмотру. Пробный результат сохраняется через меню проверки."))
        return False
    status = str(getattr(panel, "_selection_context_status", "current") or "current")
    if status == "current":
        return True

    reason = str(
        getattr(panel, "_selection_context_stale_reason", "") or status
    )
    if status == "editing":
        message = QCoreApplication.translate(
            "CVSelectionContextGuard",
            "Изменение рамки ещё не завершено. Завершите перемещение и повторно запустите CV.",
        )
    else:
        message = QCoreApplication.translate(
            "CVSelectionContextGuard",
            "Рамка или источник изображения изменились. Повторно запустите CV перед использованием результата.",
        )

    payload = {
        "code": "selection_context_not_current",
        "status": status,
        "reason": reason,
        "operation": str(operation or ""),
        "message": message,
    }
    try:
        setattr(panel, "last_selection_context_error", payload)
    except Exception:
        pass
    logger.warning(
        "CV selection-context guard blocked operation=%s status=%s reason=%s",
        operation,
        status,
        reason,
    )
    if show_dialog:
        try:
            notifications.warning(
                panel,
                QCoreApplication.translate(
                    "CVSelectionContextGuard",
                    "Результат CV устарел",
                ),
                message,
            )
        except Exception:
            logger.debug("CV selection-context guard dialog failed", exc_info=True)
    return False
