from __future__ import annotations

import logging
from typing import Dict, Optional, TYPE_CHECKING

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
    QHBoxLayout,
)

from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
from screen_selector.shared.widgets.json_param_editor import JsonParamEditor

from ...auto_tune.method_settings import (
    MethodAutoTuneControls,
    resolve_auto_tune_mode_for_step_type,
)
from ...methods.core.output_modes import DEFAULT_OUTPUT_MODES, normalize_output_modes
from ...panel.settings_access import (
    load_cv_panel_step_settings_window_geometry_for_panel,
    save_cv_panel_step_settings_window_geometry_for_panel,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.close_on_outside_click import install_close_on_outside_click
from ui_common.palette import make_secondary
from ..compatibility import analyze_pipeline_spec
from ..models import StepSpec, pipeline_spec_semantic_digest
from ..mutation_service import clone_pipeline_spec
from ..registry import (
    get_step_descriptors_from_registry,
    get_step_definitions_from_registry,
    get_step_title,
    merge_params_with_defaults,
)
from ..auto_tune import _apply_tuned_params_to_step
from .descriptor_presenter import build_descriptor_detail_rows

if TYPE_CHECKING:
    from .editor_widget import PipelineEditor

logger = logging.getLogger(__name__)

class StepSettingsDialog(QDialog):
    def __init__(
        self,
        editor: "PipelineEditor",
        step: StepSpec,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent or editor)
        self._editor = editor
        self._scope_generation = getattr(getattr(editor, "authoring_scope", None), "generation", 0)
        self._step_id = str(getattr(step, "id", "") or "")
        self._step_type = str(getattr(step, "type", "") or "")
        self._cv_mode = getattr(getattr(editor, "get_spec", lambda: None)(), "cv_mode", "general")

        self.setWindowTitle(
            self.tr("Конвейер · {title}").format(
                title=get_step_title(self._step_type, cv_mode=self._cv_mode)
            )
        )
        self.setModal(False)
        install_close_on_outside_click(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        preview = getattr(getattr(editor, "_panel", None), "preview", None)
        self.preview_button = None
        if preview is not None:
            row = QHBoxLayout()
            row.addStretch(1)
            self.preview_button = preview.create_popup_button(self)
            self.preview_button.setObjectName("cvStepPreviewButton")
            self.preview_button.clicked.disconnect()
            self.preview_button.clicked.connect(self._open_large_preview)
            row.addWidget(self.preview_button)
            root.addLayout(row)

        self.preview_settings = QWidget(self)
        settings_layout = QVBoxLayout(self.preview_settings)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        settings_layout.setSpacing(8)
        root.addWidget(self.preview_settings, 1)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        settings_layout.addWidget(self._scroll, 1)

        self._body = QWidget(self._scroll)
        self._form = QFormLayout(self._body)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setSpacing(6)
        self._scroll.setWidget(self._body)
        install_scroll_area_content_guard(self._scroll, self._body)

        self._widgets: Dict[str, QWidget] = {}
        self._param_labels: Dict[str, QLabel] = {}
        self._programmable_widget = None
        self._pending_numeric_preview: tuple[str, object] | None = None
        self._auto_tune_base_spec = None
        self._auto_tune_base_generation: int | None = None
        self._auto_tune_current_params: dict | None = None
        self._numeric_preview_timer = QTimer(self)
        self._numeric_preview_timer.setSingleShot(True)
        self._numeric_preview_timer.timeout.connect(self._flush_numeric_preview)
        self._render()

        self._auto_tune_controls = MethodAutoTuneControls(
            panel=getattr(self._editor, "_panel", None),
            mode_getter=lambda: resolve_auto_tune_mode_for_step_type(
                self._step_type,
                cv_mode=self._cv_mode,
            ),
            current_params_getter=self._snapshot_auto_tune_params,
            apply_params=self._apply_auto_tuned_params,
            after_apply=self._after_auto_tuned_params_applied,
            parent=self,
        )
        settings_layout.addWidget(self._auto_tune_controls)
        if self._step_type in {"python_code", "ai_request"}:
            self._auto_tune_controls.setVisible(False)
        if getattr(getattr(editor, "authoring_scope", None), "active", False):
            self._auto_tune_controls.setEnabled(False)
            self._auto_tune_controls.setToolTip(self.tr("В вариантах параметры настраиваются вручную на выбранном входе."))
        self._restore_geometry()

    def _open_large_preview(self):
        from ...panel.constants import UI_MODE_PIPELINE_LINEAR

        preview = self._editor._panel.preview
        preview.processing_preview.editing_stage(UI_MODE_PIPELINE_LINEAR, self._step_id)
        return preview.show_large_preview(origin=self.preview_button, settings_dialog=self)

    def _preview_editing_context(self, *, finish=False):
        from ...panel.constants import UI_MODE_PIPELINE_LINEAR

        preview = getattr(getattr(self._editor, "_panel", None), "preview", None)
        selection = getattr(preview, "processing_preview", None)
        if selection is not None:
            handler = selection.finish_editing_stage if finish else selection.editing_stage
            handler(UI_MODE_PIPELINE_LINEAR, self._step_id)

    def showEvent(self, event):
        self._preview_editing_context()
        super().showEvent(event)

    def closeEvent(self, event) -> None:
        self._preview_editing_context(finish=True)
        self._numeric_preview_timer.stop()
        self._pending_numeric_preview = None
        self._shutdown_programmable_controls()
        try:
            self._save_geometry()
        except Exception as exc:
            logger.debug(
                "Step settings dialog: failed to save geometry step_type=%s",
                self._step_type,
                exc_info=exc,
            )
        try:
            super().closeEvent(event)
        except Exception as exc:
            logger.debug(
                "Step settings dialog: super().closeEvent failed step_type=%s",
                self._step_type,
                exc_info=exc,
            )

    def done(self, result: int) -> None:
        self._preview_editing_context(finish=True)
        # Escape/reject hides QDialog without delivering closeEvent.
        self._numeric_preview_timer.stop()
        self._pending_numeric_preview = None
        self._shutdown_programmable_controls()
        super().done(result)

    def _shutdown_programmable_controls(self) -> None:
        programmable = self._programmable_widget
        self._programmable_widget = None
        if programmable is not None:
            try:
                programmable.shutdown()
            except Exception as exc:
                logger.debug(
                    "Step settings dialog: failed to stop programmable controls "
                    "step_type=%s",
                    self._step_type,
                    exc_info=exc,
                )
    def _restore_geometry(self) -> None:
        panel = getattr(self._editor, "_panel", None)
        data = load_cv_panel_step_settings_window_geometry_for_panel(
            panel,
            self._step_type,
        )
        if isinstance(data, dict):
            try:
                self.resize(int(data["w"]), int(data["h"]))
                self.move(int(data["x"]), int(data["y"]))
                return
            except Exception as exc:
                logger.debug(
                    "Step settings dialog: failed to restore saved geometry step_type=%s",
                    self._step_type,
                    exc_info=exc,
                )
        try:
            self.resize(520, 520)
        except Exception as exc:
            logger.debug(
                "Step settings dialog: failed to apply fallback size step_type=%s",
                self._step_type,
                exc_info=exc,
            )

    def _save_geometry(self) -> None:
        try:
            g = self.geometry()
            save_cv_panel_step_settings_window_geometry_for_panel(
                getattr(self._editor, "_panel", None),
                self._step_type,
                {
                    "x": int(g.x()),
                    "y": int(g.y()),
                    "w": int(g.width()),
                    "h": int(g.height()),
                },
            )
        except Exception as exc:
            logger.debug(
                "Step settings dialog: failed to persist geometry step_type=%s",
                self._step_type,
                exc_info=exc,
            )

    def _render(self) -> None:
        programmable = self._programmable_widget
        self._programmable_widget = None
        if programmable is not None:
            try:
                programmable.shutdown()
            except Exception as exc:
                logger.debug(
                    "Step settings dialog: failed to replace programmable controls "
                    "step_type=%s",
                    self._step_type,
                    exc_info=exc,
                )
        while self._form.rowCount() > 0:
            self._form.removeRow(0)
        self._widgets.clear()
        self._param_labels.clear()

        step = self._editor._get_step_by_id(self._step_id)
        if step is None:
            self._form.addRow(QLabel(self.tr("Шаг не найден"), self._body))
            return

        defs = get_step_definitions_from_registry(cv_mode=self._cv_mode)
        descriptors = get_step_descriptors_from_registry(cv_mode=self._cv_mode)
        d = defs.get(step.type)
        if d is None:
            self._form.addRow(QLabel(self.tr("Неизвестный тип шага"), self._body))
            return

        merged = merge_params_with_defaults(
            self._step_type,
            dict(step.params or {}),
            cv_mode=self._cv_mode,
        )
        descriptor = descriptors.get(step.type)
        try:
            from ...methods.core.registry import get_method_by_step_type

            method = get_method_by_step_type(step.type, cv_mode=self._cv_mode)
            if method is not None:
                descriptor = method.resolve_descriptor(merged)
        except Exception as exc:
            # Compatibility owns the fail-closed report for malformed instance
            # contracts; opening settings must still let the user repair it.
            logger.debug(
                "Step settings dialog: invalid instance descriptor step_type=%s",
                self._step_type,
                exc_info=exc,
            )
        compatibility = analyze_pipeline_spec(self._editor.get_spec()).get(self._step_id)
        if descriptor is not None:
            try:
                for row_label, row_value in build_descriptor_detail_rows(
                    descriptor,
                    compatibility=compatibility,
                ):
                    if not str(row_value or "").strip():
                        continue
                    value_widget = QLabel(str(row_value), self._body)
                    value_widget.setWordWrap(True)
                    make_secondary(value_widget)
                    self._form.addRow(QLabel(str(row_label), self._body), value_widget)
            except Exception as exc:
                logger.debug(
                    "Step settings dialog: failed to render descriptor detail rows step_type=%s",
                    self._step_type,
                    exc_info=exc,
                )

        if self._step_type in {"python_code", "ai_request"}:
            from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget

            try:
                widget = ProgrammableOperationSettingsWidget(
                    self._step_type,
                    merged,
                    panel=getattr(self._editor, "_panel", None),
                    parent=self._body,
                )
            except Exception as exc:
                logger.warning(
                    "Step settings dialog: failed to build programmable controls "
                    "step_type=%s",
                    self._step_type,
                    exc_info=exc,
                )
                message = QLabel(
                    self.tr(
                        "Параметры программируемой операции несовместимы: {error}"
                    ).format(error=str(exc)),
                    self._body,
                )
                message.setWordWrap(True)
                self._form.addRow(message)
                return
            available = set(
                getattr(compatibility, "available_before", set()) or set()
            )
            declared_inputs = set(
                getattr(compatibility, "required_inputs", set()) or set()
            ) | set(getattr(compatibility, "optional_inputs", set()) or set())
            widget.set_connected(bool(available & declared_inputs))
            widget.params_changed.connect(self._commit_programmable_params)
            widget.save_requested.connect(self._save_programmable_method)
            self._programmable_widget = widget
            self._form.addRow(widget)
            return

        if not d.params:
            self._form.addRow(QLabel(self.tr("Нет параметров"), self._body))
            return

        for p in d.params:
            if p.kind == "json":
                w = JsonParamEditor(merged.get(p.name, p.default), self._body)
                w.setObjectName(f"cvStepParam_{p.name}")
                w.setAccessibleName(p.label)
                w.editor.setObjectName(f"cvStepParam_{p.name}_input")
                w.editor.setAccessibleName(p.label)
                w.valueCommitted.connect(lambda value, name=p.name: self._commit_param(self._step_id, name, value))
            elif p.kind in {"int", "float"}:
                w = NumericParamControl(p, merged.get(p.name, p.default), self._body)
                w.previewValueChanged.connect(
                    lambda v, name=p.name: self._on_numeric_preview_changed(name, v)
                )
                w.valueCommitted.connect(
                    lambda _old, new, name=p.name: self._on_numeric_value_committed(name, new)
                )
            elif p.kind == "bool":
                w = QCheckBox(self._body)
                w.setChecked(bool(merged.get(p.name, p.default)))
                w.toggled.connect(
                    lambda v, name=p.name: self._commit_param(
                        self._step_id, name, bool(v)
                    )
                )
            elif p.kind == "choice":
                w = QComboBox(self._body)
                for c in p.choices or ():
                    w.addItem(str(c.label), c.value)
                current_val = merged.get(p.name, p.default)
                idx = w.findData(current_val)
                if idx < 0:
                    idx = w.findText(str(current_val))
                if idx >= 0:
                    w.setCurrentIndex(idx)
                w.currentIndexChanged.connect(
                    lambda _, name=p.name, cb=w: self._commit_param(
                        self._step_id, name, cb.currentData()
                    )
                )
            elif p.kind == "multi_choice":
                w = QWidget(self._body)
                row = QHBoxLayout(w)
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(8)
                current_values = set(
                    normalize_output_modes(
                        merged.get(p.name, p.default),
                        default=getattr(p, "default", DEFAULT_OUTPUT_MODES),
                    )
                )
                checkboxes: list[tuple[str, QCheckBox]] = []
                for c in p.choices or ():
                    choice_value = str(getattr(c, "value", "") or "").strip().lower()
                    cb = QCheckBox(str(c.label), self._body)
                    cb.setChecked(choice_value in current_values)
                    checkboxes.append((choice_value, cb))
                    row.addWidget(cb)
                row.addStretch(1)

                def _emit_multi_choice(name=p.name, items=checkboxes):
                    selected = [
                        value
                        for value, checkbox in items
                        if checkbox.isChecked()
                    ]
                    if not selected and items:
                        value, checkbox = items[0]
                        checkbox.blockSignals(True)
                        checkbox.setChecked(True)
                        checkbox.blockSignals(False)
                        selected = [value]
                    self._commit_param(
                        self._step_id,
                        name,
                        list(selected),
                    )

                for _value, cb in checkboxes:
                    cb.toggled.connect(
                        lambda _checked, emit=_emit_multi_choice: emit()
                    )
                setattr(w, "_cv_multi_choice_items", list(checkboxes))
            elif p.kind == "str":
                w = QLineEdit(self._body)
                w.setText(str(merged.get(p.name, p.default) or ""))
                w.editingFinished.connect(
                    lambda name=p.name, le=w: self._commit_param(
                        self._step_id, name, le.text()
                    )
                )
            else:
                w = QLabel(self.tr("Неподдерживаемый тип параметра"), self._body)
            self._widgets[p.name] = w
            label = QLabel(p.label, self._body)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setBuddy(w.editor if isinstance(w, JsonParamEditor) else w)
            self._param_labels[p.name] = label
            self._form.addRow(label, w)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Конвейер · {title}").format(
            title=get_step_title(self._step_type, cv_mode=self._cv_mode)))
        definition = get_step_definitions_from_registry(cv_mode=self._cv_mode).get(self._step_type)
        for param in getattr(definition, "params", ()):
            label = self._param_labels.get(param.name)
            if label is not None:
                label.setText(param.label)
            widget = self._widgets.get(param.name)
            if isinstance(widget, JsonParamEditor):
                widget.setAccessibleName(param.label)
                widget.retranslate_ui()
                widget.editor.setAccessibleName(param.label)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_widgets"):
            self.retranslate_ui()

    def _collect_widget_params(self) -> dict:
        if self._programmable_widget is not None:
            return self._programmable_widget.get_params()
        collected: dict = {}
        for name, widget in self._widgets.items():
            if isinstance(widget, NumericParamControl):
                collected[name] = widget.value()
            elif isinstance(widget, JsonParamEditor):
                collected[name] = widget.value()
            elif isinstance(widget, QCheckBox):
                collected[name] = bool(widget.isChecked())
            elif isinstance(widget, QComboBox):
                collected[name] = widget.currentData()
            elif isinstance(widget, QLineEdit):
                collected[name] = widget.text()
            else:
                items = getattr(widget, "_cv_multi_choice_items", None)
                if items:
                    selected = [
                        value
                        for value, checkbox in list(items)
                        if checkbox.isChecked()
                    ]
                    if selected:
                        collected[name] = list(selected)
        return merge_params_with_defaults(
            self._step_type,
            collected,
            cv_mode=self._cv_mode,
        )

    def _commit_programmable_params(self, params: dict) -> None:
        if self._step_type not in {"python_code", "ai_request"}:
            return
        if self._scope_generation != getattr(
            getattr(self._editor, "authoring_scope", None),
            "generation",
            0,
        ):
            return
        step = self._editor._get_step_by_id(self._step_id)
        if step is None:
            return
        step.params = dict(params or {})
        self._editor._notify_changed()

    def _save_programmable_method(self, title: str, params: dict) -> None:
        try:
            self._commit_programmable_params(params)
            from screen_selector.cv.programmable.presets import (
                save_method_for_panel,
            )

            preset = save_method_for_panel(
                getattr(self._editor, "_panel", None),
                title,
                self._step_type,
                dict(params or {}),
            )
            if self._programmable_widget is not None:
                self._programmable_widget.record_saved_preset(preset.title)
        except Exception as exc:
            if self._programmable_widget is not None:
                self._programmable_widget._set_status(
                    self.tr("Не удалось сохранить операцию: {error}").format(error=exc)
                )
            logger.warning(
                "Step settings dialog: failed to save programmable method "
                "step_type=%s",
                self._step_type,
                exc_info=exc,
            )

    def _snapshot_auto_tune_params(self) -> dict:
        params = self._collect_widget_params()
        self._auto_tune_base_spec = self._editor.get_spec()
        self._auto_tune_base_generation = (
            self._editor.get_pipeline_authority_generation()
        )
        self._auto_tune_current_params = dict(params)
        return params

    def _apply_auto_tuned_params(self, params: dict) -> bool:
        base_spec = self._auto_tune_base_spec
        base_generation = self._auto_tune_base_generation
        current_params = dict(self._auto_tune_current_params or {})
        self._auto_tune_base_spec = None
        self._auto_tune_base_generation = None
        self._auto_tune_current_params = None
        if base_spec is None or base_generation is None:
            return False
        candidate = clone_pipeline_spec(base_spec)
        step = next(
            (
                item
                for item in candidate.steps
                if str(item.id or "") == self._step_id
            ),
            None,
        )
        if step is None:
            return False
        step.params = merge_params_with_defaults(
            self._step_type,
            current_params,
            cv_mode=self._cv_mode,
        )
        mode = resolve_auto_tune_mode_for_step_type(
            self._step_type,
            cv_mode=self._cv_mode,
        )
        if not mode:
            return False
        _apply_tuned_params_to_step(
            step,
            mode,
            dict(params or {}),
            cv_mode=self._cv_mode,
        )
        try:
            self._editor.apply_spec_transition(
                candidate,
                expected_spec_id=base_spec.spec_id,
                expected_revision=base_spec.revision,
                expected_semantic_digest=pipeline_spec_semantic_digest(
                    base_spec
                ),
                silent=False,
                mutation_operation="auto_tune_pipeline_step_dialog",
                mutation_identity_policy="preserve",
                expected_authority_generation=base_generation,
            )
        except Exception as exc:
            logger.warning(
                "Step settings dialog: stale/rejected auto-tune "
                "step_type=%s",
                self._step_type,
                exc_info=exc,
            )
            return False
        self._render()
        return True

    def _after_auto_tuned_params_applied(self) -> None:
        try:
            self._editor._run_linear_pipeline(force_save=True)
        except Exception as exc:
            logger.debug(
                "Step settings dialog: failed to run linear pipeline after auto-tune step_type=%s",
                self._step_type,
                exc_info=exc,
            )

    def _on_numeric_preview_changed(self, name: str, value: object) -> None:
        self._pending_numeric_preview = (str(name or ""), value)
        self._numeric_preview_timer.start(90)

    def _flush_numeric_preview(self) -> None:
        pending = self._pending_numeric_preview
        self._pending_numeric_preview = None
        if not pending:
            return
        name, value = pending
        if not name:
            return
        self._commit_param(self._step_id, name, value)

    def _on_numeric_value_committed(self, name: str, value: object) -> None:
        self._numeric_preview_timer.stop()
        self._pending_numeric_preview = None
        step = self._editor._get_step_by_id(self._step_id)
        if step is not None and (step.params or {}).get(name) == value:
            return
        self._commit_param(self._step_id, name, value)

    def _commit_param(self, step_id, name, value):
        if self._scope_generation != getattr(getattr(self._editor, "authoring_scope", None), "generation", 0):
            return
        self._editor._on_step_param_changed(step_id, name, value)

