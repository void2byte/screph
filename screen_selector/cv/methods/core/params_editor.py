from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Dict, Optional, Tuple

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QCheckBox,
    QComboBox,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
from screen_selector.shared.widgets.json_param_editor import JsonParamEditor
from ...settings_access import cv_method_catalog_mode_for_panel

from ...auto_tune.method_settings import MethodAutoTuneControls
from .param_normalization import (
    _SKIP,
    coerce_multi_choice_value as _coerce_multi_choice_value,
    coerce_param_value as _coerce_param_value,
    normalize_external_cv_params,
    normalize_params_against_schema,
)
from .params_store import load_method_params, save_method_params
from .registry import get_method
from .schema import ParamDef


class MethodParamsEditor(QWidget):
    params_changed = Signal(str, dict)
    step_type_changed = Signal(str)

    def __init__(
        self,
        panel,
        parent: Optional[QWidget] = None,
        *,
        include_auto_tune: bool = True,
    ):
        super().__init__(parent or panel)
        self._panel = panel
        self._mode: str = ""
        self._cv_mode = None
        # Remember the owner of each authored form; values remain in the
        # existing mode-scoped parameter store, including while Pipeline is open.
        self._authored_method_catalog_modes: dict[str, object] = {}
        self._schema: Tuple[ParamDef, ...] = ()
        self._defaults: Dict[str, Any] = {}
        self._params: Dict[str, Any] = {}
        self._widgets: Dict[str, QWidget] = {}
        self._help_targets: dict[QWidget, str] = {}
        self._help_param = ""
        self._preview_dirty_params: set[str] = set()
        self._programmable_widget = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.preview_button = None
        preview = getattr(panel, "preview", None)
        if preview is not None:
            row = QHBoxLayout()
            row.addStretch(1)
            self.preview_button = preview.create_popup_button(self)
            self.preview_button.setObjectName("cvMethodPreviewButton")
            row.addWidget(self.preview_button)
            root.addLayout(row)
        self._form_container = QWidget(self)
        self._form = QFormLayout(self._form_container)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setSpacing(4)
        self._form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        root.addWidget(self._form_container)

        self.lighting_editor_button = QPushButton(self)
        self.lighting_editor_button.setObjectName("cvLightingEditor")
        self.lighting_editor_button.hide()
        self.lighting_editor_button.clicked.connect(self._open_lighting_editor)
        root.addWidget(self.lighting_editor_button)

        self.parameter_help = QLabel(self)
        self.parameter_help.setObjectName("cvParameterHelp")
        self.parameter_help.setTextFormat(Qt.TextFormat.PlainText)
        self.parameter_help.setWordWrap(True)
        self.parameter_help.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.parameter_help.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.parameter_help.hide()
        root.addWidget(self.parameter_help)

        self._auto_tune_controls = None
        if include_auto_tune:
            self._auto_tune_controls = MethodAutoTuneControls(
                panel=self._panel,
                mode_getter=self.get_mode,
                current_params_getter=self.get_params,
                apply_params=self._apply_auto_tuned_params,
                after_apply=self._after_auto_tuned_params_applied,
                parent=self,
            )
            root.addWidget(self._auto_tune_controls)

    def set_form_spacing(self, spacing: int) -> None:
        """Configure layout density without exposing the internal form."""

        value = max(0, int(spacing))
        layout = self.layout()
        if layout is not None:
            layout.setSpacing(value)
        self._form.setSpacing(value)

    def get_mode(self) -> str:
        return self._mode

    def get_params(self) -> Dict[str, Any]:
        return dict(self._params or {})

    def params_differing_from_defaults(self) -> Dict[str, tuple[Any, Any]]:
        """Current values that are not the method defaults, as (value, default).

        A method keeps the parameters of its previous use, so a freshly
        selected method is not necessarily at its defaults.
        """
        defaults = self._defaults or {}
        return {
            name: (value, defaults[name])
            for name, value in (self._params or {}).items()
            if name in defaults and value != defaults[name]
        }

    def has_param(self, name: str) -> bool:
        target = str(name or "").strip()
        return any(
            str(getattr(param, "name", "") or "").strip() == target
            for param in tuple(self._schema or ())
        )

    def set_mode(self, mode: str) -> None:
        mode_key = str(mode or "").strip()
        previous_catalog_mode = self._authored_method_catalog_modes.get(mode_key)
        previous_method = (get_method(mode_key, cv_mode=previous_catalog_mode)
                           if previous_catalog_mode is not None else None)
        cv_mode = self._schema_catalog_mode(mode_key, context="MethodParamsEditor.set_mode")
        if mode_key == self._mode and cv_mode == self._cv_mode:
            return
        current_method = get_method(mode_key, cv_mode=cv_mode) if cv_mode is not None else None
        if mode_key == self._mode and self._mode and current_method is None:
            # Keep the authored schema/values for an unavailable selection.
            # Execution resolves the current registry independently.
            return
        preserved_params = None
        if previous_method is not None and previous_method is current_method:
            preserved_params = (dict(self._params) if mode_key == self._mode else
                                load_method_params(self._panel, mode_key, cv_mode=previous_catalog_mode))
        self._mode = mode_key
        self._cv_mode = cv_mode
        self._load_schema_and_params()
        if preserved_params is not None:
            self._params = self._normalize_params_against_schema(preserved_params, include_defaults=True)
            self._save_params()
        if current_method is not None:
            self._authored_method_catalog_modes[mode_key] = cv_mode
        self._render()
        self._refresh_auto_tune_controls()
        method = (
            get_method(self._mode, cv_mode=self._cv_mode)
            if self._mode and self._cv_mode is not None
            else None
        )
        self.step_type_changed.emit(str(getattr(method, "step_type", "") or ""))
        self._emit_params_changed()

    def capture_authored_state(self) -> dict:
        """Capture the form, including uncommitted text and catalog ownership."""
        return {
            "mode": self._mode, "cv_mode": self._cv_mode,
            "catalog_modes": deepcopy(self._authored_method_catalog_modes),
            "schema": self._schema, "defaults": deepcopy(self._defaults),
            "params": deepcopy(self._params),
            "preview_dirty": set(self._preview_dirty_params),
            "text_drafts": self._capture_text_drafts(),
        }

    def restore_authored_state(self, state: dict) -> None:
        """Restore the form without saving parameters or emitting author edits."""
        self._mode, self._cv_mode = state["mode"], state["cv_mode"]
        self._authored_method_catalog_modes = deepcopy(state["catalog_modes"])
        self._schema = state["schema"]
        self._defaults, self._params = deepcopy(state["defaults"]), deepcopy(state["params"])
        self._preview_dirty_params = set(state["preview_dirty"])
        blocked = self.blockSignals(True)
        try:
            self._render(text_drafts=state["text_drafts"])
            self._refresh_auto_tune_controls()
        finally:
            self.blockSignals(blocked)

    def _schema_catalog_mode(self, mode_key: str, *, context: str):
        requested = cv_method_catalog_mode_for_panel(self._panel, context=context)
        if requested is not None and get_method(mode_key, cv_mode=requested) is not None:
            return requested
        authored = self._authored_method_catalog_modes.get(mode_key)
        if authored is not None and get_method(mode_key, cv_mode=authored) is not None:
            # This resolves an existing authored subject only. Execution and
            # new-method catalogs still resolve the whole-program current mode.
            return authored
        return requested

    def parameter_widget(self, name: str) -> QWidget | None:
        """Resolve the current control; callers must resolve again after a rebuild."""
        widget = self._widgets.get(name)
        if isinstance(widget, NumericParamControl):
            return widget.primary_widget()
        if isinstance(widget, JsonParamEditor):
            return widget.editor
        return widget

    def _show_parameter_help(self, name: str) -> None:
        self._help_param = name
        param = next((p for p in self._schema if p.name == name), None)
        text = f"{param.label}\n{param.help}" if param is not None and param.help else ""
        self.parameter_help.setText(text)
        self.parameter_help.setVisible(bool(text))

    def eventFilter(self, watched, event):
        if not isinstance(watched, QObject) or not isinstance(event, QEvent):
            return False
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.Enter):
            name = self._help_targets.get(watched)
            if name is not None:
                self._show_parameter_help(name)
        return super().eventFilter(watched, event)

    def retranslate_ui(self) -> None:
        focused = self.focusWidget()
        focused_param = self._help_targets.get(focused)
        focused_name = focused.objectName() if focused is not None else ""
        text_drafts = self._capture_text_drafts()
        self._suspend_pending_editor_signals()
        self._cv_mode = self._schema_catalog_mode(self._mode, context="MethodParamsEditor.retranslate")
        method = (
            get_method(self._mode, cv_mode=self._cv_mode)
            if self._mode and self._cv_mode is not None
            else None
        )
        if method is not None:
            self._schema = tuple(method.get_params_schema(self._panel) or ())
            self._defaults = dict(method.get_default_params(self._panel) or {})
            self._authored_method_catalog_modes[self._mode] = self._cv_mode
        self._render(text_drafts=text_drafts)
        if focused_param is not None:
            control = self._widgets.get(focused_param)
            if control is not None:
                target = control.findChild(QWidget, focused_name) if focused_name else None
                # Layouts show newly inserted rows on the next event-loop turn.
                # Show the replacement before focusing it so deferred disposal
                # of the old focused control cannot move focus to another row.
                control.show()
                (target or self.parameter_widget(focused_param)).setFocus(
                    Qt.FocusReason.OtherFocusReason
                )
        self._refresh_auto_tune_controls()

    def reset_to_defaults(self) -> None:
        if not self._mode:
            return
        self._preview_dirty_params.clear()
        self._params = self._normalize_params_against_schema(
            dict(self._defaults or {}),
            include_defaults=True,
        )
        self._save_params()
        self._render()
        self._emit_params_changed()
        self._mark_dirty()

    def update_params(self, updates: Dict[str, Any]) -> None:
        if not self._mode:
            return
        drafts = {name: draft for name, draft in self._capture_text_drafts().items()
                  if isinstance(self._widgets.get(name), JsonParamEditor) and name not in updates}
        self._preview_dirty_params.clear()
        merged = dict(self._params or {})
        merged.update(self._normalize_external_params(updates))
        self._params = self._normalize_params_against_schema(
            merged,
            include_defaults=True,
        )
        self._save_params()
        self._render(text_drafts=drafts)
        self._emit_params_changed()
        self._mark_dirty()

    def apply_external_params(self, params: Dict[str, Any]) -> None:
        self.update_params(params)

    def _apply_auto_tuned_params(self, params: Dict[str, Any]) -> bool:
        if not self._mode:
            return False
        effective_params = dict(params or {})
        current_output_modes = self._params.get("output_mode")
        if current_output_modes:
            if isinstance(current_output_modes, (list, tuple, set)):
                effective_params["output_mode"] = list(current_output_modes)
            else:
                effective_params["output_mode"] = current_output_modes
        self.apply_external_params(effective_params)
        return True

    def _after_auto_tuned_params_applied(self) -> None:
        try:
            self._panel.apply()
        except Exception:
            pass

    def _refresh_auto_tune_controls(self) -> None:
        try:
            self._auto_tune_controls.refresh_controls()
        except Exception:
            pass

    def set_multi_choice_choice_state(
        self,
        name: str,
        choice_value: Any,
        checked: bool,
    ) -> bool:
        if not self._mode:
            return False
        key = str(name or "").strip()
        target_value = str(choice_value or "").strip().lower()
        if not key or not target_value:
            return False

        param = next(
            (
                item
                for item in tuple(self._schema or ())
                if str(getattr(item, "name", "") or "").strip() == key
            ),
            None,
        )
        if (
            param is None
            or str(getattr(param, "kind", "") or "").strip() != "multi_choice"
        ):
            return False

        current_values = _coerce_multi_choice_value(
            param,
            self._params.get(key, getattr(param, "default", None)),
        )
        normalized_current = [
            str(item or "").strip().lower()
            for item in current_values
            if str(item or "").strip()
        ]
        if checked:
            if target_value in normalized_current:
                return False
            updated = list(normalized_current) + [target_value]
        else:
            updated = [item for item in normalized_current if item != target_value]
            if not updated:
                return False

        self._params[key] = _coerce_multi_choice_value(param, updated)
        self._save_params()
        self._render()
        self._emit_params_changed()
        self._mark_dirty()
        return True

    def _load_schema_and_params(self) -> None:
        self._preview_dirty_params.clear()
        method = (
            get_method(self._mode, cv_mode=self._cv_mode)
            if self._mode and self._cv_mode is not None
            else None
        )
        if method is None:
            self._schema = ()
            self._defaults = {}
            self._params = {}
            self._emit_params_changed()
            return
        schema = tuple(method.get_params_schema(self._panel) or ())
        defaults = dict(method.get_default_params(self._panel) or {})
        stored = load_method_params(
            self._panel,
            self._mode,
            cv_mode=self._cv_mode,
        )
        self._schema = schema
        self._defaults = defaults
        merged = dict(defaults)
        merged.update(self._normalize_external_params(stored))
        self._params = self._normalize_params_against_schema(
            merged,
            include_defaults=True,
        )
        self._save_params()

    def _save_params(self) -> None:
        if not self._mode or self._cv_mode is None:
            return
        save_method_params(
            self._panel,
            self._mode,
            self._params,
            cv_mode=self._cv_mode,
        )

    def _normalize_external_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return normalize_external_cv_params(
            self._mode,
            params,
            cv_mode=self._cv_mode,
            schema=self._schema,
        )

    def _normalize_params_against_schema(
        self,
        params: Dict[str, Any],
        *,
        include_defaults: bool = False,
    ) -> Dict[str, Any]:
        return normalize_params_against_schema(
            self._schema,
            params,
            defaults=self._defaults,
            include_defaults=include_defaults,
        )

    def _clear_form(self) -> None:
        self._suspend_pending_editor_signals()
        programmable = self._programmable_widget
        self._programmable_widget = None
        if programmable is not None:
            shutdown = getattr(programmable, "shutdown", None)
            if callable(shutdown):
                shutdown()
        self._help_targets.clear()
        for widget in self._widgets.values():
            widget.blockSignals(True)
        self._widgets.clear()
        while self._form.rowCount() > 0:
            # A method switch can originate inside an outgoing control's event.
            # Removing a row destroys its widgets immediately, including active
            # NumericParamControl event filters. Dispose after Qt returns instead.
            row = self._form.takeRow(0)
            for item in (row.labelItem, row.fieldItem):
                widget = item.widget() if item is not None else None
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()

    def _render(self, *, text_drafts: dict[str, dict[str, Any]] | None = None) -> None:
        self._clear_form()
        self._refresh_lighting_editor()
        self._show_parameter_help(self._help_param)
        if not self._mode:
            self._form.addRow(QLabel(self.tr("Режим не выбран"), self))
            return
        if not self._schema:
            self._form.addRow(QLabel(self.tr("Нет параметров"), self))
            return
        operation_type = self._programmable_operation_type()
        if operation_type:
            from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget
            widget = ProgrammableOperationSettingsWidget(
                operation_type,
                self._params,
                panel=self._panel,
                parent=self._form_container,
            )
            widget.params_changed.connect(self._on_programmable_params_changed)
            widget.save_requested.connect(self._save_programmable_method)
            self._programmable_widget = widget
            self._form.addRow(widget)
            return
        for p in self._schema:
            w = self._create_widget_for_param(p)
            self._widgets[p.name] = w
            w.setObjectName(f"cvParam_{p.name}")
            w.setAccessibleName(p.label)
            w.setAccessibleDescription(p.help)
            w.setToolTip(p.help)
            primary = self.parameter_widget(p.name)
            if isinstance(w, JsonParamEditor):
                primary.setAccessibleName(p.label)
            if primary is not w:
                primary.setObjectName(f"cvParam_{p.name}_input")
                w.setFocusProxy(primary)
            label = QLabel(p.label, self)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setToolTip(p.help)
            label.setBuddy(primary)
            self._form.addRow(label, w)
            for target in (label, w, *w.findChildren(QWidget)):
                self._help_targets[target] = p.name
                target.installEventFilter(self)
            self._restore_text_draft(w, (text_drafts or {}).get(p.name))

    def _refresh_lighting_editor(self) -> None:
        method = get_method(self._mode, cv_mode=self._cv_mode) if self._mode and self._cv_mode is not None else None
        visible = getattr(method, "step_type", "") == "image_lighting"
        self.lighting_editor_button.setVisible(visible)
        self.lighting_editor_button.setText(self.tr("Открыть редактор освещения"))
        self.lighting_editor_button.setAccessibleName(self.tr("Открыть редактор освещения"))
        if visible:
            from screen_selector.cv.lighting.integration import lighting_editor_unavailable_reason
            reason = lighting_editor_unavailable_reason(self)
            self.lighting_editor_button.setEnabled(not reason)
            self.lighting_editor_button.setToolTip(reason)

    def _open_lighting_editor(self) -> None:
        from screen_selector.cv.lighting.integration import open_lighting_editor
        open_lighting_editor(self)

    def _on_programmable_params_changed(self, params: dict) -> None:
        """Persist the complete contract; schema normalization would discard it."""

        if not self._programmable_operation_type():
            return
        self._preview_dirty_params.clear()
        self._params = dict(params or {})
        self._save_params()
        self._emit_params_changed()
        self._mark_dirty()

    def _save_programmable_method(self, title: str, params: dict) -> None:
        widget = self._programmable_widget
        if widget is None:
            return
        try:
            from screen_selector.cv.programmable.presets import save_method_for_panel
            save_method_for_panel(
                self._panel, title, self._programmable_operation_type(), params,
            )
        except Exception as exc:
            widget._set_status(self.tr("Не удалось сохранить операцию: {error}").format(error=exc))
            return
        widget.record_saved_preset(title)

    def _programmable_operation_type(self) -> str:
        """Resolve catalog and preset names to their registered step type."""

        if not self._mode or self._cv_mode is None:
            return ""
        method = get_method(self._mode, cv_mode=self._cv_mode)
        step_type = str(getattr(method, "step_type", "") or "")
        return step_type if step_type in {"python_code", "ai_request"} else ""

    @staticmethod
    def _line_editor(widget: QWidget) -> QLineEdit | None:
        if isinstance(widget, QLineEdit):
            return widget
        if isinstance(widget, NumericParamControl):
            primary = widget.primary_widget()
            line_edit_getter = getattr(primary, "lineEdit", None)
            if callable(line_edit_getter):
                return line_edit_getter()
        return None

    def _capture_text_drafts(self) -> dict[str, dict[str, Any]]:
        drafts: dict[str, dict[str, Any]] = {}
        for name, widget in self._widgets.items():
            if isinstance(widget, JsonParamEditor):
                cursor = widget.editor.textCursor()
                drafts[name] = {"kind": "json", "text": widget.text(), "cursor": cursor.position(),
                                "anchor": cursor.anchor(), "focused": widget.editor.hasFocus()}
                continue
            editor = self._line_editor(widget)
            if editor is None:
                continue
            drafts[name] = {
                "text": editor.text(),
                "modified": editor.isModified(),
                "cursor": editor.cursorPosition(),
                "selection_start": editor.selectionStart(),
                "selection_length": len(editor.selectedText()),
                "focused": editor.hasFocus(),
            }
        return drafts

    def _suspend_pending_editor_signals(self) -> None:
        for widget in self._widgets.values():
            if isinstance(widget, JsonParamEditor):
                widget.blockSignals(True)
                widget.editor.blockSignals(True)
            editor = self._line_editor(widget)
            if editor is not None:
                editor.blockSignals(True)
            if isinstance(widget, NumericParamControl):
                widget.primary_widget().blockSignals(True)

    @classmethod
    def _restore_text_draft(
        cls,
        widget: QWidget,
        draft: dict[str, Any] | None,
    ) -> None:
        if not draft:
            return
        if isinstance(widget, JsonParamEditor):
            from PySide6.QtGui import QTextCursor
            widget.set_draft_text(str(draft.get("text") or ""))
            cursor = widget.editor.textCursor()
            limit = max(0, widget.editor.document().characterCount() - 1)
            cursor.setPosition(max(0, min(int(draft.get("anchor", limit)), limit)))
            cursor.setPosition(max(0, min(int(draft.get("cursor", limit)), limit)), QTextCursor.MoveMode.KeepAnchor)
            widget.editor.setTextCursor(cursor)
            if draft.get("focused"):
                widget.editor.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        editor = cls._line_editor(widget)
        if editor is None:
            return
        modified = bool(draft.get("modified", False))
        if modified:
            editor.setText(str(draft.get("text") or ""))
        editor.setModified(modified)
        text = editor.text()
        selection_start = int(draft.get("selection_start", -1))
        selection_length = int(draft.get("selection_length", 0))
        if selection_start >= 0 and selection_length > 0:
            editor.setSelection(selection_start, selection_length)
        else:
            editor.setCursorPosition(
                max(0, min(int(draft.get("cursor", len(text))), len(text)))
            )
        if draft.get("focused"):
            editor.setFocus(Qt.FocusReason.OtherFocusReason)

    def _create_widget_for_param(self, p: ParamDef) -> QWidget:
        if p.kind == "json":
            w = JsonParamEditor(self._params.get(p.name, p.default), self)
            w.valueCommitted.connect(lambda value, name=p.name: self._on_param_changed(name, value))
            return w
        if p.kind in {"int", "float"}:
            w = NumericParamControl(p, self._params.get(p.name, p.default), self)
            w.previewValueChanged.connect(
                lambda v, name=p.name: self._on_param_preview_changed(name, v)
            )
            w.valueCommitted.connect(
                lambda _old, new, name=p.name: self._on_param_changed(name, new)
            )
            return w
        if p.kind == "bool":
            w = QCheckBox(self)
            w.setChecked(bool(self._params.get(p.name, p.default)))
            w.toggled.connect(
                lambda v, name=p.name: self._on_param_changed(name, bool(v))
            )
            return w
        if p.kind == "choice":
            w = QComboBox(self)
            for c in p.choices or ():
                w.addItem(str(c.label), c.value)
            current_val = self._params.get(p.name, p.default)
            idx = w.findData(current_val)
            if idx < 0:
                idx = w.findText(str(current_val))
            if idx >= 0:
                w.setCurrentIndex(idx)
            w.currentIndexChanged.connect(
                lambda _, name=p.name, cb=w: self._on_param_changed(
                    name, cb.currentData()
                )
            )
            return w
        if p.kind == "multi_choice":
            container = QWidget(self)
            row = QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            current_values = {
                str(item or "").strip().lower()
                for item in _coerce_multi_choice_value(
                    p,
                    self._params.get(p.name, p.default),
                )
            }
            checkboxes: list[tuple[str, QCheckBox]] = []
            for c in p.choices or ():
                choice_value = str(getattr(c, "value", "") or "").strip().lower()
                cb = QCheckBox(str(c.label), container)
                cb.setObjectName(f"cvParam_{p.name}_{choice_value}")
                cb.setAccessibleName(f"{p.label}: {c.label}")
                cb.setAccessibleDescription(p.help)
                cb.setChecked(choice_value in current_values)
                checkboxes.append((choice_value, cb))
                row.addWidget(cb)
            row.addStretch(1)
            if checkboxes:
                container.setFocusProxy(checkboxes[0][1])

            def _emit_multi_choice(name=p.name, items=checkboxes):
                selected = [value for value, checkbox in items if checkbox.isChecked()]
                if not selected and items:
                    value, checkbox = items[0]
                    checkbox.blockSignals(True)
                    checkbox.setChecked(True)
                    checkbox.blockSignals(False)
                    selected = [value]
                self._on_param_changed(name, list(selected))

            for _value, checkbox in checkboxes:
                checkbox.toggled.connect(
                    lambda _checked, emit=_emit_multi_choice: emit()
                )
            return container
        if p.kind == "str":
            w = QLineEdit(self)
            w.setText(str(self._params.get(p.name, p.default) or ""))
            if self._mode == "Depth" and p.name in {"model_path", "depth_path"}:
                from ...panel.depth_result import add_depth_path_picker
                add_depth_path_picker(w, p.name)
            w.editingFinished.connect(
                lambda name=p.name, le=w: self._on_param_changed(name, le.text())
            )
            return w
        return QLabel(self.tr("Неподдерживаемый тип"), self)

    def _set_param_value(self, name: str, value: Any) -> bool:
        if not self._mode:
            return False
        param = next(
            (
                item
                for item in tuple(self._schema or ())
                if str(getattr(item, "name", "") or "").strip()
                == str(name or "").strip()
            ),
            None,
        )
        if param is not None:
            coerced = _coerce_param_value(param, value)
            if coerced is not _SKIP:
                equal = (json.dumps(self._params.get(name), sort_keys=True, allow_nan=False)
                         == json.dumps(coerced, sort_keys=True, allow_nan=False)
                         if param.kind == "json" else self._params.get(name) == coerced)
                if equal:
                    return False
                self._params[name] = coerced
                return True
        else:
            if self._params.get(name) == value:
                return False
            self._params[name] = value
            return True
        return False

    def _on_param_preview_changed(self, name: str, value: Any) -> None:
        if not self._set_param_value(name, value):
            return
        self._preview_dirty_params.add(str(name or ""))
        self._emit_params_changed()
        self._mark_preview_dirty_debounced()

    def _on_param_changed(self, name: str, value: Any) -> None:
        preview_dirty = str(name or "") in self._preview_dirty_params
        changed = self._set_param_value(name, value)
        if not changed and not preview_dirty:
            return
        self._preview_dirty_params.discard(str(name or ""))
        self._save_params()
        self._emit_params_changed()
        self._mark_dirty()

    def _emit_params_changed(self) -> None:
        if not self._mode:
            return
        try:
            self.params_changed.emit(self._mode, dict(self._params or {}))
        except Exception:
            pass

    def _mark_dirty(self) -> None:
        try:
            self._panel._mark_params_dirty()
        except Exception:
            try:
                setattr(self._panel, "_params_dirty", True)
            except Exception:
                pass

    def _mark_preview_dirty_debounced(self) -> None:
        from ...pipeline.authoring_scope import active_trial_scope
        scope = active_trial_scope(self._panel)
        if scope is not None:
            scope.authored()
            return
        try:
            setattr(self._panel, "_params_dirty", True)
        except Exception:
            pass
        try:
            request_recalculate = getattr(
                self._panel,
                "request_auto_recalculate_result",
                None,
            )
            if callable(request_recalculate):
                request_recalculate("method_parameter_preview")
        except Exception:
            pass
