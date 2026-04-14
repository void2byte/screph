from __future__ import annotations

import logging
from typing import Dict, Optional, TYPE_CHECKING

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
    QHBoxLayout,
)

from ...methods.core.output_modes import DEFAULT_OUTPUT_MODES, normalize_output_modes
from ..compatibility import analyze_pipeline_spec
from ..models import StepSpec
from ..registry import (
    get_step_descriptors_from_registry,
    get_step_definitions_from_registry,
    get_step_title,
    merge_params_with_defaults,
)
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
        self._step_id = str(getattr(step, "id", "") or "")
        self._step_type = str(getattr(step, "type", "") or "")

        self.setWindowTitle(f"Pipeline · {get_step_title(self._step_type)}")
        self.setModal(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(self._scroll, 1)

        self._body = QWidget(self._scroll)
        self._form = QFormLayout(self._body)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setSpacing(6)
        self._scroll.setWidget(self._body)

        self._widgets: Dict[str, QWidget] = {}
        self._render()
        self._restore_geometry()

    def closeEvent(self, event) -> None:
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

    def _settings_key(self) -> str:
        k = str(self._step_type or "unknown").strip() or "unknown"
        return f"cv_panel.pipeline.step_settings_window.{k}"

    def _restore_geometry(self) -> None:
        sm = getattr(getattr(self._editor, "_panel", None), "mw", None)
        sm = getattr(sm, "settings_manager", None)
        if not sm:
            try:
                self.resize(520, 520)
            except Exception as exc:
                logger.debug("Step settings dialog: failed to apply default size without settings manager", exc_info=exc)
            return
        try:
            data = sm.get_setting(self._settings_key(), None) if sm else None
        except Exception as exc:
            logger.debug(
                "Step settings dialog: failed to read saved geometry step_type=%s",
                self._step_type,
                exc_info=exc,
            )
            data = None
        if isinstance(data, dict):
            try:
                x = int(data.get("x"))
                y = int(data.get("y"))
                w = int(data.get("w"))
                h = int(data.get("h"))
                if w > 120 and h > 120:
                    self.resize(w, h)
                if -20000 < x < 20000 and -20000 < y < 20000:
                    self.move(x, y)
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
        sm = getattr(getattr(self._editor, "_panel", None), "mw", None)
        sm = getattr(sm, "settings_manager", None)
        if not sm:
            return
        try:
            g = self.geometry()
            sm.set_setting(
                self._settings_key(),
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
        while self._form.rowCount() > 0:
            self._form.removeRow(0)
        self._widgets.clear()

        step = self._editor._get_step_by_id(self._step_id)
        if step is None:
            self._form.addRow(QLabel(self.tr("Шаг не найден"), self._body))
            return

        defs = get_step_definitions_from_registry()
        descriptors = get_step_descriptors_from_registry()
        d = defs.get(step.type)
        if d is None:
            self._form.addRow(QLabel(self.tr("Неизвестный тип шага"), self._body))
            return

        descriptor = descriptors.get(step.type)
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
                    value_widget.setStyleSheet("QLabel { color: rgba(190, 190, 205, 210); }")
                    self._form.addRow(QLabel(str(row_label), self._body), value_widget)
            except Exception as exc:
                logger.debug(
                    "Step settings dialog: failed to render descriptor detail rows step_type=%s",
                    self._step_type,
                    exc_info=exc,
                )

        merged = merge_params_with_defaults(self._step_type, dict(step.params or {}))
        step.params = merged

        if not d.params:
            self._form.addRow(QLabel(self.tr("Нет параметров"), self._body))
            return

        for p in d.params:
            if p.kind == "int":
                w = QSpinBox(self._body)
                if p.min_value is not None:
                    w.setMinimum(int(p.min_value))
                if p.max_value is not None:
                    w.setMaximum(int(p.max_value))
                w.setSingleStep(int(p.step or 1))
                w.setValue(int(merged.get(p.name, p.default) or 0))
                w.valueChanged.connect(
                    lambda v, name=p.name: self._editor._on_step_param_changed(
                        self._step_id, name, int(v)
                    )
                )
            elif p.kind == "float":
                w = QDoubleSpinBox(self._body)
                if p.min_value is not None:
                    w.setMinimum(float(p.min_value))
                if p.max_value is not None:
                    w.setMaximum(float(p.max_value))
                w.setSingleStep(float(p.step or 0.1))
                w.setDecimals(3)
                w.setValue(float(merged.get(p.name, p.default) or 0.0))
                w.valueChanged.connect(
                    lambda v, name=p.name: self._editor._on_step_param_changed(
                        self._step_id, name, float(v)
                    )
                )
            elif p.kind == "bool":
                w = QCheckBox(self._body)
                w.setChecked(bool(merged.get(p.name, p.default)))
                w.toggled.connect(
                    lambda v, name=p.name: self._editor._on_step_param_changed(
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
                    lambda _, name=p.name, cb=w: self._editor._on_step_param_changed(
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
                    self._editor._on_step_param_changed(
                        self._step_id,
                        name,
                        list(selected),
                    )

                for _value, cb in checkboxes:
                    cb.toggled.connect(
                        lambda _checked, emit=_emit_multi_choice: emit()
                    )
            elif p.kind == "str":
                w = QLineEdit(self._body)
                w.setText(str(merged.get(p.name, p.default) or ""))
                w.editingFinished.connect(
                    lambda name=p.name, le=w: self._editor._on_step_param_changed(
                        self._step_id, name, le.text()
                    )
                )
            else:
                w = QLabel(self.tr("Неподдерживаемый тип параметра"), self._body)
            self._widgets[p.name] = w
            self._form.addRow(QLabel(p.label, self._body), w)

