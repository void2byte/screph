from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, QThread

logger = logging.getLogger(__name__)


def is_qt_gui_thread() -> bool:
    app = QCoreApplication.instance()
    if app is None:
        return False
    app_thread = app.thread()
    if app_thread is None:
        return False
    return QThread.currentThread() is app_thread


def require_qt_gui_thread(
    action: str,
    owner_logger: logging.Logger | None = None,
) -> bool:
    if is_qt_gui_thread():
        return True

    app = QCoreApplication.instance()
    app_thread = app.thread() if app is not None else None
    active_logger = owner_logger or logger
    active_logger.error(
        "Refusing Qt UI action from non-GUI thread: %s "
        "(current_thread=%r, app_thread=%r)",
        action,
        QThread.currentThread(),
        app_thread,
    )
    return False
