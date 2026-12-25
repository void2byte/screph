"""Explicit restore confirmation, scope, exact values and stale previews."""

import copy
import json

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QInputDialog

from gui.settings_history_dialog import SettingsHistoryDialog


class HistoryService:
    def __init__(self):
        self.large = {"payload": "x" * 600, "nested": [1, False, None]}
        self.groups = [
            {"id": "agent-change", "created_at": "2026-10-03T12:00:00", "actor": "agent",
             "label": "Agent change", "session_id": "session-a", "turn_id": "turn-a",
             "action_id": "action-a", "model": "test-model", "backend": "custom",
             "changes": [{"store_id": "application", "key": "ui.options", "label": "Options",
                          "before": {}, "after": self.large, "apply_boundary": "next_operation"}],
             "persisted": True, "application": {"applied": None,
                 "details": {"apply_boundaries": {"ui.options": "next_operation"}}}},
            {"id": "manual-change", "created_at": "2026-10-03T12:01:00", "actor": "user",
             "label": "Manual change", "changes": [{"store_id": "local", "key": "input.speed",
             "before": 1, "after": 2}], "persisted": False, "application": {"applied": False}},
        ]
        self.checkpoints = [{"id": "cp-one", "name": "Initial settings", "created_at": "2026-10-03T11:00:00"}]
        self.filters = []
        self.prepare_ids = []
        self.restores = []
        self.restore_error = None
        self.result = {"status": "partial", "persisted": True, "operation_id": "restore-one",
                       "receipts": [{"applied": False}], "errors": ["runtime busy"]}

    def list_changes(self, actor="all"):
        self.filters.append(actor)
        return copy.deepcopy([g for g in self.groups if actor == "all" or g["actor"] == actor])

    def list_checkpoints(self):
        return copy.deepcopy(self.checkpoints)

    def create_checkpoint(self, name):
        result = {"id": "cp-two", "name": name, "created_at": "now"}
        self.checkpoints.append(result)
        return result

    def prepare_restore(self, checkpoint_id):
        self.prepare_ids.append(checkpoint_id)
        return {"token": str(len(self.prepare_ids)), "checkpoint": {"id": checkpoint_id, "name": "Initial settings"},
                "changes": [{"store_id": "application", "key": "ui.options", "label": "Options",
                             "before": self.large, "after": {}, "apply_boundary": "next_operation"},
                            {"store_id": "local", "key": "input.speed", "label": "Input speed", "before": 2, "after": 1}],
                "overwritten_changes": copy.deepcopy(self.groups), "warnings": ["Pending runtime jobs"]}

    def restore(self, preview):
        self.restores.append(preview)
        if self.restore_error:
            raise ValueError(self.restore_error)
        return copy.deepcopy(self.result)


def dialog(qtbot):
    service = HistoryService()
    widget = SettingsHistoryDialog(None, service=service)
    qtbot.addWidget(widget)
    widget.show()
    return widget, service


def preview(qtbot, widget):
    widget.checkpoints_list.setCurrentRow(0)
    qtbot.mouseClick(widget.restore_button, Qt.MouseButton.LeftButton)
    return widget.restore_dialog


def test_filter_groups_and_details_preserve_exact_values(qtbot):
    widget, service = dialog(qtbot)
    assert not widget.isModal()
    assert widget.history_tree.topLevelItemCount() == 2
    group = widget.history_tree.topLevelItem(0)
    assert group.childCount() == 1
    assert len(group.child(0).text(4)) <= 160
    widget.history_tree.setCurrentItem(group.child(0))
    details = json.loads(widget.details.toPlainText())
    assert details["changes"][0]["after"] == service.large
    assert details["session_id"] == "session-a"
    assert details["turn_id"] == "turn-a"
    assert details["model"] == "test-model"
    assert "не проверено" in group.text(5).lower()
    widget.actor_filter.setCurrentIndex(1)
    assert widget.history_tree.topLevelItemCount() == 1
    assert service.filters[-1] == "agent"
    widget.actor_filter.setCurrentIndex(2)
    widget.history_tree.setCurrentItem(widget.history_tree.topLevelItem(0))
    assert "session_id" not in json.loads(widget.details.toPlainText())
    assert "не сохранено" in widget.history_tree.topLevelItem(0).text(5).lower()


def test_restore_preview_is_unfiltered_and_cancel_does_not_apply(qtbot):
    widget, service = dialog(qtbot)
    widget.actor_filter.setCurrentIndex(1)
    confirmation = preview(qtbot, widget)
    assert confirmation.changes_tree.topLevelItemCount() == 2
    assert confirmation.affected_tree.topLevelItemCount() == 2
    assert confirmation.affected_tree.topLevelItem(1).text(1) == "Пользователь"
    assert json.loads(confirmation.details.toPlainText())["changes"][0]["before"] == service.large
    assert service.prepare_ids == ["cp-one"]
    assert not service.restores
    qtbot.mouseClick(confirmation.cancel_button, Qt.MouseButton.LeftButton)
    assert widget.restore_dialog is None
    assert not service.restores


def test_unreadable_previous_value_is_distinct_from_known_json_null(qtbot):
    widget, service = dialog(qtbot)
    service.groups[0]["changes"] = [
        {"key": "ui.theme", "before": None, "after": "system",
         "before_present": None, "before_known": False},
        {"key": "ui.options", "before": None, "after": {}},
    ]
    widget.refresh()
    group = widget.history_tree.topLevelItem(0)
    assert group.child(0).text(3) == widget.tr("Неизвестно")
    assert group.child(1).text(3) == "null"
    widget.history_tree.setCurrentItem(group.child(0))
    assert json.loads(widget.details.toPlainText())["changes"][0]["before_known"] is False


def test_restore_requires_confirmation_and_keeps_partial_receipt(qtbot):
    widget, service = dialog(qtbot)
    confirmation = preview(qtbot, widget)
    qtbot.mouseClick(confirmation.confirm_button, Qt.MouseButton.LeftButton)
    assert len(service.restores) == 1
    assert widget.restore_dialog is None
    assert "частично" in widget.status_label.text()
    assert "сохранены" in widget.status_label.text()
    assert json.loads(widget.details.toPlainText()) == service.result


def test_stale_restore_disables_confirmation_until_new_preview(qtbot):
    widget, service = dialog(qtbot)
    confirmation = preview(qtbot, widget)
    service.restore_error = "settings.history.restore_stale"
    qtbot.mouseClick(confirmation.confirm_button, Qt.MouseButton.LeftButton)
    assert widget.restore_dialog is confirmation
    assert not confirmation.confirm_button.isEnabled()
    assert confirmation.preview is None
    assert "restore_stale" in confirmation.reason_label.text()
    assert "новый предпросмотр" in confirmation.reason_label.text()
    service.restore_error = None
    qtbot.mouseClick(confirmation.refresh_button, Qt.MouseButton.LeftButton)
    assert confirmation.confirm_button.isEnabled()
    assert confirmation.preview["token"] == "2"
    qtbot.mouseClick(confirmation.confirm_button, Qt.MouseButton.LeftButton)
    assert len(service.restores) == 2


def test_named_checkpoint_and_owned_preview_close(qtbot):
    widget, service = dialog(qtbot)
    qtbot.mouseClick(widget.create_button, Qt.MouseButton.LeftButton)
    name_dialog = widget.findChild(QInputDialog, "settingsCheckpointNameDialog")
    name_dialog.setTextValue("Before agent")
    name_dialog.accept()
    assert service.checkpoints[-1]["name"] == "Before agent"
    assert widget.checkpoints_list.count() == 2
    confirmation = preview(qtbot, widget)
    widget.changeEvent(QEvent(QEvent.Type.LanguageChange))
    confirmation.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert confirmation.changes_tree.topLevelItemCount() == 2
    widget.close()
    assert widget.restore_dialog is None
    assert not service.restores


def test_refresh_preserves_group_details_and_filter_selects_available_group(qtbot):
    widget, service = dialog(qtbot)
    assert json.loads(widget.details.toPlainText())["id"] == "agent-change"
    widget.history_tree.setCurrentItem(widget.history_tree.topLevelItem(1))
    service.groups.insert(0, dict(service.groups[0], id="newest-change"))
    qtbot.mouseClick(widget.refresh_button, Qt.MouseButton.LeftButton)
    assert json.loads(widget.details.toPlainText())["id"] == "manual-change"
    assert widget.history_tree.currentItem().data(0, Qt.ItemDataRole.UserRole) == "manual-change"
    assert widget.history_tree.currentItem().child(0).data(0, Qt.ItemDataRole.UserRole) == "manual-change"
    widget.actor_filter.setCurrentIndex(1)
    assert json.loads(widget.details.toPlainText())["id"] == "newest-change"
    widget.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert json.loads(widget.details.toPlainText())["id"] == "newest-change"


def test_long_labels_keep_all_history_columns_visible_after_resize(qtbot):
    widget, service = dialog(qtbot)
    service.groups[0]["label"] = "Long operation " * 100
    service.groups[0]["changes"][0]["label"] = "Long setting " * 100
    widget.refresh()
    for width in (1250, 900):
        widget.resize(width, 850)
        qtbot.waitUntil(lambda: widget.history_tree.viewport().width() ==
                        sum(widget.history_tree.columnWidth(column) for column in range(6)))
        assert widget.history_tree.horizontalScrollBar().maximum() == 0
        assert widget.history_tree.columnWidth(2) < widget.history_tree.viewport().width() // 3
        assert widget.history_tree.columnWidth(3) > 60
        assert widget.history_tree.columnWidth(4) > 60
        assert widget.history_tree.columnWidth(5) > 100
    assert json.loads(widget.details.toPlainText())["label"] == service.groups[0]["label"]


def test_history_shows_local_time_and_keeps_the_stored_instant_in_the_tooltip(qtbot):
    from datetime import datetime, timezone

    from gui.settings_history_dialog import _local_time

    stored = "2026-12-07T22:17:59.422952+00:00"
    expected = datetime(2026, 12, 7, 22, 17, 59, tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    assert _local_time(stored) == expected
    # No zone: already the user's clock. Not a timestamp: shown as it is.
    assert _local_time("2026-10-03T12:00:00") == "2026-10-03 12:00:00"
    assert _local_time("now") == "now"

    widget, service = dialog(qtbot)
    service.groups[0]["created_at"] = stored
    widget.refresh()
    rows = [widget.history_tree.topLevelItem(index) for index in range(widget.history_tree.topLevelItemCount())]
    row = next(item for item in rows if item.toolTip(0) == stored)
    assert row.text(0) == expected
    assert widget.checkpoints_list.item(0).text().endswith("2026-10-03 11:00:00")
    assert widget.checkpoints_list.item(0).toolTip() == "2026-10-03T11:00:00"
