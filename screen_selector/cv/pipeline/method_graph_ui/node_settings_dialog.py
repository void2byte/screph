from __future__ import annotations

from ui_common import notifications

import json
from typing import Dict, Optional

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl, normalize_param_value
from screen_selector.shared.widgets.json_param_editor import JsonParamEditor

from ...auto_tune.method_settings import (
    MethodAutoTuneControls,
    resolve_auto_tune_mode_for_step_type,
)
from ..auto_tune import _apply_tuned_params_to_step
from ..models import StepSpec
from ..registry import get_step_definitions_from_registry, get_step_title, merge_params_with_defaults
from .catalog import graph_spec_cv_mode
from .extract_contours_contract import (
    EXTRACT_CONTOURS_CONFLICT_MODE,
    EXTRACT_CONTOURS_IMAGE_MODE,
    EXTRACT_CONTOURS_MASK_MODE,
    extract_contours_input_mode,
)
from .models import GraphNodeSpec


class AdvancedMethodNodeSettingsDialog(QDialog):
    applyRequested = Signal()
    previewRequested = Signal()
    settings_changed = Signal()

    def __init__(self, node: GraphNodeSpec, parent: Optional[QWidget] = None, *, value_fields=None):
        super().__init__(parent)
        self._node = node
        self._param_widgets: Dict[str, QWidget] = {}
        self._param_labels: Dict[str, QLabel] = {}
        self._param_defaults: Dict[str, object] = {}
        self._generic_params_edit: QPlainTextEdit | None = None
        self._control_widget = None
        self._generic_defaults: dict = {}
        self._programmable_widget = None
        graph_getter = getattr(parent, "get_graph_spec", None)
        self._graph_spec = graph_getter() if callable(graph_getter) else None
        self._cv_mode = graph_spec_cv_mode(self._graph_spec) if self._graph_spec is not None else "general"

        self.setWindowTitle(self.tr("Параметры узла · {title}").format(
            title=str(node.title or node.node_type or self.tr("Узел"))
        ))
        self.setModal(True)
        self.resize(520, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        panel = getattr(parent, "_panel", None)
        preview = getattr(panel, "preview", None)
        self.preview_button = None
        self.commit_settings = None
        if preview is not None:
            row = QHBoxLayout()
            row.addStretch(1)
            self.preview_button = preview.create_popup_button(self)
            self.preview_button.setObjectName("cvGraphStepPreviewButton")
            self.preview_button.clicked.disconnect()
            self.preview_button.clicked.connect(lambda: self.previewRequested.emit())
            row.addWidget(self.preview_button)
            root.addLayout(row)

        self.preview_settings = QWidget(self)
        settings_layout = QVBoxLayout(self.preview_settings)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        settings_layout.setSpacing(8)
        root.addWidget(self.preview_settings, 1)

        form_host = QWidget(self)
        self._form = QFormLayout(form_host)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setSpacing(8)
        settings_layout.addWidget(form_host, 1)

        self._title_edit = QLineEdit(str(node.title or node.node_type or ""), self)
        self._enabled_check = QCheckBox(self.tr("Включено"), self)
        self._enabled_check.setChecked(bool(getattr(node, "enabled", True)))

        self._form.addRow(QLabel(self.tr("Тип"), self), QLabel(str(node.node_type or ""), self))
        self._form.addRow(QLabel(self.tr("Роль"), self), QLabel(str(getattr(node.role, "value", node.role) or ""), self))
        self._form.addRow(QLabel(self.tr("Отображаемое название"), self), self._title_edit)
        self._form.addRow(QLabel(self.tr("Состояние"), self), self._enabled_check)

        self._build_param_editor()
        if self._control_widget is not None:
            self._control_widget.set_value_fields(value_fields or [])

        self._auto_tune_controls = MethodAutoTuneControls(
            panel=panel,
            mode_getter=lambda: resolve_auto_tune_mode_for_step_type(
                str(self._node.node_type or ""),
                cv_mode=self._cv_mode,
            ),
            current_params_getter=self._collect_params,
            apply_params=self._apply_auto_tuned_params,
            parent=self,
        )
        settings_layout.addWidget(self._auto_tune_controls)
        from ..authoring_scope import active_authoring_scope
        if active_authoring_scope(panel) is not None:
            self._auto_tune_controls.setEnabled(False)
            self._auto_tune_controls.setToolTip(self.tr("Параметры пробного входа настраиваются вручную."))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        reset_button = buttons.addButton(self.tr("Сбросить"), QDialogButtonBox.ButtonRole.ResetRole)
        reset_button.clicked.connect(self._reset_to_defaults)
        self._apply_button = buttons.addButton(
            self.tr("Применить"),
            QDialogButtonBox.ButtonRole.ApplyRole,
        )
        self._apply_button.clicked.connect(self._request_apply)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._connect_settings_changes()
        if (self._control_widget is not None or self._programmable_widget is not None
                or node.node_type == "filter_detections"):
            self._form.setRowVisible(0, False)
            self._form.setRowVisible(1, False)
            self._auto_tune_controls.hide()
            if self._programmable_widget is not None:
                self.resize(self.sizeHint())
            else:
                self.resize(520, self.sizeHint().height())

    def _connect_settings_changes(self):
        widgets = list(self._param_widgets.values()) + [self._title_edit, self._enabled_check]
        widgets += [self._generic_params_edit]
        for widget in widgets:
            if isinstance(widget, NumericParamControl):
                widget.valueChanged.connect(self._notify_settings_changed)
                widget.previewValueChanged.connect(self._notify_settings_changed)
            elif isinstance(widget, JsonParamEditor):
                widget.valueCommitted.connect(self._notify_settings_changed)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._notify_settings_changed)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self._notify_settings_changed)
            elif isinstance(widget, QLineEdit):
                widget.editingFinished.connect(self._notify_settings_changed)
            elif isinstance(widget, QPlainTextEdit):
                widget.textChanged.connect(self._notify_settings_changed)
        if self._programmable_widget is not None:
            self._programmable_widget.params_changed.connect(self._notify_settings_changed)
        if self._control_widget is not None:
            self._control_widget.changed.connect(self._notify_settings_changed)

    def _notify_settings_changed(self, *_args):
        self.settings_changed.emit()

    def _preview_editing_context(self, *, finish=False):
        from ...panel.constants import UI_MODE_PIPELINE_GRAPH

        preview = getattr(getattr(self.parent(), "_panel", None), "preview", None)
        selection = getattr(preview, "processing_preview", None)
        if selection is not None:
            handler = selection.finish_editing_stage if finish else selection.editing_stage
            handler(UI_MODE_PIPELINE_GRAPH, self._node.id)

    def showEvent(self, event):
        self._preview_editing_context()
        super().showEvent(event)

    def _request_apply(self) -> None:
        try:
            self.get_result()
        except Exception as exc:
            notifications.warning(self, self.tr("Некорректные настройки"), str(exc))
            return
        self.applyRequested.emit()

    def _set_widget_value(self, widget: QWidget, value: object) -> None:
        if isinstance(widget, NumericParamControl):
            widget.set_value(value)
        elif isinstance(widget, JsonParamEditor):
            widget.set_value(value)
        elif isinstance(widget, QSpinBox):
            widget.setValue(int(value or 0))
        elif isinstance(widget, QDoubleSpinBox):
            widget.setValue(float(value or 0.0))
        elif isinstance(widget, QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QComboBox):
            index = widget.findData(value)
            if index < 0:
                index = widget.findText(str(value))
            if index >= 0:
                widget.setCurrentIndex(index)
        elif isinstance(widget, QLineEdit):
            widget.setText(str(value or ""))

    def _reset_to_defaults(self) -> None:
        if self._programmable_widget is not None:
            from screen_selector.cv.programmable.contracts import default_params
            self._programmable_widget.set_params(default_params(str(self._node.node_type or "")))
            return
        if self._control_widget is not None:
            self._control_widget.reset()
            return

        if self._param_widgets:
            for name, widget in self._param_widgets.items():
                self._set_widget_value(widget, self._param_defaults.get(name))
            return

        if self._generic_params_edit is not None:
            self._generic_params_edit.setPlainText(
                json.dumps(self._generic_defaults, ensure_ascii=False, indent=2, sort_keys=True)
            )

    def _build_param_editor(self) -> None:
        node_type = str(self._node.node_type or "")
        from .composition_settings import GraphCompositionSettings
        if GraphCompositionSettings.supports(node_type):
            self._control_widget = GraphCompositionSettings(node_type, dict(self._node.params or {}), self, cv_mode=self._cv_mode)
            self._form.addRow(self._control_widget)
            return
        if node_type in {"python_code", "ai_request"}:
            from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget
            panel = getattr(self.parent(), "_panel", None)
            self._programmable_widget = ProgrammableOperationSettingsWidget(
                node_type,
                dict(self._node.params or {}),
                panel=panel,
                parent=self,
                wide_layout=True,
            )
            has_incoming_edge = any(
                bool(edge.enabled)
                and str(edge.target_node_id or "") == str(self._node.id or "")
                for edge in tuple(getattr(self._graph_spec, "edges", ()) or ())
            )
            self._programmable_widget.set_connected(has_incoming_edge)
            self._programmable_widget.save_requested.connect(
                self._save_programmable_method
            )
            self._form.addRow(self._programmable_widget)
            return
        from .control_settings import GraphControlSettings
        if GraphControlSettings.supports(node_type):
            self._control_widget = GraphControlSettings(node_type, dict(self._node.params or {}), self)
            self._form.addRow(self._control_widget)
            return

        defs = get_step_definitions_from_registry(cv_mode=self._cv_mode)
        definition = defs.get(node_type)
        if definition is not None and getattr(definition, "params", None):
            from .parameter_validation import validate_graph_node_params
            try:
                validate_graph_node_params(node_type, self._node.params, cv_mode=self._cv_mode)
            except (ValueError, TypeError) as exc:
                label = QLabel(self.tr(
                    "Сохранённые параметры некорректны: {error}\n"
                    "Исправьте исходные значения ниже или нажмите «Сбросить»."
                ).format(error=exc), self)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                self._form.addRow(label)
                self._add_raw_params_editor(self._node.params, definition.default_params)
                return
            merged = merge_params_with_defaults(
                node_type,
                dict(self._node.params or {}),
                cv_mode=self._cv_mode,
            )
            extract_mode = ""
            if node_type == "extract_contours" and self._graph_spec is not None:
                extract_mode = extract_contours_input_mode(
                    self._graph_spec,
                    str(self._node.id or ""),
                )
                mode_text = {
                    EXTRACT_CONTOURS_MASK_MODE: self.tr(
                        "Стандартный · готовая mask → contours"
                    ),
                    EXTRACT_CONTOURS_IMAGE_MODE: self.tr(
                        "Расширенный · image → gray/blur/Canny → contours"
                    ),
                    EXTRACT_CONTOURS_CONFLICT_MODE: self.tr(
                        "Конфликт · одновременно подключены mask и image"
                    ),
                }.get(extract_mode, self.tr("Не выбран · подключите mask или image"))
                mode_value = QLabel(mode_text, self)
                mode_value.setWordWrap(True)
                mode_value.setStyleSheet("QLabel { font-weight: 600; }")
                self._form.addRow(QLabel(self.tr("Режим по входу"), self), mode_value)

            advanced_names = {
                "threshold1",
                "threshold2",
                "blur",
                "aperture_size",
                "l2gradient",
            }
            for param in definition.params:
                widget: QWidget
                current_value = merged.get(param.name, param.default)
                self._param_defaults[param.name] = param.default
                if param.kind == "json":
                    widget = JsonParamEditor(current_value, self)
                    widget.setObjectName(f"cvNodeParam_{param.name}")
                    widget.setAccessibleName(param.label)
                    widget.editor.setObjectName(f"cvNodeParam_{param.name}_input")
                    widget.editor.setAccessibleName(param.label)
                elif param.kind in {"int", "float"}:
                    widget = NumericParamControl(param, current_value, self)
                elif param.kind == "bool":
                    check = QCheckBox(self)
                    check.setChecked(bool(current_value))
                    widget = check
                elif param.kind == "choice":
                    combo = QComboBox(self)
                    for choice in param.choices or ():
                        combo.addItem(str(choice.label), choice.value)
                    index = combo.findData(current_value)
                    if index < 0:
                        index = combo.findText(str(current_value))
                    if index >= 0:
                        combo.setCurrentIndex(index)
                    widget = combo
                else:
                    edit = QLineEdit(str(current_value or ""), self)
                    widget = edit
                widget.setObjectName(f"cvNodeParam_{param.name}")
                widget.setAccessibleName(param.label)
                self._param_widgets[param.name] = widget
                help_text = str(getattr(param, "help", "") or "").strip()
                if node_type == "extract_contours" and param.name in advanced_names:
                    advanced_active = extract_mode == EXTRACT_CONTOURS_IMAGE_MODE
                    widget.setEnabled(advanced_active)
                    if not advanced_active:
                        inactive_help = self.tr(
                            "Параметр станет доступен после подключения входа Image "
                            "и включения расширенного режима."
                        )
                        help_text = "\n".join(
                            item for item in (help_text, inactive_help) if item
                        )
                label = QLabel(str(param.label or param.name), self)
                label.setTextFormat(Qt.TextFormat.PlainText)
                self._param_labels[param.name] = label
                if help_text:
                    label.setToolTip(help_text)
                    widget.setToolTip(help_text)
                if isinstance(widget, NumericParamControl):
                    label.setBuddy(widget.primary_widget())
                elif isinstance(widget, JsonParamEditor):
                    label.setBuddy(widget.editor)
                else:
                    label.setBuddy(widget)
                self._form.addRow(label, widget)
            return

        label = QLabel(
            self.tr("Для этого блока не зарегистрирована типизированная схема параметров. "
                    "Вы всё ещё можете редактировать raw-параметры как JSON."),
            self,
        )
        label.setWordWrap(True)
        self._form.addRow(QLabel(self.tr("Параметры"), self), label)
        self._add_raw_params_editor(self._node.params, self._node.params)

    def _add_raw_params_editor(self, params: dict, defaults: dict) -> None:
        json_edit = QPlainTextEdit(self)
        json_edit.setObjectName("cvNodeRawParams")
        json_edit.setAccessibleName(self.tr("JSON параметров"))
        json_edit.setPlaceholderText(self.tr("Введите JSON"))
        json_edit.setPlainText(json.dumps(dict(params or {}), ensure_ascii=False, indent=2, sort_keys=True))
        json_edit.setMinimumHeight(180)
        self._generic_params_edit = json_edit
        self._generic_defaults = dict(defaults or {})
        self._form.addRow(QLabel(self.tr("JSON параметров"), self), json_edit)

    def retranslate_ui(self) -> None:
        definition = get_step_definitions_from_registry(cv_mode=self._cv_mode).get(str(self._node.node_type or ""))
        for param in getattr(definition, "params", ()):
            label = self._param_labels.get(param.name)
            if label is not None:
                label.setText(param.label)
            widget = self._param_widgets.get(param.name)
            if widget is not None:
                widget.setAccessibleName(param.label)
                widget.setToolTip(param.help)
            if label is not None:
                label.setToolTip(param.help)
            if isinstance(widget, QComboBox):
                for choice in param.choices:
                    index = widget.findData(choice.value)
                    if index >= 0:
                        widget.setItemText(index, choice.label)
            elif isinstance(widget, NumericParamControl):
                control = widget.primary_widget()
                control.setAccessibleName(param.label)
                control.setToolTip(param.help)
                control.setSuffix(param.suffix)
                control.setSpecialValueText(param.special_value_text)
            if isinstance(widget, JsonParamEditor):
                widget.setAccessibleName(param.label)
                widget.retranslate_ui()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_param_widgets"):
            self.retranslate_ui()

    def _collect_params(self) -> dict:
        if self._programmable_widget is not None:
            params = self._programmable_widget.get_params()
            from screen_selector.cv.programmable.contracts import resolve_contract
            resolve_contract(params, str(self._node.node_type or ""))
            return params
        if self._control_widget is not None:
            return self._control_widget.get_params()

        if self._param_widgets:
            collected: dict = {}
            for name, widget in self._param_widgets.items():
                if isinstance(widget, NumericParamControl):
                    collected[name] = widget.value()
                elif isinstance(widget, JsonParamEditor):
                    if not widget.is_valid():
                        raise ValueError(self.tr("Параметр {name} содержит некорректный JSON.").format(name=name))
                    widget.commit()
                    collected[name] = widget.value()
                elif isinstance(widget, QSpinBox):
                    collected[name] = int(widget.value())
                elif isinstance(widget, QDoubleSpinBox):
                    collected[name] = float(widget.value())
                elif isinstance(widget, QCheckBox):
                    collected[name] = bool(widget.isChecked())
                elif isinstance(widget, QComboBox):
                    collected[name] = widget.currentData()
                elif isinstance(widget, QLineEdit):
                    collected[name] = widget.text()
            return collected

        if self._generic_params_edit is not None:
            raw = str(self._generic_params_edit.toPlainText() or "").strip()
            if not raw:
                return {}
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("Params JSON must contain an object.")
            return dict(parsed)

        return dict(self._node.params or {})

    def _apply_auto_tuned_params(self, params: dict) -> bool:
        node_type = str(self._node.node_type or "")
        mode = resolve_auto_tune_mode_for_step_type(node_type, cv_mode=self._cv_mode)
        if not mode:
            return False
        current = self._collect_params()
        step = StepSpec(id=str(self._node.id or "node"), type=node_type, params=current)
        _apply_tuned_params_to_step(
            step,
            mode,
            dict(params or {}),
            cv_mode=self._cv_mode,
        )
        self._set_params_to_widgets(dict(step.params or {}))
        return True

    def _set_params_to_widgets(self, params: dict) -> None:
        if self._programmable_widget is not None:
            self._programmable_widget.set_params(dict(params or {}))
            return
        if self._control_widget is not None:
            self._control_widget.set_params(dict(params or {}))
            return

        if self._param_widgets:
            merged = merge_params_with_defaults(
                str(self._node.node_type or ""),
                dict(params or {}),
                cv_mode=self._cv_mode,
            )
            for name, widget in self._param_widgets.items():
                if name in merged:
                    self._set_widget_value(widget, merged.get(name))
            return

        if self._generic_params_edit is not None:
            self._generic_params_edit.setPlainText(
                json.dumps(
                    dict(params or {}),
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )

    def get_result(self) -> tuple[str, bool, dict]:
        params = self._collect_params()
        from .parameter_validation import validate_graph_node_params
        validate_graph_node_params(self._node.node_type, params, cv_mode=self._cv_mode)
        title = str(self._title_edit.text() or "").strip() or str(
            self._node.title
            or get_step_title(str(self._node.node_type or ""), cv_mode=self._cv_mode)
            or self._node.node_type
            or "Node"
        )
        enabled = bool(self._enabled_check.isChecked())
        return title, enabled, params

    def accept(self) -> None:
        try:
            self.get_result()
        except Exception as exc:
            notifications.warning(self, self.tr("Некорректные настройки"), str(exc))
            return
        super().accept()

    def closeEvent(self, event) -> None:
        self._preview_editing_context(finish=True)
        if self._programmable_widget is not None:
            self._programmable_widget.shutdown()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._preview_editing_context(finish=True)
        if self._programmable_widget is not None:
            self._programmable_widget.shutdown()
        super().done(result)

    def _save_programmable_method(self, title: str, params: dict) -> None:
        widget = self._programmable_widget
        if widget is None:
            return
        try:
            from screen_selector.cv.programmable.presets import save_method_for_panel
            save_method_for_panel(
                getattr(self.parent(), "_panel", None),
                title,
                str(self._node.node_type or ""),
                params,
            )
        except Exception as exc:
            widget._set_status(self.tr("Не удалось сохранить операцию: {error}").format(error=exc))
            return
        widget.record_saved_preset(title)
