"""Lazy tray routes through existing module entry points."""

from __future__ import annotations

import importlib.util
import logging
import os

from PySide6.QtCore import QCoreApplication, QObject, QTimer
from shiboken6 import isValid

from screph_process.platform_support import supports_native_input
from .menu import quick_action_labels

logger = logging.getLogger(__name__)



def route_availability() -> dict[str, tuple[bool, str]]:
    """Cheap composition metadata, without importing or starting module runtimes."""
    result = {key: (True, "") for key in quick_action_labels()}
    for key, module in {"learning": "learning_workspace", "agent": "ai_agent",
                        "voice": "voice_control", "code": "ide_interaction"}.items():
        if importlib.util.find_spec(module) is None:
            result[key] = (False, QCoreApplication.translate("TrayRoutes", "Модуль отсутствует в этой поставке"))
    for key, flag in (("code", "SCREPH_PRO_AGENT_ENABLED"), ("code", "SCREPH_CODEGEN_ENABLED")):
        if os.environ.get(flag, "1").lower() in {"0", "false", "off", "no"}:
            result[key] = (False, QCoreApplication.translate("TrayRoutes", "Модуль отключён в этой поставке"))
    if not supports_native_input():
        result["automation"] = (False, QCoreApplication.translate("TrayRoutes", "Автоматизация ввода недоступна на этой платформе"))
    return result


def open_quick_route(tray, key: str) -> None:
    available, reason = tray.route_status.get(key, (False, QCoreApplication.translate("TrayRoutes", "Неизвестное действие")))
    if not available:
        tray.show_notification(QCoreApplication.translate("TrayRoutes", "Действие недоступно"), reason, severity="warning")
        return
    if key == "components":
        tray.show_runtime_dependencies_settings()
        return
    if key == "documentation":
        tray.show_related_settings("documentation")
        return
    if key == "voice":
        tray.run_voice_interface()
        return
    if key == "recognition":
        from gui.recognition_server_panel import open_recognition_server_panel
        open_recognition_server_panel()
        return
    window = tray.show_selector_window()
    if window is None:
        return
    window.open_workspace_section(key)


def recent_projects(limit: int) -> list[dict]:
    from screen_selector.selector.project_io.history_store import ProjectHistoryStore

    # Do not stat user paths: removable and network drives may be unavailable.
    try:
        return [row for row in ProjectHistoryStore().entries() if row.get("path")][:limit]
    except Exception:
        logger.exception("tray.project_history_read_failed")
        return []


def cancel_pending_recent(tray) -> None:
    pending = getattr(tray, "_recent_open_pending", None)
    tray._recent_open_pending = None
    if pending is None:
        return
    try:
        QObject.disconnect(pending["connection"])
    except RuntimeError:
        pass
    timer = pending["timer"]
    if isValid(timer):
        timer.stop()
        timer.deleteLater()


def _defer_recent_until_startup(tray, window, path, service) -> None:
    """A launch returns before autosave restoration; never race that publication."""
    cancel_pending_recent(tray)
    timer = QTimer(window)
    timer.setSingleShot(True)
    pending = {"timer": timer}
    def ready(ok):
        if getattr(tray, "_recent_open_pending", None) is not pending:
            return
        cancel_pending_recent(tray)
        if (ok and not tray._cleanup_started and not tray._shutdown_admitted
                and isValid(window) and tray.selector_window is window
                and not getattr(window, "_selector_close_accepted", False)):
            open_recent_project(tray, path)
    def expired():
        if getattr(tray, "_recent_open_pending", None) is pending:
            cancel_pending_recent(tray)
            tray.show_notification(QCoreApplication.translate("TrayRoutes", "Проект"), QCoreApplication.translate("TrayRoutes", "Рабочее окно ещё подготавливается. Повторите открытие проекта после восстановления."), severity="warning")
    pending["connection"] = service.startup_completed.connect(ready)
    tray._recent_open_pending = pending
    timer.timeout.connect(expired)
    timer.start(30000)


def open_recent_project(tray, path: str) -> bool:
    window = tray.show_selector_window()
    if window is None:
        return False
    service = getattr(window, "frame_service", None)
    if service is not None and service.startup_pending:
        _defer_recent_until_startup(tray, window, path, service)
        return True
    cancel_pending_recent(tray)
    from screen_selector.selector.project_io.service import (
        ProjectOpenRequest,
        request_project_open,
    )

    return request_project_open(
        window.action_handler,
        path,
        notify=lambda title, text: tray.show_notification(title, text, severity="warning"),
        admitted=lambda: not tray._cleanup_started and not tray._shutdown_admitted,
    ) is not ProjectOpenRequest.NOT_OPENED
