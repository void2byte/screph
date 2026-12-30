"""Finite Qt dialog inspection and validated owner-button responses.

All access stays on the application's GUI thread. Queued responses prevent a
button's nested modal event loop from retaining the transport dispatch call.
Dialog closure is UI evidence, never proof of a domain operation succeeding.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import weakref
from uuid import uuid4

from PySide6.QtCore import QEvent, QObject, QThread, QTimer, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFontDialog, QGroupBox, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QRadioButton, QSpinBox, QTextEdit, QToolButton, QWidget,
)
from shiboken6 import isValid

from .widget_events import watch_widget_events


MAX_TEXT = 32000
MAX_FIELDS = 32
MAX_OPERATIONS = 128
_HUMAN_ONLY_PROPERTY = "agentHumanOnly"
HUMAN_ONLY_MESSAGE = (
    "Only the person at this computer answers this. Leave the window open and do not repeat the call: "
    "read screph_app_dialogs or the task status until they have decided.")
_NATIVE_DIALOG_OPTIONS = (
    (QMessageBox, QMessageBox.Option.DontUseNativeDialog),
    (QFileDialog, QFileDialog.Option.DontUseNativeDialog),
    (QColorDialog, QColorDialog.ColorDialogOption.DontUseNativeDialog),
    (QFontDialog, QFontDialog.FontDialogOption.DontUseNativeDialog),
)


class DialogAccessError(ValueError):
    """A stable code; ``details`` are fields which explain the refusal to the caller."""

    def __init__(self, code, **details):
        super().__init__(code)
        self.details = details


def mark_human_only(widget):
    """Reserve a window, an area of it or one control for the person at the computer.

    Its owner calls this for a question to the user, a review of an agent's
    action and a consent. Agents keep seeing the text together with the mark,
    but no answer, field value or close reaches the owner from them. The mark
    covers child widgets, never another window opened over this one.
    """
    widget.setProperty(_HUMAN_ONLY_PROPERTY, True)
    return widget


def _text(value, limit=MAX_TEXT):
    return str(value or "")[:limit]


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


class AgentDialogRegistry(QObject):
    def __init__(self, application):
        super().__init__(application)
        self.application = application
        self._dialogs = {}
        self._ids = weakref.WeakKeyDictionary()
        self._control_ids = weakref.WeakKeyDictionary()
        self._secret_versions = weakref.WeakKeyDictionary()
        self._dialog_versions = weakref.WeakKeyDictionary()
        self._operations = OrderedDict()
        self._pending_dialogs = set()
        watch_widget_events(
            application, self, QEvent.Type.Polish, QEvent.Type.Show, QEvent.Type.Hide,
        )

    def _thread(self):
        if QThread.currentThread() != self.thread():
            raise DialogAccessError("dialogs.gui_thread_required")

    def eventFilter(self, watched, event):
        if not isinstance(watched, QDialog):
            return False
        kind = event.type()
        if kind == QEvent.Type.Polish:
            for dialog_type, option in _NATIVE_DIALOG_OPTIONS:
                if isinstance(watched, dialog_type):
                    watched.setOption(option, True)
                    break
        self._register(watched)
        if kind in (QEvent.Type.Show, QEvent.Type.Hide):
            self._dialog_versions[watched] = self._dialog_versions.get(watched, 0) + 1
        return False

    def _register(self, dialog):
        identity = self._ids.get(dialog)
        if identity is None:
            identity = uuid4().hex
            self._ids[dialog] = identity
            self._dialogs[identity] = weakref.ref(dialog)
            dialog.destroyed.connect(lambda: self._dialogs.pop(identity, None))
        return identity

    def _control_id(self, widget):
        identity = self._control_ids.get(widget)
        if identity is None:
            identity = uuid4().hex
            self._control_ids[widget] = identity
        return identity

    @staticmethod
    def _belongs(widget, dialog):
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QDialog):
                return parent is dialog
            parent = parent.parentWidget()
        return False

    @staticmethod
    def _marked_human_only(widget, dialog):
        while widget is not None:
            if widget.property(_HUMAN_ONLY_PROPERTY):
                return True
            if widget is dialog:
                return False
            widget = widget.parentWidget()
        return False

    def human_only(self, dialog_id, action_id, fields=None):
        """Whether this response would answer something reserved for a person."""
        dialog = self._resolve(dialog_id)
        if self._marked_human_only(dialog, dialog):
            return True
        touched = {action_id, *(fields if isinstance(fields, dict) else ())}
        return any(self._control_ids.get(widget) in touched and self._marked_human_only(widget, dialog)
                   for widget in (*self._buttons(dialog), *self._field_widgets(dialog)))

    def _resolve(self, identity):
        self._thread()
        ref = self._dialogs.get(identity)
        dialog = ref() if ref is not None else None
        if dialog is None or not isValid(dialog) or not dialog.isVisible():
            raise DialogAccessError("dialogs.dialog_unavailable")
        return dialog

    def list_dialogs(self):
        self._thread()
        rows = []
        for widget in self.application.topLevelWidgets():
            if isinstance(widget, QDialog) and widget.isVisible():
                identity = self._register(widget)
                rows.append(self.inspect_dialog(identity))
        return {"dialogs": sorted(rows, key=lambda row: row["dialog_id"])}

    def compact_snapshot(self):
        """Bounded notification from this same registry, with untrusted UI text."""
        rows = self.list_dialogs()["dialogs"]
        identity = [{"dialog_id": row["dialog_id"], "revision": row["revision"]} for row in rows]
        compact = [{"dialog_id": row["dialog_id"], "revision": row["revision"],
            "title": _text(row["title"], 256), "modal": row["modal"],
            "human_only": row["human_only"], "blocked_by": row["blocked_by"],
            "text": _text(row.get("text") or "\n".join(row["labels"]), 1000),
            "actions": [{key: action.get(key) for key in ("action_id", "kind", "text", "role", "enabled", "human_only")}
                        for action in row["actions"][:16]],
            "actions_truncated": len(row["actions"]) > 16}
            for row in rows[:64]]
        return {"available": True, "revision": _digest(identity), "count": len(rows),
                "dialogs": compact, "truncated": len(rows) > 64, "text_is_untrusted": True}

    def _buttons(self, dialog):
        return [widget for widget in dialog.findChildren(QWidget)
                if isinstance(widget, (QPushButton, QToolButton))
                and self._belongs(widget, dialog) and widget.isVisibleTo(dialog)]

    def _field_widgets(self, dialog):
        return [widget for widget in dialog.findChildren(QWidget)
                if isinstance(widget, (QLineEdit, QComboBox, QCheckBox, QSpinBox, QRadioButton))
                and self._belongs(widget, dialog) and widget.isVisibleTo(dialog)
                and not (isinstance(widget, QLineEdit) and isinstance(widget.parentWidget(), (QComboBox, QSpinBox)))]

    def _group_title(self, widget, dialog):
        parent = widget.parentWidget()
        while parent is not None and parent is not dialog:
            if isinstance(parent, QGroupBox):
                return _text(parent.title(), 1000)
            parent = parent.parentWidget()
        return ""

    def _field(self, widget, dialog):
        row = {"field_id": self._control_id(widget), "object_name": _text(widget.objectName(), 256),
               "label": _text(widget.accessibleName(), 1000), "enabled": widget.isEnabled(),
               "human_only": self._marked_human_only(widget, dialog)}
        title = self._group_title(widget, dialog)
        if title:
            row["group_title"] = title
        if isinstance(widget, QLineEdit):
            secret = widget.echoMode() != QLineEdit.EchoMode.Normal
            if secret and widget not in self._secret_versions:
                self._secret_versions[widget] = 0
                ref = weakref.ref(widget)
                def changed():
                    current = ref()
                    if current is not None:
                        self._secret_versions[current] = self._secret_versions.get(current, 0) + 1
                widget.textChanged.connect(changed)
            row.update(kind="text", read_only=widget.isReadOnly(), secret=secret,
                       max_length=min(widget.maxLength(), 4096))
            if secret:
                row.update(value_redacted=True, revision=self._secret_versions[widget])
            else:
                row["value"] = _text(widget.text(), 4096)
        elif isinstance(widget, QComboBox):
            row.update(kind="choice", index=widget.currentIndex(), editable=widget.isEditable(),
                       choices=[{"index": index, "text": _text(widget.itemText(index), 1000)}
                                for index in range(min(widget.count(), 256))],
                       choice_count=widget.count(), truncated=widget.count() > 256)
        elif isinstance(widget, QCheckBox):
            row.update(kind="boolean", label=_text(widget.text(), 1000), value=widget.isChecked())
        elif isinstance(widget, QRadioButton):
            # One choice of an exclusive group: only ``true`` selects it.
            group = widget.group()
            owner = group if group is not None else widget.parentWidget()
            row.update(kind="radio", label=_text(widget.text(), 1000), value=widget.isChecked(),
                       group_id=self._control_id(owner) if owner is not None else None)
        else:
            row.update(kind="integer", value=widget.value(), minimum=widget.minimum(),
                       maximum=widget.maximum(), read_only=widget.isReadOnly())
        return row

    def inspect_dialog(self, dialog_id):
        dialog = self._resolve(dialog_id)
        modal = self.application.activeModalWidget()
        blocked_by = self._register(modal) if isinstance(modal, QDialog) and modal is not dialog else None
        human_only = self._marked_human_only(dialog, dialog)
        actions = []
        for button in self._buttons(dialog):
            role = None
            standard = None
            if isinstance(dialog, QMessageBox) and button in dialog.buttons():
                role = dialog.buttonRole(button).name
                standard = dialog.standardButton(button).name
            else:
                parent = button.parentWidget()
                if isinstance(parent, QDialogButtonBox):
                    role = parent.buttonRole(button).name
                    standard = parent.standardButton(button).name
            actions.append({"action_id": self._control_id(button), "kind": "button",
                "text": _text(button.text(), 1000), "object_name": _text(button.objectName(), 256),
                "enabled": button.isEnabled(), "human_only": self._marked_human_only(button, dialog),
                "role": role, "standard_button": standard,
                "default": isinstance(button, QPushButton) and button.isDefault()})
        if dialog.windowFlags() & Qt.WindowType.WindowCloseButtonHint:
            actions.append({"action_id": "close", "kind": "close", "enabled": dialog.isEnabled(),
                            "human_only": human_only})
        if not self._buttons(dialog):
            actions.append({"action_id": "reject", "kind": "reject", "enabled": dialog.isEnabled(),
                            "human_only": human_only})
        fields = [self._field(widget, dialog) for widget in self._field_widgets(dialog)]
        if fields:
            actions.append({"action_id": "set_fields", "kind": "set_fields", "enabled": dialog.isEnabled(),
                            "human_only": human_only})
        labels = [_text(widget.text(), 2000) for widget in dialog.findChildren(QLabel)
                  if self._belongs(widget, dialog) and widget.isVisibleTo(dialog)]
        text_widgets = []
        for widget in dialog.findChildren(QWidget):
            if (isinstance(widget, (QTextEdit, QPlainTextEdit)) and widget.isReadOnly()
                    and self._belongs(widget, dialog) and widget.isVisibleTo(dialog)):
                text_widgets.append({"object_name": _text(widget.objectName(), 256),
                    "kind": "plain_text" if isinstance(widget, QPlainTextEdit) else "rich_text",
                    "text": _text(widget.toPlainText()), "read_only": True})
        row = {"dialog_id": dialog_id, "title": _text(dialog.windowTitle(), 2000),
            "generation": self._dialog_versions.get(dialog, 0),
            "object_name": _text(dialog.objectName(), 256), "class_name": dialog.metaObject().className(),
            "modal": dialog.isModal(), "enabled": dialog.isEnabled(), "human_only": human_only,
            "blocked_by": blocked_by,
            "labels": labels[:256], "labels_truncated": len(labels) > 256,
            "actions": actions, "fields": fields, "text_widgets": text_widgets,
            "text_is_untrusted": True}
        if isinstance(dialog, QMessageBox):
            row.update(text=_text(dialog.text()), informative_text=_text(dialog.informativeText()),
                       detailed_text=_text(dialog.detailedText()), icon=dialog.icon().name)
        row["revision"] = _digest(row)
        return row

    def _prepare(self, dialog_id, expected_revision, action_id, fields):
        dialog = self._resolve(dialog_id)
        # Before the revision: the person's own typing changes it, and a stale
        # answer would only invite the agent to inspect the window and try again.
        if self.human_only(dialog_id, action_id, fields):
            raise DialogAccessError("dialogs.human_only", message=HUMAN_ONLY_MESSAGE)
        snapshot = self.inspect_dialog(dialog_id)
        if snapshot["revision"] != expected_revision:
            raise DialogAccessError("dialogs.stale_revision")
        if snapshot["blocked_by"] or not snapshot["enabled"]:
            raise DialogAccessError("dialogs.owner_blocked")
        action = next((row for row in snapshot["actions"] if row["action_id"] == action_id), None)
        if action is None or not action["enabled"]:
            raise DialogAccessError("dialogs.action_unavailable")
        fields = {} if fields is None else fields
        if not isinstance(fields, dict) or len(fields) > MAX_FIELDS:
            raise DialogAccessError("dialogs.fields_invalid")
        available = {self._control_id(widget): widget for widget in self._field_widgets(dialog)}
        for identity, value in fields.items():
            widget = available.get(identity)
            if widget is None or not widget.isEnabled():
                raise DialogAccessError("dialogs.field_unavailable")
            if isinstance(widget, QLineEdit):
                if widget.isReadOnly() or not isinstance(value, str) or len(value) > min(widget.maxLength(), 4096):
                    raise DialogAccessError("dialogs.field_value_invalid")
            elif isinstance(widget, QComboBox):
                if type(value) is not int or not 0 <= value < widget.count():
                    raise DialogAccessError("dialogs.field_value_invalid")
            elif isinstance(widget, QCheckBox):
                if type(value) is not bool:
                    raise DialogAccessError("dialogs.field_value_invalid")
            elif isinstance(widget, QRadioButton):
                if value is not True:
                    raise DialogAccessError("dialogs.field_value_invalid")
            elif widget.isReadOnly() or type(value) is not int or not widget.minimum() <= value <= widget.maximum():
                raise DialogAccessError("dialogs.field_value_invalid")
        if action_id == "set_fields" and not fields:
            raise DialogAccessError("dialogs.fields_required")
        return dialog, snapshot, available

    def preview_response(self, dialog_id, expected_revision, action_id, fields=None):
        _dialog, snapshot, _available = self._prepare(dialog_id, expected_revision, action_id, fields)
        return {"dialog_id": dialog_id, "revision": snapshot["revision"], "action_id": action_id,
                "field_ids": sorted(fields or {}), "dispatched": False}

    def respond(self, dialog_id, expected_revision, action_id, fields=None):
        self._prepare(dialog_id, expected_revision, action_id, fields)
        if dialog_id in self._pending_dialogs:
            raise DialogAccessError("dialogs.response_pending")
        operation_id = uuid4().hex
        self._operations[operation_id] = {"operation_id": operation_id, "dialog_id": dialog_id,
            "action_id": action_id, "state": "scheduled", "dispatched": False, "domain_success": None}
        self._pending_dialogs.add(dialog_id)
        while len(self._operations) > MAX_OPERATIONS:
            expired = next((key for key, value in self._operations.items()
                            if value["state"] in {"dispatched", "blocked", "failed"}), None)
            if expired is None:
                self._operations.pop(operation_id)
                self._pending_dialogs.discard(dialog_id)
                raise DialogAccessError("dialogs.response_limit")
            self._operations.pop(expired)
        arguments = dict(fields or {})
        QTimer.singleShot(0, self, lambda: self._dispatch(operation_id, expected_revision, arguments))
        return dict(self._operations[operation_id])

    def _dispatch(self, operation_id, expected_revision, fields):
        operation = self._operations[operation_id]
        identity, action_id = operation["dialog_id"], operation["action_id"]
        try:
            dialog, _snapshot, widgets = self._prepare(identity, expected_revision, action_id, fields)
            # Consume this inspected UI revision before any owner signal can
            # enter another modal loop. A lost transport reply must not allow
            # the same revision to click twice, including failed validation.
            self._dialog_versions[dialog] = self._dialog_versions.get(dialog, 0) + 1
            for field_id, value in fields.items():
                widget = widgets[field_id]
                if isinstance(widget, QLineEdit):
                    widget.setText(value)
                elif isinstance(widget, QComboBox):
                    widget.setCurrentIndex(value)
                elif isinstance(widget, (QCheckBox, QRadioButton)):
                    widget.setChecked(value)
                else:
                    widget.setValue(value)
            # Field setters emit owner signals. Never click a now-hidden,
            # destroyed, disabled or newly blocked target after those signals.
            current = self.inspect_dialog(identity)
            action = next((row for row in current["actions"] if row["action_id"] == action_id), None)
            if current["blocked_by"] or action is None or not action["enabled"]:
                raise DialogAccessError("dialogs.action_changed_after_fields")
            operation.update(state="dispatching", dispatched=True)
            if action_id == "close":
                operation["close_accepted"] = dialog.close()
            elif action_id == "reject":
                dialog.reject()
            elif action_id == "set_fields":
                pass
            else:
                button = next(button for button in self._buttons(dialog) if self._control_id(button) == action_id)
                button.click()
            operation["state"] = "dispatched"
        except DialogAccessError as exc:
            operation.update(state="blocked", error_code=str(exc))
        except Exception as exc:
            operation.update(state="failed", error_code="dialogs.response_outcome_unknown",
                             error_type=type(exc).__name__)
        finally:
            self._pending_dialogs.discard(identity)

    def operation_status(self, operation_id):
        self._thread()
        operation = self._operations.get(operation_id)
        if operation is None:
            raise DialogAccessError("dialogs.operation_unavailable")
        result = dict(operation)
        ref = self._dialogs.get(operation["dialog_id"])
        dialog = ref() if ref else None
        result["dialog_closed"] = dialog is None or not isValid(dialog) or not dialog.isVisible()
        result["dialog_state"] = "closed" if result["dialog_closed"] else "still_open"
        return result


def install_agent_dialogs(application):
    if not isinstance(application, QApplication):
        raise TypeError("dialogs.qapplication_required")
    if QThread.currentThread() != application.thread():
        raise DialogAccessError("dialogs.gui_thread_required")
    application.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    existing = getattr(application, "_agent_dialog_registry", None)
    if existing is None:
        existing = AgentDialogRegistry(application)
        application._agent_dialog_registry = existing
    return existing


def dialog_registry():
    application = QApplication.instance()
    return getattr(application, "_agent_dialog_registry", None) if application is not None else None
