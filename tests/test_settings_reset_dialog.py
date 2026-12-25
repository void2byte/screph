"""Explicit reset confirmation, exclusions and retained partial receipts."""

import copy
import json

from PySide6.QtCore import QEvent, Qt

from gui.settings_reset_dialog import SettingsResetDialog


def test_history_renders_an_interrupted_multi_store_reset_as_partial():
    from PySide6.QtCore import QObject
    from gui.settings_history_dialog import SettingsHistoryDialog

    group = {"persisted": True, "partial": False,
             "writes": [{"store_id": "central", "persisted": True}],
             "application": {"applied": "failed", "details": {"persisted": False}}}
    assert "Сохранено частично" in SettingsHistoryDialog._outcome(QObject(), group)


class ResetService:
    def __init__(self):
        self.prepares = 0
        self.applies = []
        self.apply_error = None
        self.preview_error = None
        self.large = {"payload": "x" * 600, "nested": [1, False, None]}
        self.result = {
            "status": "partial", "persisted": False, "operation_id": "reset-one",
            "planned_stores": ["application", "timeline"],
            "checkpoint": {"id": "checkpoint-one", "name": "Before reset"},
            "receipts": [{"store_id": "application", "before": {"ui.options": self.large},
                          "after": {"ui.options": {}}, "persisted": True,
                          "application": {"applied": "owner_notified"}},
                         {"store_id": "timeline", "before": {}, "after": {}, "persisted": False}],
            "apply_boundaries": {"ui.options": "owner_notification"},
            "pending_boundaries": {"ui.options": "restart_required", "input.speed": "next_input_operation",
                                   "engine.source": "next_request"},
            "errors": [{"code": "settings.reset.stale", "store_id": "timeline"}],
        }

    def prepare_reset(self):
        self.prepares += 1
        if self.preview_error:
            raise ValueError(self.preview_error)
        return {"token": str(self.prepares),
                "changes": [{"store_id": "application", "key": "ui.options", "label": "Options",
                             "before": self.large, "after": {}, "apply_boundary": "restart_required"},
                            {"store_id": "input", "key": "input.speed", "label": "Speed",
                             "before": 2, "after": 1, "apply_boundary": "next_input_operation"}],
                "coverage": [{"store_id": "application", "key": "ui.options", "label": "Options",
                              "owner": "ui", "default": {}}],
                "exclusions": [{"store_id": "application", "key": "window.geometry", "reason": "local_state"},
                               {"store_id": "application", "key": "codex_agent.permission_mode", "reason": "sensitive"}],
                "warnings": ["Pending jobs"]}

    def apply_reset(self, preview):
        self.applies.append(copy.deepcopy(preview))
        if self.apply_error:
            raise ValueError(self.apply_error)
        return copy.deepcopy(self.result)


class Host:
    def __init__(self):
        self.history_opens = 0

    def open_settings_history(self):
        self.history_opens += 1


def dialog(qtbot):
    service, host = ResetService(), Host()
    widget = SettingsResetDialog(None, host=host, service=service)
    qtbot.addWidget(widget)
    widget.show()
    return widget, service, host


def test_reset_preview_scope_exact_values_cancel_and_enter(qtbot):
    widget, service, _ = dialog(qtbot)
    assert not widget.isModal()
    assert widget.changes_tree.topLevelItemCount() == 2
    assert widget.scope_tree.topLevelItemCount() == 3
    assert json.loads(widget.details.toPlainText())["changes"][0]["before"] == service.large
    assert len(widget.changes_tree.topLevelItem(0).text(2)) <= 160
    assert "перезапуска" in widget.changes_tree.topLevelItem(0).text(4)
    assert "прав доступа" in widget.scope_label.text()
    assert "Локальное" in widget.scope_tree.topLevelItem(1).text(4)
    widget.scope_tree.setCurrentItem(widget.scope_tree.topLevelItem(2))
    assert json.loads(widget.details.toPlainText())["key"] == "codex_agent.permission_mode"
    assert not widget.confirm_button.isDefault()
    assert not widget.confirm_button.autoDefault()
    qtbot.keyClick(widget, Qt.Key.Key_Return)
    widget.confirm_button.setFocus()
    qtbot.keyClick(widget.confirm_button, Qt.Key.Key_Return)
    assert not service.applies
    qtbot.mouseClick(widget.cancel_button, Qt.MouseButton.LeftButton)
    assert not widget.isVisible()
    assert service.prepares == 1
    assert not service.applies


def test_reset_keeps_partial_receipt_and_checkpoint_in_same_dialog(qtbot):
    widget, service, host = dialog(qtbot)
    qtbot.mouseClick(widget.confirm_button, Qt.MouseButton.LeftButton)
    assert widget.isVisible()
    assert len(service.applies) == 1
    assert widget.preview is None
    assert not widget.confirm_button.isEnabled()
    assert json.loads(widget.details.toPlainText()) == service.result
    assert "частично" in widget.status_label.text()
    assert "Сохранено изменений: 1; хранилищ: 1 из 2" in widget.status_label.text()
    assert "перезапуска" in widget.status_label.text()
    assert "новой сессии" in widget.status_label.text()
    assert "полностью" in widget.status_label.text()
    assert "Before reset" in widget.status_label.text()
    widget.changes_tree.setCurrentItem(widget.changes_tree.topLevelItem(0))
    qtbot.mouseClick(widget.details_button, Qt.MouseButton.LeftButton)
    assert json.loads(widget.details.toPlainText()) == service.result
    qtbot.mouseClick(widget.history_button, Qt.MouseButton.LeftButton)
    assert host.history_opens == 1
    widget.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert json.loads(widget.details.toPlainText()) == service.result
    qtbot.mouseClick(widget.refresh_button, Qt.MouseButton.LeftButton)
    assert widget.history_button.isEnabled()
    assert widget.confirm_button.isEnabled()
    assert widget.result is None
    assert widget.last_result["checkpoint"]["id"] == "checkpoint-one"
    assert "Будет изменено настроек: 2" in widget.status_label.text()
    assert "Сброс выполнен частично" not in widget.status_label.text()
    qtbot.mouseClick(widget.receipt_button, Qt.MouseButton.LeftButton)
    assert json.loads(widget.details.toPlainText()) == service.result
    qtbot.mouseClick(widget.details_button, Qt.MouseButton.LeftButton)
    assert json.loads(widget.details.toPlainText())["token"] == "2"


def test_stale_reset_requires_new_preview_without_automatic_retry(qtbot):
    widget, service, _ = dialog(qtbot)
    service.apply_error = "settings.reset.stale"
    qtbot.mouseClick(widget.confirm_button, Qt.MouseButton.LeftButton)
    assert widget.preview is None
    assert widget.isVisible()
    assert not widget.confirm_button.isEnabled()
    assert "новый предпросмотр" in widget.status_label.text()
    assert "Настройки или черновики изменились" in widget.status_label.text()
    assert service.prepares == 1
    assert len(service.applies) == 1
    service.apply_error = None
    qtbot.mouseClick(widget.refresh_button, Qt.MouseButton.LeftButton)
    assert widget.preview["token"] == "2"
    assert widget.confirm_button.isEnabled()
    qtbot.mouseClick(widget.confirm_button, Qt.MouseButton.LeftButton)
    assert len(service.applies) == 2


def test_failed_refresh_removes_stale_values_and_disables_confirmation(qtbot):
    widget, service, _ = dialog(qtbot)
    service.preview_error = "store_unavailable"
    qtbot.mouseClick(widget.refresh_button, Qt.MouseButton.LeftButton)
    assert widget.preview is None
    assert not widget.confirm_button.isEnabled()
    assert widget.changes_tree.topLevelItemCount() == 0
    assert widget.scope_tree.topLevelItemCount() == 0
    assert widget.details.toPlainText() == ""
    assert "store_unavailable" in widget.status_label.text()
    assert not service.applies


def test_partial_result_counts_planned_stores_and_explains_dirty_session(qtbot):
    widget, service, _ = dialog(qtbot)
    service.result["planned_stores"] = ["application", "input", "timeline"]
    service.result["receipts"] = service.result["receipts"][:1]
    service.result["receipts"][0]["session_dirty"] = True
    qtbot.mouseClick(widget.confirm_button, Qt.MouseButton.LeftButton)
    assert "хранилищ: 1 из 3" in widget.status_label.text()
    assert "В памяти остались несохранённые значения" in widget.status_label.text()
    assert "перед восстановлением контрольной точки" in widget.status_label.text()


def test_invalid_saved_value_has_owner_repair_message(qtbot):
    widget, service, _ = dialog(qtbot)
    service.preview_error = "settings.reset.invalid_saved_value:voice_recognition.timeout"
    qtbot.mouseClick(widget.refresh_button, Qt.MouseButton.LeftButton)
    assert widget.preview is None
    assert not widget.confirm_button.isEnabled()
    assert "voice_recognition.timeout" in widget.status_label.text()
    assert "не проходит проверку владельца" in widget.status_label.text()
    assert "в настройках модуля" in widget.status_label.text()
    assert not service.applies


def test_real_service_ui_uses_only_temporary_owner_stores(qtbot, tmp_path, monkeypatch):
    from screph_input import settings as inputs
    from screen_selector.cv.timeline import settings as timeline
    from settings_modules.application_reset import ApplicationSettingsReset
    from settings_modules.settings_manager import SettingsManager

    monkeypatch.setattr(inputs, "settings_file_path", lambda: tmp_path / "input.json")
    monkeypatch.setattr(timeline, "timeline_settings_path", lambda: tmp_path / "timeline.json")
    manager = SettingsManager(str(tmp_path / "settings.json"))
    service = ApplicationSettingsReset(manager)
    for store, key, value in (
        ("central", "selector.canvas.cursor_hints_enabled", False),
        ("input", "INPUT_EMULATION.typing_errors", True),
        ("timeline", "timeline_module.show_filmstrip", False),
    ):
        owner = service.owners[store]
        owner.apply({key: value}, {key: owner.read(key)["revision"]})
    widget = SettingsResetDialog(manager, service=service)
    qtbot.addWidget(widget)
    widget.show()
    assert widget.preview is not None, widget.status_label.text()
    assert {row["store_id"] for row in widget.preview["changes"]} == {"central", "input", "timeline"}
    assert "INPUT_EMULATION.typing_errors" in "\n".join(
        widget.changes_tree.topLevelItem(index).text(1)
        for index in range(widget.changes_tree.topLevelItemCount()))
    reasons = {row["reason"] for row in widget.preview["exclusions"]}
    assert all(widget._exclusion_reason(reason) != reason for reason in reasons)
    assert widget._boundary("next_voice_session") == "В следующей голосовой сессии"
    qtbot.mouseClick(widget.confirm_button, Qt.MouseButton.LeftButton)
    assert widget.result is not None, widget.status_label.text()
    assert widget.result["status"] == "applied"
    assert "хранилищ: 3 из 3" in widget.status_label.text()
    assert widget.result["checkpoint"]["id"]
    qtbot.mouseClick(widget.refresh_button, Qt.MouseButton.LeftButton)
    assert widget.result is None
    assert widget.preview["changes"] == []
    assert "Будет изменено настроек: 0" in widget.status_label.text()
    assert not widget.confirm_button.isEnabled()
    assert widget.last_result["checkpoint"]["id"]
