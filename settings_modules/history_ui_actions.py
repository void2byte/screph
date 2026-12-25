"""Explicit attribution at user save handlers, preserving an enclosing action."""
from functools import wraps
from os import PathLike
import logging

from PySide6.QtCore import QCoreApplication

from .change_history import get_settings_history, user_settings_change


def user_settings_action(function):
    @wraps(function)
    def invoke(owner, *args, **kwargs):
        manager = getattr(owner, "settings_manager", None)
        history = get_settings_history(manager) if isinstance(getattr(manager, "settings_path", None), (str, PathLike)) else None
        label = QCoreApplication.translate("SettingsHistoryActions", "Изменение настроек") if callable(getattr(owner, "tr", None)) else "settings.user_change"
        with user_settings_change(label=label, history=history) as change:
            try:
                result = function(owner, *args, **kwargs)
            except Exception:
                if history is not None and change.row_ids:
                    try:
                        history.set_application(change.operation_id, "failed",
                            {"error_code": "settings.history.manual_apply_failed"})
                    except Exception:
                        logging.getLogger(__name__).exception("settings.history.manual_receipt_failed")
                raise
            return result
    return invoke
