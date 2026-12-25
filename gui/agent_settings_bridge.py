"""Settings window owner hooks; receipts never reload editable settings pages."""

import json

from PySide6.QtCore import QCoreApplication, QSignalBlocker, QThread
from PySide6.QtWidgets import QLabel

from settings_core.stores import set_nested


def notify_committed(window, values):
    _require_gui_thread(window)
    from gui.agent_setting_bindings import sync_committed
    sync_committed(window, values)
    payload = {}
    for key, value in values.items():
        set_nested(payload, key, value)
    # This is the same notification and magnifier application used by manual UI.
    window._on_selector_settings_committed(payload)
    applied_keys = []
    if "selector.canvas.cursor_hints_enabled" in values:
        applied_keys.append("selector.canvas.cursor_hints_enabled")
    if "selection.style.reveal_on_hover" in values:
        applied_keys.append("selection.style.reveal_on_hover")
    from screen_selector.capture.settings.agent_settings_commit import apply_committed_preferences as apply_capture
    from screen_selector.cv.panel.agent_settings_commit import apply_committed_preferences as apply_cv
    applied_keys.extend(apply_capture(window, values))
    applied_keys.extend(apply_cv(window, values))
    return {"applied": "owner_notified", "verified_live_keys": sorted(set(applied_keys)),
            "ui_drafts_preserved": True}


def sync_voice_preferences(window, payload):
    """Project only the committed switch; never reset model-selector draft."""
    from settings_core.stores import get_nested
    voice = getattr(window, "voice_command_settings", None)
    if voice is None:
        return
    enabled = get_nested(payload, "ai_agent.enabled", None)
    if enabled is not None:
        with QSignalBlocker(voice.enabled_checkbox):
            voice.enabled_checkbox.setChecked(enabled)


def receipt_target(window, key, result):
    _require_gui_thread(window)
    from gui.agent_setting_bindings import control_target
    from gui.agent_settings_presentation import can_reveal_control
    control = control_target(window, key)
    if control is not None and can_reveal_control(window, control):
        return control
    target = getattr(window, "_agent_settings_receipt", None)
    if target is None:
        target = QLabel(window)
        target.setObjectName("agentSettingsReceipt")
        target.setWordWrap(True)
        target.hide()
        window.status_bar.addPermanentWidget(target)
        window._agent_settings_receipt = target
    payload = result.output_payload or result.preview_payload
    before, after = payload.get("before"), payload.get("after")
    if isinstance(before, dict) and key in payload.get("revisions", {}):
        before, after = before.get(key), after.get(key)
    # A receipt is an explicit settings target, never a claim about a control.
    detail = json.dumps({"key": key, "before": before, "after": after,
                         "persisted": payload.get("persisted"), "applied": payload.get("applied")},
                        ensure_ascii=False, default=str)
    target.setText(QCoreApplication.translate('MainWindow', 'Настройка — квитанция изменения: {}').format(detail[:1600]))
    target.setAccessibleName(QCoreApplication.translate('MainWindow', 'Квитанция изменения настройки'))
    return target


def reveal_receipt(window, target):
    _require_gui_thread(window)
    from gui.agent_settings_presentation import reveal_receipt as reveal
    return reveal(window, target)


def _require_gui_thread(window):
    if QThread.currentThread() != window.thread():
        raise RuntimeError("Settings UI owner requires its GUI thread")
