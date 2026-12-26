"""Small linear pipeline editor for presentation-scoped full-image processing."""

from __future__ import annotations

from dataclasses import replace
import uuid

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui_common.assets import load_icon

from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
from screen_selector.cv.methods.core.param_normalization import (
    _SKIP,
    coerce_param_value,
    normalize_params_against_schema,
)
from screen_selector.cv.methods.core.presentation_policy import (
    validate_presentation_pipeline,
)
from screen_selector.cv.methods.core.registry import (
    get_method_by_step_type,
    get_pipeline_methods,
)
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    StepSpec,
)
from screen_selector.cv.pipeline.mutation_service import (
    PipelineIdentityPolicy,
    PipelineMutationExpectation,
    PipelineMutationRequest,
    PipelineMutationService,
    clone_pipeline_spec,
)


class PresentationPipelineEditor(QWidget):
    """No presets, VLM, graph, exporters or global persistence."""

    changed = Signal()

    def __init__(self, panel, parent=None) -> None:
        super().__init__(parent or panel)
        self._panel = panel
        self._spec = PipelineSpec()
        self._committed_spec = clone_pipeline_spec(self._spec)
        self._pipeline_mutation_service = PipelineMutationService()
        self._pipeline_authority_generation = 0
        self._compact = False
        self._catalog = {
            method.step_type: method
            for method in get_pipeline_methods()
            if str(getattr(method, "step_type", "") or "")
        }
        self._param_widgets: dict[str, QWidget] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        actions = QHBoxLayout()
        self.method_box = QComboBox(self)
        self.add_btn = QPushButton(self.tr("Добавить шаг"), self)
        self.remove_btn = QPushButton(self.tr("Удалить"), self)
        self.up_btn = QPushButton(self.tr("↑"), self)
        self.down_btn = QPushButton(self.tr("↓"), self)
        actions.addWidget(self.method_box, 1)
        actions.addWidget(self.add_btn)
        actions.addWidget(self.remove_btn)
        actions.addWidget(self.up_btn)
        actions.addWidget(self.down_btn)
        root.addLayout(actions)
        self.preview_button = None
        preview = getattr(panel, "preview", None)
        if preview is not None:
            preview_row = QHBoxLayout()
            preview_row.addStretch(1)
            self.preview_button = preview.create_popup_button(self)
            self.preview_button.setObjectName("cvPresentationStepPreviewButton")
            preview_row.addWidget(self.preview_button)
            root.addLayout(preview_row)
        self.steps_list = QListWidget(self)
        root.addWidget(self.steps_list)
        self.params_host = QWidget(self)
        self.params_form = QFormLayout(self.params_host)
        self.params_form.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.params_host)

        self.add_btn.clicked.connect(self._add_step)
        self.remove_btn.clicked.connect(self._remove_step)
        self.up_btn.clicked.connect(lambda: self._move_step(-1))
        self.down_btn.clicked.connect(lambda: self._move_step(1))
        self.steps_list.currentRowChanged.connect(self._render_params)
        self._refresh_catalog()
        self._reload_steps()

    def get_runtime_mode_key(self) -> str:
        return "frame"

    def configure_compact(self) -> None:
        """Apply presentation-dialog density through a public editor API."""

        from PySide6.QtCore import QSize

        self._compact = True
        self.steps_list.setMaximumHeight(96)
        self.params_form.setSpacing(2)
        for button, icon_name in (
            (self.remove_btn, "delete_entry.svg"),
            (self.up_btn, "action_up.svg"),
            (self.down_btn, "action_down.svg"),
        ):
            button.setText("")
            button.setIcon(load_icon(icon_name))
            button.setIconSize(QSize(14, 14))
            button.setFixedSize(24, 22)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        text_drafts = self._capture_text_drafts()
        self._suspend_pending_editor_signals()
        self._catalog = {
            method.step_type: method
            for method in get_pipeline_methods()
            if str(getattr(method, "step_type", "") or "")
        }
        self.add_btn.setText(self.tr("Добавить шаг"))
        if self._compact:
            labels = (
                (self.remove_btn, self.tr("Удалить шаг")),
                (self.up_btn, self.tr("Поднять шаг")),
                (self.down_btn, self.tr("Опустить шаг")),
            )
            for button, label in labels:
                button.setText("")
                button.setToolTip(label)
                button.setAccessibleName(label)
        else:
            self.remove_btn.setText(self.tr("Удалить"))
            self.up_btn.setText(self.tr("↑"))
            self.down_btn.setText(self.tr("↓"))
        self._reload_steps(param_text_drafts=text_drafts)

    @property
    def committed_spec(self) -> PipelineSpec:
        """The current scheme for read-only access on the GUI thread."""
        return self._committed_spec

    def get_spec(self) -> PipelineSpec:
        return clone_pipeline_spec(self._committed_spec)

    def set_spec(self, spec: PipelineSpec, silent: bool = False):
        """Compatibility facade for an explicit presentation import."""

        return self.import_spec(spec, silent=silent)

    def import_spec(
        self,
        spec: PipelineSpec,
        *,
        silent: bool = False,
        mutation_origin: str = "import",
        mutation_operation: str = "import_presentation_pipeline",
    ):
        candidate = clone_pipeline_spec(spec or PipelineSpec())
        policy = (
            PipelineIdentityPolicy.REPLACE
            if str(candidate.spec_id or "") != str(self._committed_spec.spec_id or "")
            else PipelineIdentityPolicy.PRESERVE
        )
        prepared = self._commit_candidate_and_reload(
            candidate,
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=policy,
            select_row=None,
        )
        if not silent and prepared.changed:
            self.changed.emit()
        return prepared

    def hydrate_spec(
        self,
        spec: PipelineSpec,
        *,
        silent: bool = True,
        mutation_origin: str = "persistence",
        mutation_operation: str = "hydrate_presentation_pipeline",
    ):
        candidate = clone_pipeline_spec(spec or PipelineSpec())
        policy = (
            PipelineIdentityPolicy.REPLACE
            if str(candidate.spec_id or "") != str(self._committed_spec.spec_id or "")
            else PipelineIdentityPolicy.PRESERVE
        )
        prepared = self._commit_candidate_and_reload(
            candidate,
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=policy,
            select_row=None,
        )
        if not silent and prepared.changed:
            self.changed.emit()
        return prepared

    def get_pipeline_authority_generation(self) -> int:
        return int(self._pipeline_authority_generation)

    def apply_spec_transition(
        self,
        spec: PipelineSpec,
        *,
        expected_spec_id: str,
        expected_revision,
        expected_semantic_digest: str,
        silent: bool = False,
        mutation_operation: str = "apply_pipeline_spec_transition",
        mutation_identity_policy: PipelineIdentityPolicy | str | None = None,
        expected_authority_generation: int | None = None,
    ):
        candidate = clone_pipeline_spec(spec or PipelineSpec())
        policy = mutation_identity_policy
        if policy is None:
            policy = (
                PipelineIdentityPolicy.REPLACE
                if str(candidate.spec_id or "")
                != str(self._committed_spec.spec_id or "")
                else PipelineIdentityPolicy.PRESERVE
            )
        prepared = self._commit_candidate_and_reload(
            candidate,
            origin="agent",
            operation=str(mutation_operation or "apply_pipeline_spec_transition"),
            identity_policy=policy,
            expectation=PipelineMutationExpectation(
                spec_id=str(expected_spec_id or ""),
                revision=(
                    expected_revision.to_dict()
                    if hasattr(expected_revision, "to_dict")
                    else dict(expected_revision or {})
                ),
                semantic_digest=str(expected_semantic_digest or ""),
                authority_generation=expected_authority_generation,
            ),
            select_row=None,
        )
        if not silent and prepared.changed:
            self.changed.emit()
        return prepared

    def _validate_candidate(self, candidate: PipelineSpec) -> None:
        descriptors = [
            self._descriptor(step.type) for step in candidate.steps if step.enabled
        ]
        if descriptors:
            decision = validate_presentation_pipeline(descriptors)
            if not decision.allowed:
                raise ValueError(f"{decision.code}: {decision.message}")

    def _commit_candidate(
        self,
        candidate: PipelineSpec,
        *,
        origin: str,
        operation: str,
        identity_policy: PipelineIdentityPolicy | str,
        expectation: PipelineMutationExpectation | None = None,
    ):
        self._validate_candidate(candidate)
        prepared = self._pipeline_mutation_service.prepare(
            self._committed_spec,
            candidate,
            request=PipelineMutationRequest(
                origin=origin,
                operation=operation,
                identity_policy=identity_policy,
                expectation=expectation,
            ),
            authority_generation=self._pipeline_authority_generation,
        )
        if not prepared.changed:
            self._spec = clone_pipeline_spec(self._committed_spec)
            return prepared
        self._committed_spec = clone_pipeline_spec(prepared.result_spec)
        self._spec = clone_pipeline_spec(prepared.result_spec)
        self._pipeline_authority_generation += 1
        return prepared

    def _commit_candidate_and_reload(
        self,
        candidate: PipelineSpec,
        *,
        origin: str,
        operation: str,
        identity_policy: PipelineIdentityPolicy | str,
        expectation: PipelineMutationExpectation | None = None,
        select_row: int | None,
    ):
        previous_committed = clone_pipeline_spec(self._committed_spec)
        previous_generation = self._pipeline_authority_generation
        try:
            prepared = self._commit_candidate(
                candidate,
                origin=origin,
                operation=operation,
                identity_policy=identity_policy,
                expectation=expectation,
            )
            self._reload_steps(select_row=select_row)
            return prepared
        except Exception:
            self._committed_spec = previous_committed
            self._spec = clone_pipeline_spec(previous_committed)
            self._pipeline_authority_generation = previous_generation
            try:
                self._reload_steps()
            except Exception:
                pass
            raise

    def _publish_working(
        self,
        operation: str,
        *,
        reload_steps: bool,
        select_row: int | None = None,
    ) -> bool:
        previous_committed = clone_pipeline_spec(self._committed_spec)
        previous_generation = self._pipeline_authority_generation
        try:
            prepared = self._commit_candidate(
                self._spec,
                origin="ui",
                operation=operation,
                identity_policy=PipelineIdentityPolicy.PRESERVE,
            )
            if reload_steps:
                self._reload_steps(select_row=select_row)
        except Exception:
            self._committed_spec = previous_committed
            self._spec = clone_pipeline_spec(previous_committed)
            self._pipeline_authority_generation = previous_generation
            try:
                self._reload_steps()
            except Exception:
                pass
            raise
        if prepared.changed:
            self.changed.emit()
        return prepared.changed

    def _descriptor(self, step_type: str):
        method = self._catalog.get(str(step_type or ""))
        return method.get_descriptor() if method is not None else None

    def _allowed_append(self, method) -> bool:
        descriptors = [
            self._descriptor(step.type) for step in self._spec.steps if step.enabled
        ]
        descriptors.append(method.get_descriptor())
        return validate_presentation_pipeline(descriptors).allowed

    def _refresh_catalog(self) -> None:
        current = str(self.method_box.currentData() or "")
        self.method_box.clear()
        for step_type, method in sorted(
            self._catalog.items(),
            key=lambda item: str(item[1].get_descriptor().display_name or item[0]),
        ):
            if not self._allowed_append(method):
                continue
            descriptor = method.get_descriptor()
            self.method_box.addItem(
                str(descriptor.display_name or descriptor.name or step_type),
                step_type,
            )
        index = self.method_box.findData(current)
        if index >= 0:
            self.method_box.setCurrentIndex(index)
        self.add_btn.setEnabled(self.method_box.count() > 0)

    def _add_step(self) -> None:
        step_type = str(self.method_box.currentData() or "")
        method = self._catalog.get(step_type)
        if method is None or not self._allowed_append(method):
            return
        params = dict(method.get_default_params(self._panel) or {})
        schema = tuple(method.get_params_schema(self._panel) or ())
        params = normalize_params_against_schema(
            schema,
            params,
            defaults=params,
            include_defaults=True,
        )
        self._spec.steps.append(
            StepSpec(id=str(uuid.uuid4()), type=step_type, params=params)
        )
        self._publish_working(
            "add_presentation_pipeline_step",
            reload_steps=True,
            select_row=len(self._spec.steps) - 1,
        )

    def _remove_step(self) -> None:
        row = self.steps_list.currentRow()
        if row < 0 or row >= len(self._spec.steps):
            return
        self._spec.steps.pop(row)
        self._publish_working(
            "remove_presentation_pipeline_step",
            reload_steps=True,
            select_row=min(row, len(self._spec.steps) - 1),
        )

    def _move_step(self, delta: int) -> None:
        row = self.steps_list.currentRow()
        target = row + int(delta)
        if row < 0 or target < 0 or target >= len(self._spec.steps):
            return
        reordered = list(self._spec.steps)
        reordered[row], reordered[target] = reordered[target], reordered[row]
        descriptors = [
            self._descriptor(step.type) for step in reordered if step.enabled
        ]
        if descriptors and not validate_presentation_pipeline(descriptors).allowed:
            return
        self._spec.steps = reordered
        self._publish_working(
            "move_presentation_pipeline_step",
            reload_steps=True,
            select_row=target,
        )

    def _reload_steps(
        self,
        select_row: int | None = None,
        *,
        param_text_drafts: dict[str, dict[str, object]] | None = None,
    ) -> None:
        current = self.steps_list.currentRow() if select_row is None else select_row
        selected_row = -1
        self.steps_list.blockSignals(True)
        try:
            self.steps_list.clear()
            for step in self._spec.steps:
                method = self._catalog.get(step.type)
                descriptor = method.get_descriptor() if method is not None else None
                self.steps_list.addItem(
                    str(getattr(descriptor, "display_name", "") or step.type)
                )
            if self._spec.steps:
                selected_row = max(0, min(current, len(self._spec.steps) - 1))
                self.steps_list.setCurrentRow(selected_row)
        finally:
            self.steps_list.blockSignals(False)
        self._render_params(
            selected_row,
            text_drafts=param_text_drafts,
        )
        self._refresh_catalog()

    def _clear_params(self) -> None:
        self._param_widgets.clear()
        while self.params_form.rowCount() > 0:
            self.params_form.removeRow(0)

    def _render_params(
        self,
        row: int,
        *,
        text_drafts: dict[str, dict[str, object]] | None = None,
    ) -> None:
        self._clear_params()
        if row < 0 or row >= len(self._spec.steps):
            self.params_form.addRow(QLabel(self.tr("Добавьте шаг обработки"), self))
            return
        step = self._spec.steps[row]
        method = self._catalog.get(step.type)
        if method is None:
            self.params_form.addRow(QLabel(self.tr("Метод недоступен"), self))
            return
        for param in tuple(method.get_params_schema(self._panel) or ()):
            widget = self._make_control(
                row, param, step.params.get(param.name, param.default)
            )
            self._param_widgets[param.name] = widget
            self.params_form.addRow(QLabel(str(param.label), self), widget)
            self._restore_text_draft(widget, (text_drafts or {}).get(param.name))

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

    def _capture_text_drafts(self) -> dict[str, dict[str, object]]:
        drafts: dict[str, dict[str, object]] = {}
        for name, widget in self._param_widgets.items():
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
        for widget in self._param_widgets.values():
            editor = self._line_editor(widget)
            if editor is not None:
                editor.blockSignals(True)
            if isinstance(widget, NumericParamControl):
                widget.primary_widget().blockSignals(True)

    @classmethod
    def _restore_text_draft(
        cls,
        widget: QWidget,
        draft: dict[str, object] | None,
    ) -> None:
        if not draft:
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

    def _make_control(self, row, param, value):
        if param.kind in {"int", "float"}:
            widget = NumericParamControl(param, value, self)
            widget.valueCommitted.connect(
                lambda _old, new, r=row, p=param: self._set_param(r, p, new)
            )
            return widget
        if param.kind == "bool":
            widget = QCheckBox(self)
            widget.setChecked(bool(value))
            widget.toggled.connect(
                lambda checked, r=row, p=param: self._set_param(r, p, checked)
            )
            return widget
        if param.kind == "choice":
            widget = QComboBox(self)
            for choice in tuple(param.choices or ()):
                widget.addItem(str(choice.label), choice.value)
            index = widget.findData(value)
            if index >= 0:
                widget.setCurrentIndex(index)
            widget.currentIndexChanged.connect(
                lambda _index, r=row, p=param, w=widget: self._set_param(
                    r, p, w.currentData()
                )
            )
            return widget
        widget = QLineEdit(str(value or ""), self)
        widget.editingFinished.connect(
            lambda r=row, p=param, w=widget: self._set_param(r, p, w.text())
        )
        return widget

    def _set_param(self, row, param, value) -> None:
        if row < 0 or row >= len(self._spec.steps):
            return
        normalized = coerce_param_value(param, value)
        if normalized is _SKIP:
            return
        params = dict(self._spec.steps[row].params or {})
        params[param.name] = normalized
        self._spec.steps[row] = replace(self._spec.steps[row], params=params)
        self._publish_working(
            "update_presentation_pipeline_params",
            reload_steps=False,
        )
