"""Presentation observes a settings receipt through its local window owner."""

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid
from ui_common.action_presentation import ActionPresentationStep


def presentation_steps(adapter, request, result):
    host = adapter.host_main_window
    def current():
        return (isinstance(host, QWidget) and isValid(host)
                and not getattr(host, "_cleanup_started", False))
    if not current():
        return ()
    resolve = getattr(host, "resolve_agent_setting_target", None)
    if not callable(resolve):
        return ()
    payload = result.output_payload or result.preview_payload
    keys = tuple(payload.get("revisions", ())) or (str(request.input_payload.get("key") or ""),)
    steps = []
    for key in keys[:12]:
        if not key:
            continue
        from gui.agent_settings_bridge import reveal_receipt
        steps.append(ActionPresentationStep(host=host, resolve=lambda k=key: resolve(k, result),
            text=QCoreApplication.translate("MainWindow", "Изменена настройка: {}").format(key),
            is_current=current,
            reveal=lambda k=key: reveal_receipt(host, resolve(k, result))))
    return tuple(steps)
