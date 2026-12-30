from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from ui_common.icons import set_icon_text

from ui_common import notifications

import logging
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...methods.core.registry import get_method_by_step_type
from ..auto_tune import auto_tune_step
from ..method_graph_ui.catalog import get_graph_node_catalog
from ..method_graph_ui.quick_add_dialog import QuickAddNodeDialog
from ..compatibility import (
    analyze_pipeline_spec,
    get_insertion_candidate_reports,
)
from ..models import (
    PipelineSpec,
    StepSpec,
    new_step,
    pipeline_spec_semantic_digest,
)
from ..mutation_service import (
    PipelineIdentityPolicy,
    PipelineMutationExpectation,
    PipelineMutationRejected,
    PipelineMutationRequest,
    PipelineMutationService,
    clone_pipeline_spec,
)
from ...panel.constants import (
    get_current_algo_mode_key,
)
from ...settings_access import cv_app_mode_for_panel
from ..persistence import (
    PIPELINE_SETTINGS_KEY,
    DraftPersistenceOutcome,
    DraftPersistenceStatus,
    PipelineArtifactHealth,
    load_pipeline_spec_with_report,
    save_pipeline_spec,
)
from ..registry import (
    get_step_definitions_from_registry,
    get_step_descriptors_from_registry,
    merge_params_with_defaults,
)
from ..vlm_autotune import (
    dry_run_pipeline_draft,
    pipeline_draft_stale_reasons,
    suggest_pipeline_draft,
)
from ..settings_access import (
    load_pipeline_settings_for_panel,
    save_pipeline_collapsed_steps_for_panel,
)
from ...auto_tune.llm_dialog import LLMProgressDialog, show_llm_error_dialog
from ...auto_tune.ui import (
    _PROMPT_MODE_OFF,
    _PROMPT_MODE_ONCE,
    _PROMPT_MODE_PINNED,
    _auto_tune_prompt_mode,
    _auto_tune_prompt_mode_summary,
    _auto_tune_prompt_preview,
    _consume_auto_tune_prompt_if_needed,
    _set_auto_tune_prompt_mode,
    _snapshot_auto_tune_prompt,
    edit_auto_tune_prompt,
    get_auto_tuner,
    open_llm_settings,
    start_auto_tune_prompt_dictation,
)
from ...widgets import CollapsibleGroup
from . import editor_auto_tune
from . import editor_presets
from . import editor_step_windows
from .descriptor_presenter import build_descriptor_tooltip
from .pipeline_draft_dialog import PipelineDraftDialog
from .step_card import StepCardWidget
from .step_previews import StepPreviewsPanel
from .steps_list import StepsListWidget

logger = logging.getLogger(__name__)


class PipelineGraphReconciliationFailed(RuntimeError):
    """The linear authority committed but its graph reconciliation failed."""


class PipelineEditor(QWidget):
    changed = Signal()

    def __init__(self, panel, parent: Optional[QWidget] = None):
        super().__init__(parent or panel)
        self._panel = panel
        self.authoring_scope = None
        self._spec = PipelineSpec()
        self._committed_spec = clone_pipeline_spec(self._spec)
        self._pipeline_mutation_service = PipelineMutationService()
        self._pipeline_authority_generation = 0
        self._pipeline_artifact_state = None
        self._pipeline_save_pending = False
        self._pipeline_save_timer = QTimer(self)
        self._pipeline_save_timer.setSingleShot(True)
        self._pipeline_save_timer.setInterval(300)
        self._pipeline_save_timer.timeout.connect(
            self._flush_pending_pipeline_save
        )
        self._last_notified_semantic_digest = pipeline_spec_semantic_digest(
            self._spec
        )
        self._selected_step_id: Optional[str] = None
        self._collapsed_steps: Dict[str, bool] = {}
        self._step_items: Dict[str, QListWidgetItem] = {}
        self._step_cards: Dict[str, StepCardWidget] = {}
        self._step_settings_windows: Dict[str, object] = {}
        self._step_compatibility: Dict[str, object] = {}
        self._show_inline_stage_previews = False

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self.pipeline_body_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.pipeline_body_splitter.setChildrenCollapsible(False)
        self.pipeline_body_splitter.setHandleWidth(6)
        root.addWidget(self.pipeline_body_splitter, 1)

        self.pipeline_steps_pane = QWidget(self.pipeline_body_splitter)
        self.pipeline_steps_pane.setMinimumWidth(220)
        left = QVBoxLayout(self.pipeline_steps_pane)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(4)
        self.pipeline_body_splitter.addWidget(self.pipeline_steps_pane)

        self.preset_box = QComboBox(self)
        self.save_preset_btn = QPushButton(self.tr("Сохранить шаблон"), self)
        set_compact_icon(
            self.save_preset_btn, self.tr("Сохранить шаблон"), glyph="save"
        )
        self.delete_preset_btn = QPushButton(self.tr("Удалить"), self)
        self.export_presets_btn = QPushButton(self.tr("Экспорт"), self)
        set_compact_icon(
            self.export_presets_btn, self.tr("Экспорт шаблонов"), glyph="export"
        )
        self.import_presets_btn = QPushButton(self.tr("Импорт"), self)
        set_compact_icon(
            self.import_presets_btn, self.tr("Импорт шаблонов"), glyph="import"
        )
        self.delete_preset_btn.setText(self.tr("Удалить шаблон"))

        self.presets_group = CollapsibleGroup(self.tr("Шаблоны схем"), parent=self)
        self.presets_group.setExpanded(False)
        presets_body = QVBoxLayout()
        presets_body.setContentsMargins(0, 0, 0, 0)
        presets_body.setSpacing(4)

        from screen_selector.cv.widgets.flow_layout import FlowLayout

        # Preserve sibling identities used by recorded UI targets while the
        # layout presents file actions together and the destructive action last.
        for control in (
            self.preset_box,
            self.save_preset_btn,
            self.delete_preset_btn,
            self.export_presets_btn,
            self.import_presets_btn,
        ):
            control.setParent(self.presets_group._content)
        presets_body.addWidget(self.preset_box)
        presets_actions = FlowLayout(spacing=4)
        presets_actions.addWidget(self.save_preset_btn)
        presets_actions.addWidget(self.import_presets_btn)
        presets_actions.addWidget(self.export_presets_btn)
        presets_actions.addWidget(self.delete_preset_btn)
        presets_body.addLayout(presets_actions)

        self.presets_group.setContentLayout(presets_body)
        left.addWidget(self.presets_group)

        apply_row = QHBoxLayout()
        apply_row.setSpacing(4)
        left.addLayout(apply_row)
        self.pipeline_save_status_label = QLabel(self)
        self.pipeline_save_status_label.setWordWrap(True)
        self.pipeline_save_status_label.setVisible(False)
        self.retry_pipeline_save_btn = QPushButton(
            self.tr("Повторить сохранение"),
            self,
        )
        self.retry_pipeline_save_btn.setVisible(False)
        self.recover_pipeline_btn = QPushButton(
            self.tr("Создать новый pipeline"),
            self,
        )
        self.recover_pipeline_btn.setVisible(False)
        apply_row.addWidget(self.pipeline_save_status_label, 1)
        apply_row.addWidget(self.retry_pipeline_save_btn)
        apply_row.addWidget(self.recover_pipeline_btn)
        apply_row.addStretch()

        btn_row = FlowLayout()
        btn_row.setSpacing(4)
        left.addLayout(btn_row)

        self.add_btn = QPushButton(self.tr("Добавить шаг"), self)
        set_compact_icon(self.add_btn, self.tr("Добавить шаг в цепочку"), glyph="add")
        self.add_btn.setObjectName("PipelineAddStepButton")
        set_compact_icon(
            self.add_btn,
            self.tr("Добавить шаг в цепочку"),
            glyph="add",
            tooltip=self.tr("Добавить следующий шаг в цепочку"),
        )
        self.up_btn = QPushButton(self.tr("↑"), self)
        self.up_btn.setToolTip(self.tr("Поднять шаг"))
        self.up_btn.setAccessibleName(self.tr("Переместить шаг вверх"))
        set_icon_text(self.up_btn, self.up_btn.text(), glyph='up')
        self.down_btn = QPushButton(self.tr("↓"), self)
        self.down_btn.setToolTip(self.tr("Опустить шаг"))
        self.down_btn.setAccessibleName(self.tr("Переместить шаг вниз"))
        set_icon_text(self.down_btn, self.down_btn.text(), glyph='down')
        self.up_btn.setMaximumWidth(36)
        self.down_btn.setMaximumWidth(36)

        btn_row.addWidget(self.add_btn)
        btn_row.addWidget(self.up_btn)
        btn_row.addWidget(self.down_btn)

        self.steps_summary_lbl = QLabel(self)
        self.steps_summary_lbl.setObjectName("PipelineStepsSummary")
        self.steps_summary_lbl.setWordWrap(True)
        btn_row.addWidget(self.steps_summary_lbl)
        self.steps_empty_lbl = QLabel(self)
        self.steps_empty_lbl.setObjectName("PipelineStepsEmptyState")
        self.steps_empty_lbl.setWordWrap(True)
        self.steps_empty_lbl.setVisible(False)
        left.addWidget(self.steps_empty_lbl)

        self.steps_list = StepsListWidget(self._on_steps_reordered, self)
        self.steps_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.steps_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.steps_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.steps_list.setDragDropOverwriteMode(False)
        self.steps_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.steps_list.setDragEnabled(True)
        self.steps_list.setAcceptDrops(True)
        self.steps_list.setDropIndicatorShown(True)
        self.steps_list.setSpacing(6)
        self.steps_list.setStyleSheet(
            """
            QListWidget {
                background: transparent;
                outline: none;
            }
            QListWidget::item:selected { background: transparent; }
            """
        )
        left.addWidget(self.steps_list, 1)

        self.pipeline_previews_pane = QWidget(self.pipeline_body_splitter)
        self.pipeline_previews_pane.setMinimumWidth(260)
        right = QVBoxLayout(self.pipeline_previews_pane)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(4)
        self.pipeline_body_splitter.addWidget(self.pipeline_previews_pane)
        self.pipeline_body_splitter.setStretchFactor(0, 1)
        self.pipeline_body_splitter.setStretchFactor(1, 2)

        self.pipeline_vlm_btn = QToolButton(self)
        self.pipeline_vlm_prompt_menu = QMenu(self.pipeline_vlm_btn)
        self.pipeline_vlm_btn.setText(self.tr("VLM-сборка"))
        self.pipeline_vlm_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.pipeline_vlm_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.pipeline_vlm_btn.setMenu(self.pipeline_vlm_prompt_menu)
        self.pipeline_vlm_btn.setFixedHeight(28)
        self.pipeline_vlm_btn.setMinimumWidth(128)
        self.pipeline_vlm_btn.setMaximumWidth(170)
        self.pipeline_vlm_btn.setToolTip(
            self.tr(
                "Собрать черновик цепочки при помощи VLM. "
                "Цепочка изменится только после подтверждения."
            )
        )
        self.step_llm_btn = QPushButton(self.tr("Настройки VLM"), self)
        set_compact_icon(self.step_llm_btn, self.tr("Настройки VLM"), glyph="settings")
        set_compact_icon(
            self.step_llm_btn,
            self.tr("Настройки VLM"),
            glyph="settings",
            tooltip=self.tr("Открыть настройки VLM/auto-tune"),
        )
        self.stage_gallery_btn = QToolButton(self)
        from ..stage_gallery_launcher import configure_stage_gallery_button

        configure_stage_gallery_button(
            self.stage_gallery_btn,
            tooltip=self.tr(
                "Открыть редактор цепочки и результаты шагов в отдельном окне"
            ),
        )
        self.stage_gallery_btn.setObjectName("CVExpandChain")
        self.show_step_results_btn = QPushButton(self.tr("Результаты"), self)
        set_compact_icon(
            self.show_step_results_btn, self.tr("Результаты шагов"), glyph="layers"
        )
        self.show_step_results_btn.setObjectName("CVShowChainResults")
        self.show_step_results_btn.clicked.connect(self._show_step_results)
        self.stage_runtime_btn = QPushButton(self.tr("Подробности запуска…"), self)
        set_compact_icon(
            self.stage_runtime_btn, self.tr("Подробности запуска…"), glyph="info"
        )
        self.stage_runtime_btn.setObjectName("CVChainRuntimeDetails")
        self.stage_runtime_btn.clicked.connect(self._open_stage_runtime)
        actions_row = FlowLayout()
        actions_row.setSpacing(4)
        actions_row.addWidget(self.pipeline_vlm_btn)
        actions_row.addWidget(self.step_llm_btn)
        actions_row.addWidget(self.stage_gallery_btn)
        actions_row.addWidget(self.show_step_results_btn)
        actions_row.addWidget(self.stage_runtime_btn)
        right.addLayout(actions_row)

        self.step_previews = StepPreviewsPanel(self)
        self.step_previews.stage_selected.connect(self._select_step_id)
        right.addWidget(self.step_previews, 1)

        self.add_btn.clicked.connect(self._on_add_step_clicked)
        self.up_btn.clicked.connect(self._on_move_step_up)
        self.down_btn.clicked.connect(self._on_move_step_down)
        self.steps_list.currentItemChanged.connect(self._on_current_item_changed)
        self.steps_list.customContextMenuRequested.connect(self._on_steps_context_menu)
        self.preset_box.currentIndexChanged.connect(self._on_preset_changed)
        self.save_preset_btn.clicked.connect(self._on_save_preset_clicked)
        self.delete_preset_btn.clicked.connect(self._on_delete_preset_clicked)
        self.export_presets_btn.clicked.connect(self._on_export_presets_clicked)
        self.import_presets_btn.clicked.connect(self._on_import_presets_clicked)
        self.pipeline_vlm_btn.clicked.connect(
            lambda _checked=False: self._on_pipeline_vlm_button_clicked()
        )
        self.step_llm_btn.clicked.connect(self._on_step_llm_settings_clicked)
        self.stage_gallery_btn.clicked.connect(self._expand_workflow)
        self.retry_pipeline_save_btn.clicked.connect(
            self._retry_pipeline_save
        )
        self.recover_pipeline_btn.clicked.connect(
            self._recover_quarantined_pipeline_with_empty_draft
        )
        self.changed.connect(self._on_changed)

        self._delete_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.steps_list)
        self._delete_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._delete_shortcut.activated.connect(self._on_remove_step_clicked)

        try:
            self._panel.result_ready.connect(self._on_panel_result_ready)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to connect panel.result_ready", exc_info=exc)

        self._load_initial()
        self._refresh_pipeline_vlm_prompt_controls()
        self._update_presets_group_title()

    def feedback_authoring_metadata(self, kind, identifier, direction, port_key, source):
        from screen_selector.cv.context_feedback.snapshot import authoring_metadata

        return authoring_metadata(self._committed_spec, kind, identifier, direction, port_key, source)

    @property
    def committed_spec(self) -> PipelineSpec:
        """The scheme itself, for reading only: a copy of ten steps takes a third of a second."""
        return self._committed_spec

    def get_spec(self) -> PipelineSpec:
        return clone_pipeline_spec(self._committed_spec)

    def set_spec(self, spec: PipelineSpec, silent: bool = False):
        """Compatibility facade; new callers should choose an explicit API."""

        return self.import_spec(spec, silent=silent)

    def import_spec(
        self,
        spec: PipelineSpec,
        *,
        silent: bool = False,
        mutation_origin: str = "import",
        mutation_operation: str = "import_pipeline_spec",
    ):
        """Import a pipeline through the shared mutation authority."""

        self._close_all_step_settings_windows()
        incoming = clone_pipeline_spec(spec or PipelineSpec())
        identity_policy = (
            PipelineIdentityPolicy.REPLACE
            if str(incoming.spec_id or "")
            != str(self._committed_spec.spec_id or "")
            else PipelineIdentityPolicy.PRESERVE
        )
        prepared = self._prepare_pipeline_commit_and_reload(
            incoming,
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=identity_policy,
            select_first=True,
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
        mutation_operation: str = "hydrate_pipeline_spec",
    ):
        """Hydrate an exact authored pipeline snapshot."""

        self._close_all_step_settings_windows()
        incoming = clone_pipeline_spec(spec or PipelineSpec())
        policy = (
            PipelineIdentityPolicy.REPLACE
            if str(incoming.spec_id or "")
            != str(self._committed_spec.spec_id or "")
            else PipelineIdentityPolicy.PRESERVE
        )
        prepared = self._prepare_pipeline_commit_and_reload(
            incoming,
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=policy,
            select_first=True,
        )
        if not silent and prepared.changed:
            self.changed.emit()
        return prepared

    def get_pipeline_authority_generation(self) -> int:
        return int(self._pipeline_authority_generation)

    def restore_authoring_snapshot(self, spec: PipelineSpec) -> None:
        """Rebind an exact saved editor snapshot at a temporary-scope boundary.

        This is resource restoration, not a new author edit: its spec revision
        stays intact, while authority generation invalidates old dialogs/jobs.
        """
        scope = self.authoring_scope
        if scope is None or not scope.active or not scope.binding:
            raise RuntimeError("Exact draft restoration requires a binding authoring scope.")
        snapshot = clone_pipeline_spec(spec)
        previous = (clone_pipeline_spec(self._committed_spec), clone_pipeline_spec(self._spec),
                    self._pipeline_authority_generation, self._last_notified_semantic_digest)
        self._close_all_step_settings_windows()
        try:
            self._committed_spec = clone_pipeline_spec(snapshot)
            self._spec = clone_pipeline_spec(snapshot)
            self._pipeline_authority_generation += 1
            self._last_notified_semantic_digest = pipeline_spec_semantic_digest(snapshot)
            self._reload_list(select_first=True)
        except Exception:
            (self._committed_spec, self._spec, self._pipeline_authority_generation,
             self._last_notified_semantic_digest) = previous
            self._reload_list(select_first=False)
            raise

    def apply_spec_transition(
        self,
        spec: PipelineSpec,
        *,
        expected_spec_id: str,
        expected_revision,
        expected_semantic_digest: str,
        silent: bool = False,
        mutation_origin: str = "agent",
        mutation_operation: str = "apply_pipeline_spec_transition",
        mutation_identity_policy: PipelineIdentityPolicy | str | None = None,
        expected_authority_generation: int | None = None,
    ):
        if self._pipeline_artifact_is_quarantined():
            raise RuntimeError(
                "Pipeline artifact is quarantined; explicit recovery is required."
            )
        incoming = clone_pipeline_spec(spec or PipelineSpec())
        policy = mutation_identity_policy
        if policy is None:
            policy = (
                PipelineIdentityPolicy.REPLACE
                if str(incoming.spec_id or "")
                != str(self._committed_spec.spec_id or "")
                else PipelineIdentityPolicy.PRESERVE
            )
        expectation = PipelineMutationExpectation(
            spec_id=str(expected_spec_id or ""),
            revision=(
                expected_revision.to_dict()
                if hasattr(expected_revision, "to_dict")
                else dict(expected_revision or {})
            ),
            semantic_digest=str(expected_semantic_digest or ""),
            authority_generation=expected_authority_generation,
        )
        prepared = self._prepare_pipeline_commit_and_reload(
            incoming,
            origin=str(mutation_origin or "agent"),
            operation=str(
                mutation_operation or "apply_pipeline_spec_transition"
            ),
            identity_policy=policy,
            expectation=expectation,
            select_first=True,
        )
        if not silent and prepared.changed:
            self.changed.emit()
        return prepared

    def _prepare_pipeline_commit(
        self,
        candidate: PipelineSpec,
        *,
        origin: str,
        operation: str,
        identity_policy: PipelineIdentityPolicy | str,
        expectation: PipelineMutationExpectation | None = None,
    ):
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
        self._last_notified_semantic_digest = pipeline_spec_semantic_digest(
            self._committed_spec
        )
        self.step_previews.mark_stale()
        return prepared

    def _prepare_pipeline_commit_and_reload(
        self,
        candidate: PipelineSpec,
        *,
        origin: str,
        operation: str,
        identity_policy: PipelineIdentityPolicy | str,
        expectation: PipelineMutationExpectation | None = None,
        select_first: bool,
    ):
        previous_committed = clone_pipeline_spec(self._committed_spec)
        previous_working = clone_pipeline_spec(self._spec)
        previous_generation = self._pipeline_authority_generation
        previous_digest = self._last_notified_semantic_digest
        try:
            prepared = self._prepare_pipeline_commit(
                candidate,
                origin=origin,
                operation=operation,
                identity_policy=identity_policy,
                expectation=expectation,
            )
            self._reload_list(select_first=select_first)
            return prepared
        except Exception:
            self._committed_spec = previous_committed
            self._spec = previous_working
            self._pipeline_authority_generation = previous_generation
            self._last_notified_semantic_digest = previous_digest
            try:
                self._reload_list(select_first=False)
            except Exception:
                logger.exception(
                    "PipelineEditor: failed to restore UI after rejected "
                    "authority replacement"
                )
            raise

    def get_quarantined_pipeline_artifact(self):
        state = self._pipeline_artifact_state
        if (
            state is None
            or state.artifact_health
            is not PipelineArtifactHealth.QUARANTINED
        ):
            return None
        from copy import deepcopy

        return deepcopy(state.raw_artifact)

    def is_pipeline_artifact_quarantined(self) -> bool:
        return self._pipeline_artifact_is_quarantined()

    def recover_quarantined_pipeline(self, spec: PipelineSpec) -> None:
        """Explicitly replace a quarantined durable artifact."""

        self._pipeline_artifact_state = None
        self.import_spec(
            spec or PipelineSpec(),
            silent=True,
            mutation_origin="recovery",
            mutation_operation="recover_quarantined_pipeline",
        )
        self._persist_pipeline_spec()

    def _recover_quarantined_pipeline_with_empty_draft(self) -> None:
        if not self._pipeline_artifact_is_quarantined():
            return
        answer = QMessageBox.question(
            self,
            self.tr("Заменить повреждённый pipeline"),
            self.tr(
                "Сохранённый pipeline несовместим с текущей версией. "
                "Заменить его новой пустой схемой?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        cv_mode = cv_app_mode_for_panel(
            self._panel,
            context="PipelineEditorRecovery",
        )
        if cv_mode is None:
            raise RuntimeError(
                "CV app mode is unavailable for pipeline recovery."
            )
        spec = PipelineSpec(cv_mode=cv_mode)
        self.recover_quarantined_pipeline(spec)

    def _pipeline_artifact_is_quarantined(self) -> bool:
        return (
            self._pipeline_artifact_state is not None
            and self._pipeline_artifact_state.artifact_health
            is PipelineArtifactHealth.QUARANTINED
        )

    def _persist_pipeline_spec(self) -> DraftPersistenceOutcome:
        self._pipeline_save_timer.stop()
        self._pipeline_save_pending = False
        if self.authoring_scope is not None and self.authoring_scope.active:
            self.authoring_scope.authored()
            return DraftPersistenceOutcome(status=DraftPersistenceStatus.SAVED)
        if self._pipeline_artifact_is_quarantined():
            logger.warning(
                "PipelineEditor: blocked save over quarantined artifact"
            )
            outcome = DraftPersistenceOutcome(
                status=DraftPersistenceStatus.BLOCKED,
                failed_keys=(PIPELINE_SETTINGS_KEY,),
            )
        else:
            outcome = save_pipeline_spec(
                self._panel,
                self._committed_spec,
            )
        self._publish_pipeline_persistence_outcome(outcome)
        return outcome

    def _schedule_pipeline_save(self) -> None:
        if self.authoring_scope is not None and self.authoring_scope.active:
            self.authoring_scope.authored()
            return
        if self._pipeline_artifact_is_quarantined():
            self._persist_pipeline_spec()
            return
        self._pipeline_save_pending = True
        self._pipeline_save_timer.start()

    def _flush_pending_pipeline_save(self) -> DraftPersistenceOutcome:
        return self._persist_pipeline_spec()

    def _retry_pipeline_save(self) -> None:
        self._persist_pipeline_spec()

    def _publish_pipeline_persistence_outcome(
        self,
        outcome: DraftPersistenceOutcome,
    ) -> None:
        if outcome.status is DraftPersistenceStatus.SAVED:
            self.pipeline_save_status_label.setVisible(False)
            self.retry_pipeline_save_btn.setVisible(False)
            self.recover_pipeline_btn.setVisible(False)
            return
        if outcome.status is DraftPersistenceStatus.BLOCKED:
            text = self.tr(
                "Сохранённый pipeline draft повреждён или несовместим, "
                "сохранён без изменений и изолирован; требуется явное "
                "восстановление."
            )
        else:
            text = self.tr(
                "Pipeline draft не сохранён. Изменения остаются в текущей "
                "сессии."
            )
        self.pipeline_save_status_label.setText(text)
        self.pipeline_save_status_label.setVisible(True)
        self.retry_pipeline_save_btn.setVisible(outcome.retryable)
        self.recover_pipeline_btn.setVisible(
            outcome.status is DraftPersistenceStatus.BLOCKED
        )

    def closeEvent(self, event) -> None:
        if self._pipeline_save_pending:
            self._flush_pending_pipeline_save()
        super().closeEvent(event)

    def _load_initial(self) -> None:
        self._load_pipeline_settings()
        state = load_pipeline_spec_with_report(self._panel)
        self._pipeline_artifact_state = state
        if state.spec is None:
            if state.quarantined:
                self._publish_pipeline_persistence_outcome(
                    DraftPersistenceOutcome(
                        status=DraftPersistenceStatus.BLOCKED,
                        failed_keys=(PIPELINE_SETTINGS_KEY,),
                    )
                )
            spec = PipelineSpec(
                cv_mode=cv_app_mode_for_panel(
                    self._panel,
                    context="PipelineEditor",
                )
            )
            self.import_spec(
                spec,
                silent=True,
                mutation_origin="initialization",
                mutation_operation="initialize_pipeline",
            )
            return
        spec = state.spec
        self.hydrate_spec(
            spec,
            silent=True,
            mutation_origin="persistence",
            mutation_operation="load_pipeline_artifact",
        )
        editor_presets.reload_presets(self)
        self._update_presets_group_title()

    def _load_pipeline_settings(self) -> None:
        settings = load_pipeline_settings_for_panel(self._panel)
        self._collapsed_steps = dict(settings.collapsed_steps)

    def _save_collapsed_steps(self) -> None:
        save_pipeline_collapsed_steps_for_panel(self._panel, self._collapsed_steps)

    def _reload_presets(self) -> None:
        editor_presets.reload_presets(self)
        self._update_presets_group_title()

    def _get_selected_preset_data(self) -> Optional[Dict[str, Any]]:
        return editor_presets.get_selected_preset_data(self)

    def _apply_preset_data(self, data: Dict[str, Any], silent: bool = False) -> None:
        editor_presets.apply_preset_data(self, data, silent=silent)
        self._update_presets_group_title()

    def _update_presets_group_title(self) -> None:
        current_title = ""
        try:
            current_title = str(self.preset_box.currentText() or "").strip()
        except Exception as exc:
            logger.debug("PipelineEditor: failed to read current preset title", exc_info=exc)
            current_title = ""
        if current_title.startswith("★ "):
            current_title = current_title[2:].strip()
        if not current_title:
            current_title = self.tr("Текущий")
        self.presets_group.setTitle(
            self.tr("Шаблоны схем: {name}").format(name=current_title)
        )

    def _reload_list(self, select_first: bool = False) -> None:
        steps = list(self._spec.steps or [])
        step_ids = {str(s.id) for s in steps if getattr(s, "id", None)}
        self._close_missing_step_settings_windows(step_ids)
        self.steps_list.blockSignals(True)
        try:
            self.steps_list.clear()
            self._step_items = {}
            self._step_cards = {}
            last_id = str(steps[-1].id) if steps else ""
            for step in steps:
                item = QListWidgetItem("")
                item.setData(Qt.ItemDataRole.UserRole, step.id)
                item.setFlags(
                    item.flags()
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsDragEnabled
                )
                self.steps_list.addItem(item)
                step_id = str(step.id)
                collapsed = self._collapsed_steps.get(step_id, True)
                card = StepCardWidget(
                    self,
                    step,
                    collapsed,
                    stage_number=len(self._step_cards) + 1,
                    parent=self.steps_list,
                )
                try:
                    card.set_is_last(step_id == last_id)
                except Exception:
                    pass
                self.steps_list.setItemWidget(item, card)
                item.setSizeHint(card.sizeHint())
                self._step_items[step_id] = item
                self._step_cards[step_id] = card
        finally:
            self.steps_list.blockSignals(False)

        if select_first and self.steps_list.count() > 0:
            self.steps_list.setCurrentRow(0)
        self._update_steps_summary()
        self._refresh_step_compatibility()
        self._refresh_inline_stage_previews()

    def _refresh_step_compatibility(self) -> None:
        """Update diagnostics without rebuilding cards or stealing input focus."""
        self._step_compatibility = analyze_pipeline_spec(self._spec)
        descriptors = get_step_descriptors_from_registry(cv_mode=self._spec.cv_mode)
        for step in self._spec.steps:
            step_id = str(step.id)
            card = self._step_cards.get(step_id)
            if card is None:
                continue
            report = self._step_compatibility.get(step_id)
            card.set_issue_text("; ".join(getattr(report, "issues", ()) or ()))
            warnings = list(getattr(report, "warnings", ()) or ())
            warnings.extend(getattr(report, "adapters", ()) or ())
            card.set_warning_text("; ".join(warnings))
            descriptor = descriptors.get(step.type)
            if descriptor is not None:
                card.setToolTip(build_descriptor_tooltip(descriptor, compatibility=report))
        self.steps_list.sync_card_sizes()

    def _update_steps_summary(self) -> None:
        steps = list(self._spec.steps or [])
        enabled = sum(1 for step in steps if bool(getattr(step, "enabled", True)))
        total = len(steps)
        self.steps_summary_lbl.setText(
            self.tr("Шаги: {enabled} включено из {total}").format(
                enabled=enabled,
                total=total,
            )
        )
        empty = total == 0
        self.steps_empty_lbl.setVisible(empty)
        if empty:
            self.steps_empty_lbl.setText(
                self.tr("Цепочка пуста. Нажмите «Добавить шаг», чтобы начать.")
            )

    def retranslate_ui(self) -> None:
        """Refresh the small list controls when the host language changes."""
        blocked = self.preset_box.blockSignals(True)
        try:
            if self.preset_box.count() and self.preset_box.itemData(0) is None:
                self.preset_box.setItemText(
                    0, QCoreApplication.translate("PipelineEditorPresets", "Текущий")
                )
        finally:
            self.preset_box.blockSignals(blocked)
        self._update_presets_group_title()
        self._refresh_pipeline_vlm_prompt_controls()
        set_compact_icon(
            self.save_preset_btn, self.tr("Сохранить шаблон"), glyph="save"
        )
        set_compact_icon(
            self.export_presets_btn, self.tr("Экспорт шаблонов"), glyph="export"
        )
        set_compact_icon(
            self.import_presets_btn, self.tr("Импорт шаблонов"), glyph="import"
        )
        set_compact_icon(
            self.step_llm_btn,
            self.tr("Настройки VLM"),
            glyph="settings",
            tooltip=self.tr("Открыть настройки VLM/auto-tune"),
        )
        set_compact_icon(
            self.add_btn,
            self.tr("Добавить шаг в цепочку"),
            glyph="add",
            tooltip=self.tr("Добавить следующий шаг в цепочку"),
        )
        self.up_btn.setAccessibleName(self.tr("Переместить шаг вверх"))
        self.up_btn.setToolTip(self.tr("Поднять шаг"))
        self.down_btn.setAccessibleName(self.tr("Переместить шаг вниз"))
        self.down_btn.setToolTip(self.tr("Опустить шаг"))
        self.stage_gallery_btn.setToolTip(self.tr("Открыть редактор цепочки и результаты шагов в отдельном окне"))
        self.stage_gallery_btn.setAccessibleName(self.stage_gallery_btn.toolTip())
        set_compact_icon(
            self.show_step_results_btn,
            self.tr("Результаты шагов"),
            glyph="layers",
            tooltip=self.tr("Показать результат выбранного шага рядом с цепочкой"),
        )
        set_compact_icon(
            self.stage_runtime_btn, self.tr("Подробности запуска…"), glyph="info"
        )
        self._update_steps_summary()
        for card in tuple(self._step_cards.values()):
            card.retranslate_ui()
        self.steps_list.sync_card_sizes()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "steps_summary_lbl"):
            self.retranslate_ui()

    def step_presentation_widget(self, step_id: str) -> QWidget | None:
        """Resolve the current card after an owner-driven editor rebuild."""
        return self._step_cards.get(str(step_id))

    def reveal_step(self, step_id: str) -> None:
        item = self._step_items.get(str(step_id))
        if item is not None:
            self.steps_list.scrollToItem(item)

    def _get_step_by_id(self, step_id: str) -> Optional[StepSpec]:
        sid = str(step_id or "").strip()
        if not sid:
            return None
        for s in (self._spec.steps or []):
            if str(getattr(s, "id", "") or "") == sid:
                return s
        return None

    def _close_missing_step_settings_windows(self, keep_ids: set[str]) -> None:
        editor_step_windows.close_missing_step_settings_windows(self, keep_ids)

    def _close_all_step_settings_windows(self) -> None:
        editor_step_windows.close_all_step_settings_windows(self)

    def _close_step_settings_window(self, step_id: str) -> None:
        editor_step_windows.close_step_settings_window(self, step_id)

    def toggle_step_settings_window(self, step_id: str) -> None:
        editor_step_windows.toggle_step_settings_window(self, step_id)

    def _find_step_index_by_id(self, step_id: str) -> int:
        for i, s in enumerate(self._spec.steps):
            if s.id == step_id:
                return i
        return -1

    def _step_is_enabled_terminal(self, step: StepSpec | None) -> bool:
        if step is None or not bool(getattr(step, "enabled", True)):
            return False
        descriptor = get_step_descriptors_from_registry(
            cv_mode=self._spec.cv_mode
        ).get(str(getattr(step, "type", "") or ""))
        return bool(
            descriptor is not None
            and getattr(descriptor, "terminal_in_pipeline", False)
        )

    def _get_insert_index_for_new_step(self) -> int:
        step = self._get_selected_step()
        if step is not None:
            idx = self._find_step_index_by_id(step.id)
            if idx >= 0:
                return idx + 1
        insert_at = len(self._spec.steps or [])
        try:
            steps = list(self._spec.steps or [])
            if steps and self._step_is_enabled_terminal(steps[-1]):
                insert_at = max(0, len(steps) - 1)
        except Exception as exc:
            logger.debug(
                "PipelineEditor: failed to compute insert index around terminal tail",
                exc_info=exc,
            )
            insert_at = len(self._spec.steps or [])
        return insert_at

    def _on_steps_reordered(self, before: List[str], after: List[str]) -> None:
        by_id: Dict[str, StepSpec] = {s.id: s for s in (self._spec.steps or [])}
        new_steps: List[StepSpec] = []
        for step_id in after:
            s = by_id.get(step_id)
            if s is not None:
                new_steps.append(s)
        if len(new_steps) != len(self._spec.steps or []):
            for s in (self._spec.steps or []):
                if s.id not in after:
                    new_steps.append(s)
        self._spec.steps = new_steps
        self._notify_changed()

    def _get_selected_step(self) -> Optional[StepSpec]:
        item = self.steps_list.currentItem()
        step_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not step_id:
            step_id = self._selected_step_id
        if not step_id:
            return None
        idx = self._find_step_index_by_id(str(step_id))
        if idx < 0:
            return None
        return self._spec.steps[idx]

    def _update_step_selection_styles(self) -> None:
        selected_id = None
        try:
            item = self.steps_list.currentItem()
            selected_id = str(item.data(Qt.ItemDataRole.UserRole) or "") if item else ""
        except Exception:
            selected_id = ""
        for step_id, card in dict(self._step_cards).items():
            try:
                card.set_selected(step_id == selected_id)
            except Exception as exc:
                logger.debug("PipelineEditor: failed to update selection style step_id=%s", step_id, exc_info=exc)

    def _on_current_item_changed(self, current: QListWidgetItem, previous: QListWidgetItem) -> None:
        step = self._get_selected_step()
        self._selected_step_id = step.id if step else None
        self._update_step_selection_styles()
        self.step_previews.select_stage(self._selected_step_id or "")

    def _on_step_param_changed(self, step_id: str, name: str, value: Any) -> None:
        idx = self._find_step_index_by_id(str(step_id))
        if idx < 0:
            return
        step = self._spec.steps[idx]
        merged = merge_params_with_defaults(
            step.type,
            dict(step.params or {}),
            cv_mode=self._spec.cv_mode,
        )
        previous = merged.get(name)
        merged[name] = value
        step.params = merged
        self._notify_changed()
        if previous != value and not getattr(self._panel, "_restoring_ui_state", False):
            method = get_method_by_step_type(step.type, cv_mode=self._spec.cv_mode)
            if method is not None:
                method.remember_authoring_params(self._panel, {name: value}, cv_mode=self._spec.cv_mode)

    def edit_step_param(self, step_id: str, name: str, value: Any) -> None:
        """Edit one parameter from another view of this chain (its card on Canvas)."""
        self._on_step_param_changed(step_id, name, value)
        self.refresh_selected_step_params()

    def _on_step_enabled_changed(self, step_id: str, enabled: bool) -> None:
        idx = self._find_step_index_by_id(str(step_id))
        if idx < 0:
            return
        self._spec.steps[idx].enabled = bool(enabled)
        self._update_steps_summary()
        self._notify_changed()

    def _on_step_collapsed_changed(self, step_id: str, collapsed: bool) -> None:
        self._collapsed_steps[str(step_id)] = bool(collapsed)
        self._save_collapsed_steps()

    def _on_preset_changed(self, index: int) -> None:
        self._update_presets_group_title()
        data = self.preset_box.itemData(index)
        if data is None:
            editor_presets.set_preset_current(self)
            self._update_presets_group_title()
            return
        if isinstance(data, dict):
            self._apply_preset_data(data, silent=False)

    def _on_save_preset_clicked(self) -> None:
        editor_presets.save_current_preset(self)

    def _on_delete_preset_clicked(self) -> None:
        editor_presets.delete_selected_preset(self)
        self._update_presets_group_title()

    def _set_preset_current(self) -> None:
        editor_presets.set_preset_current(self)
        self._update_presets_group_title()

    def _set_pipeline_vlm_prompt_mode(self, mode: str) -> None:
        _set_auto_tune_prompt_mode(self._panel, mode, refresh=False)
        self._refresh_pipeline_vlm_prompt_controls()

    def _pipeline_vlm_prompt_mode_tooltip(self) -> str:
        current_prompt = _auto_tune_prompt_preview(self._panel)
        prompt_line = (
            self.tr("Текущий prompt: {prompt}").format(prompt=current_prompt)
            if current_prompt
            else self.tr("Текущий prompt не задан.")
        )
        return "\n".join(
            [
                self.tr("Режим prompt: {mode}.").format(
                    mode=_auto_tune_prompt_mode_summary(self._panel)
                ),
                prompt_line,
            ]
        )

    def _rebuild_pipeline_vlm_prompt_menu(self) -> None:
        menu = self.pipeline_vlm_prompt_menu
        menu.clear()
        current_mode = _auto_tune_prompt_mode(self._panel)
        mode_items = [
            (
                _PROMPT_MODE_OFF,
                self.tr("Без prompt"),
                self.tr("Запускать VLM-сборку без пользовательского prompt."),
            ),
            (
                _PROMPT_MODE_ONCE,
                self.tr("Prompt 1 раз"),
                self.tr(
                    "Основная кнопка сначала откроет диктовку, затем сразу запустит VLM-сборку. "
                    "Prompt очистится после успешного применения."
                ),
            ),
            (
                _PROMPT_MODE_PINNED,
                self.tr("Закрепить prompt"),
                self.tr(
                    "Основная кнопка сначала откроет диктовку, затем сразу запустит VLM-сборку. "
                    "Prompt останется для следующих запусков."
                ),
            ),
        ]
        for mode, title, tooltip in mode_items:
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(current_mode == mode)
            action.setToolTip(tooltip)
            action.triggered.connect(
                lambda _checked=False, prompt_mode=mode: self._set_pipeline_vlm_prompt_mode(prompt_mode)
            )

        menu.addSeparator()
        edit_action = menu.addAction(
            QCoreApplication.translate("AutoTuneUI", "Ввести или изменить текст задачи для VLM"))
        edit_action.triggered.connect(lambda _checked=False: self._edit_pipeline_vlm_prompt())
        if current_mode != _PROMPT_MODE_OFF:
            build_action = menu.addAction(self.tr("Собрать без новой диктовки"))
            build_action.setToolTip(
                self.tr("Запустить VLM-сборку с текущим prompt, не открывая микрофон.")
            )
            build_action.triggered.connect(
                lambda _checked=False: self._on_pipeline_vlm_build_clicked()
            )

    def _edit_pipeline_vlm_prompt(self) -> None:
        dialog = edit_auto_tune_prompt(self._panel)
        # QInputDialog emits this after finished(), when the request is already stored.
        dialog.textValueSelected.connect(lambda _text: self._refresh_pipeline_vlm_prompt_controls())

    def _refresh_pipeline_vlm_prompt_controls(self) -> None:
        try:
            self._rebuild_pipeline_vlm_prompt_menu()
            mode = _auto_tune_prompt_mode(self._panel)
            base_tooltip = self.tr(
                "Собрать черновик цепочки при помощи VLM. "
                "Цепочка изменится только после подтверждения."
            )
            if mode == _PROMPT_MODE_OFF:
                self.pipeline_vlm_btn.setText(self.tr("VLM-сборка"))
                self.pipeline_vlm_btn.setToolTip(
                    "\n\n".join(
                        [
                            base_tooltip,
                            self.tr(
                                "Пользовательский prompt выключен: основная кнопка запускает VLM без диктовки."
                            ),
                            self._pipeline_vlm_prompt_mode_tooltip(),
                        ]
                    )
                )
                self.pipeline_vlm_btn.setStyleSheet(
                    "QToolButton { padding: 0 8px; }"
                )
                return

            self.pipeline_vlm_btn.setText(self.tr("VLM + голос"))
            self.pipeline_vlm_btn.setToolTip(
                "\n\n".join(
                    [
                        base_tooltip,
                        self.tr(
                            "Основная кнопка откроет диктовку prompt и после распознавания сразу запустит VLM-сборку."
                        ),
                        self._pipeline_vlm_prompt_mode_tooltip(),
                    ]
                )
            )
            self.pipeline_vlm_btn.setStyleSheet(
                "QToolButton { padding: 0 8px; border: 1px solid palette(highlight); color: palette(button-text); }"
            )
        except Exception as exc:
            logger.debug("PipelineEditor: failed to refresh VLM prompt controls", exc_info=exc)

    def _on_pipeline_vlm_button_clicked(self) -> None:
        if _auto_tune_prompt_mode(self._panel) == _PROMPT_MODE_OFF:
            self._on_pipeline_vlm_build_clicked()
            return
        self._on_pipeline_vlm_dictate_and_build_clicked()

    def _on_pipeline_vlm_dictate_and_build_clicked(self) -> None:
        start_auto_tune_prompt_dictation(
            self._panel,
            allow_without_auto_tune_controls=True,
            on_prompt_changed=lambda _text: self._on_pipeline_vlm_dictated_prompt_ready(),
        )
        self._refresh_pipeline_vlm_prompt_controls()

    def _on_pipeline_vlm_dictated_prompt_ready(self) -> None:
        self._refresh_pipeline_vlm_prompt_controls()
        self._on_pipeline_vlm_build_clicked()

    def _apply_vlm_pipeline_draft(
        self,
        draft_spec: PipelineSpec,
        *,
        base_spec: PipelineSpec,
        base_generation: int,
    ):
        """Publish a reviewed VLM draft only against its captured authority."""

        workspace = getattr(self._panel, "pipeline_editor", None)
        transition_owner = (
            workspace
            if workspace is not self
            and getattr(workspace, "linear_editor", None) is self
            and callable(getattr(workspace, "apply_spec_transition", None))
            else self
        )
        transition_kwargs = {
            "expected_spec_id": base_spec.spec_id,
            "expected_revision": base_spec.revision,
            "expected_semantic_digest": pipeline_spec_semantic_digest(base_spec),
            "expected_authority_generation": base_generation,
            "silent": True,
            "mutation_origin": "vlm",
            "mutation_operation": "apply_vlm_pipeline_draft",
            "mutation_identity_policy": PipelineIdentityPolicy.REPLACE,
        }
        if transition_owner is workspace:
            transition_kwargs["require_graph_reconciliation_success"] = True
        return transition_owner.apply_spec_transition(
            draft_spec,
            **transition_kwargs,
        )

    def _on_pipeline_vlm_build_clicked(self) -> None:
        request_prompt, request_mode, request_revision = _snapshot_auto_tune_prompt(self._panel)
        base_spec = self.get_spec()
        base_generation = self.get_pipeline_authority_generation()

        def _task(progress=None, cancel_requested=None):
            draft = suggest_pipeline_draft(
                self._panel,
                user_goal=request_prompt,
                progress_callback=progress,
                cancel_requested=cancel_requested,
            )
            if progress is not None:
                progress(QCoreApplication.translate(
                    "CVMessages",
                    "Запускаем проверочный запуск черновика цепочки.",
                ))
            if cancel_requested is not None and cancel_requested():
                from llm.core.errors import LLMCancelledError

                raise LLMCancelledError("VLM pipeline dry-run cancelled")
            dry_run = dry_run_pipeline_draft(self._panel, draft)
            return draft, dry_run

        progress = LLMProgressDialog(
            self,
            title=self.tr("VLM-построение цепочки"),
            message=self.tr("Модель анализирует изображение и собирает цепочку шагов..."),
        )
        try:
            tuner = get_auto_tuner(self._panel)
            progress.set_timeout_seconds(
                float(
                    getattr(
                        getattr(getattr(tuner, "config", None), "llm", None),
                        "timeout",
                        0.0,
                    )
                    or 0.0
                )
                * 60.0
            )
        except Exception:
            logger.debug("PipelineEditor: failed to resolve VLM timeout", exc_info=True)
        ok, payload = progress.run_task(_task)
        if not ok:
            if progress.was_cancelled:
                return
            show_llm_error_dialog(
                self,
                str(payload),
                self.tr("Ошибка VLM-построения цепочки"),
            )
            return

        draft, dry_run = payload
        review = PipelineDraftDialog(draft, dry_run, self)
        if review.exec() != QDialog.DialogCode.Accepted:
            return

        stale_reasons = pipeline_draft_stale_reasons(self._panel, draft)
        if stale_reasons:
            notifications.warning(
                self,
                self.tr("Черновик устарел"),
                self.tr("Запустите VLM-сборку ещё раз.") + "\n\n"
                + "\n".join(f"- {reason}" for reason in stale_reasons),
            )
            return

        try:
            self._apply_vlm_pipeline_draft(
                draft.spec,
                base_spec=base_spec,
                base_generation=base_generation,
            )
        except PipelineMutationRejected:
            notifications.warning(
                self,
                self.tr("Черновик устарел"),
                self.tr(
                    "Pipeline изменился, пока VLM-черновик готовился или "
                    "проверялся. Запустите VLM-сборку ещё раз."
                ),
            )
            return
        except PipelineGraphReconciliationFailed as exc:
            logger.error(
                "PipelineEditor: VLM linear draft committed but graph "
                "reconciliation failed; persistence and execution are blocked",
                exc_info=exc,
            )
            notifications.warning(
                self,
                self.tr("Graph synchronization failed"),
                self.tr(
                    "The reviewed linear draft was applied, but graph "
                    "synchronization did not complete. Execution was not "
                    "started. Review the graph state and explicitly resync it."
                ),
            )
            return
        self._set_preset_current()
        try:
            self._persist_pipeline_spec()
        except Exception as exc:
            logger.debug("PipelineEditor: failed to save VLM pipeline draft", exc_info=exc)
        self._mark_panel_dirty(maybe_apply=False)
        self._run_linear_pipeline(force_save=True, ensure_auto_save=True)
        _consume_auto_tune_prompt_if_needed(
            self._panel,
            request_prompt=request_prompt,
            request_mode=request_mode,
            request_revision=request_revision,
        )
        self._refresh_pipeline_vlm_prompt_controls()

    def _on_step_llm_settings_clicked(self) -> None:
        try:
            open_llm_settings(self._panel)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to open LLM settings from step editor", exc_info=exc)
            return

    def _on_step_auto_tune_clicked(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        base_spec = self.get_spec()
        base_generation = self.get_pipeline_authority_generation()
        candidate = clone_pipeline_spec(base_spec)
        candidate_step = next(
            (
                item
                for item in candidate.steps
                if str(item.id or "") == str(step.id or "")
            ),
            None,
        )
        if candidate_step is None:
            return
        ok, _params = auto_tune_step(
            self._panel,
            candidate_step,
            cv_mode=candidate.cv_mode,
        )
        if not ok:
            return
        try:
            self.apply_spec_transition(
                candidate,
                expected_spec_id=base_spec.spec_id,
                expected_revision=base_spec.revision,
                expected_semantic_digest=pipeline_spec_semantic_digest(
                    base_spec
                ),
                silent=False,
                mutation_operation="auto_tune_pipeline_step",
                mutation_identity_policy=PipelineIdentityPolicy.PRESERVE,
                expected_authority_generation=base_generation,
            )
        except Exception:
            logger.exception(
                "PipelineEditor: stale or rejected step auto-tune"
            )
            notifications.warning(
                self,
                self.tr("Автонастройка не применена"),
                self.tr(
                    "Цепочка изменилась во время автонастройки. "
                    "Запустите автонастройку ещё раз."
                ),
            )
            return
        self._set_preset_current()
        self._select_step_id(step.id)
        self._run_linear_pipeline(force_save=True)

    def _on_steps_context_menu(self, pos) -> None:
        editor_auto_tune.open_steps_context_menu(self, pos)

    def _auto_tune_steps(
        self, start_idx: int, end_idx: int, continue_on_error: bool
    ) -> None:
        editor_auto_tune.auto_tune_steps(self, start_idx, end_idx, continue_on_error)

    def _on_export_presets_clicked(self) -> None:
        editor_presets.export_presets(self)

    def _on_import_presets_clicked(self) -> None:
        editor_presets.import_presets(self)

    def _on_add_step_clicked(self) -> None:
        candidate_reports = None
        try:
            candidate_reports = get_insertion_candidate_reports(
                self._spec,
                self._get_insert_index_for_new_step(),
            )
        except Exception as exc:
            logger.debug("PipelineEditor: failed to build insertion candidate reports", exc_info=exc)
            candidate_reports = None

        definitions = get_step_definitions_from_registry(cv_mode=self._spec.cv_mode)
        catalog = get_graph_node_catalog(self._spec.cv_mode)
        from screen_selector.cv.extension_policy import filter_graph_catalog
        catalog = filter_graph_catalog(self._panel, catalog)
        blocked = {
            step_type: "; ".join(getattr(report, "issues", ()) or ())
            or self.tr("Несовместимо с выходами выбранного шага")
            for step_type, report in (candidate_reports or {}).items()
            if not bool(getattr(report, "compatible", False))
        }
        dialog = QuickAddNodeDialog(
            [(step_type, catalog[step_type]) for step_type in definitions if step_type in catalog],
            title=self.tr("Добавить шаг"),
            context_note=self.tr("Выберите операцию. Новый шаг появится после выбранного."),
            blocked_reasons=blocked,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        step_type = dialog.selected_node_type()
        if not step_type:
            return
        defs = get_step_definitions_from_registry(cv_mode=self._spec.cv_mode)
        d = defs.get(step_type)
        params = dict(getattr(d, "default_params", {}) or {})
        method = get_method_by_step_type(step_type, cv_mode=self._spec.cv_mode)
        if method is not None:
            authored = method.get_authoring_defaults(self._panel, cv_mode=self._spec.cv_mode)
            params.update({key: value for key, value in authored.items() if key in params})
        step = new_step(step_type, params)
        insert_at = self._get_insert_index_for_new_step()
        try:
            self._spec.steps.insert(insert_at, step)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to insert step at index=%s; appending instead", insert_at, exc_info=exc)
            self._spec.steps.append(step)
        self._reload_list(select_first=False)
        self._select_step_id(step.id)
        self._notify_changed()

    def _select_step_id(self, step_id: str) -> None:
        for i in range(self.steps_list.count()):
            item = self.steps_list.item(i)
            if str(item.data(Qt.ItemDataRole.UserRole) or "") == step_id:
                self.steps_list.setCurrentRow(i)
                return

    def _on_remove_step_clicked(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        self._close_step_settings_window(step.id)
        idx = self._find_step_index_by_id(step.id)
        if idx < 0:
            return
        self._spec.steps.pop(idx)
        self._reload_list(select_first=True)
        self._notify_changed()

    def _on_move_step_up(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        if self._step_is_enabled_terminal(step):
            return
        idx = self._find_step_index_by_id(step.id)
        if idx <= 0:
            return
        self._spec.steps[idx - 1], self._spec.steps[idx] = (
            self._spec.steps[idx],
            self._spec.steps[idx - 1],
        )
        self._reload_list(select_first=False)
        self._select_step_id(step.id)
        self._notify_changed()

    def _on_move_step_down(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        idx = self._find_step_index_by_id(step.id)
        if idx < 0 or idx >= len(self._spec.steps) - 1:
            return
        if self._step_is_enabled_terminal(self._spec.steps[idx + 1]):
            return
        self._spec.steps[idx + 1], self._spec.steps[idx] = (
            self._spec.steps[idx],
            self._spec.steps[idx + 1],
        )
        self._reload_list(select_first=False)
        self._select_step_id(step.id)
        self._notify_changed()

    def _notify_changed(self) -> None:
        if getattr(self._panel, "_restoring_ui_state", False):
            self._spec = clone_pipeline_spec(self._committed_spec)
            return
        try:
            prepared = self._prepare_pipeline_commit(
                self._spec,
                origin="ui",
                operation="edit_pipeline",
                identity_policy=PipelineIdentityPolicy.PRESERVE,
            )
        except Exception:
            self._spec = clone_pipeline_spec(self._committed_spec)
            self._reload_list(select_first=False)
            raise
        if prepared.changed:
            self._refresh_step_compatibility()
            self.changed.emit()

    def _on_changed(self) -> None:
        self.step_previews.mark_stale()
        self._schedule_pipeline_save()
        self._mark_panel_dirty(maybe_apply=True)

    def _mark_panel_dirty(self, *, maybe_apply: bool) -> None:
        if self.authoring_scope is not None and self.authoring_scope.active:
            self.authoring_scope.authored()
            return
        try:
            setattr(self._panel, "_params_dirty", True)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to mark panel params dirty", exc_info=exc)
        request_recalculate = getattr(
            self._panel,
            "request_auto_recalculate_result",
            None,
        )
        if maybe_apply and callable(request_recalculate):
            try:
                request_recalculate("linear_pipeline_changed")
            except Exception as exc:
                logger.debug("PipelineEditor: apply-on-fly trigger failed", exc_info=exc)

    def _run_linear_pipeline(
        self,
        *,
        force_save: bool,
        ensure_auto_save: bool | None = None,
    ) -> None:
        quarantined = getattr(
            self,
            "_pipeline_artifact_is_quarantined",
            None,
        )
        if callable(quarantined) and quarantined():
            logger.warning(
                "PipelineEditor: blocked runtime for quarantined artifact"
            )
            return
        workspace = getattr(self._panel, "pipeline_editor", None)
        runner = getattr(workspace, "run_linear_pipeline", None)
        prev_auto_save = getattr(self._panel, "_auto_save_on_apply", True)
        try:
            if ensure_auto_save is not None:
                self._panel._auto_save_on_apply = bool(ensure_auto_save)
            if callable(runner):
                runner(force_save=force_save)
            else:
                self._panel.apply(force_save=force_save)
        except Exception as exc:
            logger.debug("PipelineEditor: linear pipeline run failed force_save=%s", force_save, exc_info=exc)
        finally:
            if ensure_auto_save is not None:
                try:
                    self._panel._auto_save_on_apply = prev_auto_save
                except Exception as exc:
                    logger.debug("PipelineEditor: failed to restore auto-save flag after run", exc_info=exc)

    def refresh_selected_step_params(self) -> None:
        step = self._get_selected_step()
        sel_id = step.id if step is not None else None
        self._reload_list(select_first=False)
        if sel_id:
            self._select_step_id(sel_id)

    def _on_panel_result_ready(self, *args) -> None:
        try:
            if (
                hasattr(self._panel, "mode_box")
                and get_current_algo_mode_key(self._panel) != "Pipeline"
            ):
                return
        except Exception as exc:
            logger.debug("PipelineEditor: failed to validate active mode before showing step previews", exc_info=exc)
        self.refresh_step_previews()

    def refresh_step_previews(self) -> None:
        """Refresh cards from the panel-owned execution trace."""
        trace = getattr(self._panel, "_pipeline_step_previews", None)
        from ..result_identity import trace_publication, variant_publication
        publication = trace_publication(self._panel, trace)
        from ...frame_trials.runtime import active_trials, trial_publication
        trials = active_trials(self._panel)
        if trials is not None:
            result = trials.selected_result
            trace = list(result.pipeline_trace) if result is not None else []
            publication = trial_publication(trials)
        elif self.authoring_scope is not None and self.authoring_scope.active:
            run = self.authoring_scope.lab.selected_run()
            trace = run.trace if run is not None else []
            publication = variant_publication(run, self.authoring_scope.lab.study, getattr(self._panel, "mw", None))
            if not trace:
                value = self.authoring_scope.lab.selected_input()
                if value is not None:
                    from ..engine import _numpy_image_to_qimage
                    trace = [{"id": "variant_input", "title": value.label, "type": "input",
                              "qimg": _numpy_image_to_qimage(value.image()), "idx": 0}]
        self.step_previews.set_trace(trace, publication=publication)
        if self._selected_step_id:
            self.step_previews.select_stage(self._selected_step_id)
        self._refresh_inline_stage_previews(trace)

    def _show_step_results(self) -> None:
        self.pipeline_previews_pane.show()
        self.step_previews.select_stage(self._selected_step_id or "")
        self.step_previews.stage_box.setFocus(Qt.FocusReason.OtherFocusReason)

    def _expand_workflow(self) -> None:
        from ..stage_gallery import show_stage_gallery

        show_stage_gallery(panel=self._panel, parent=self, source="linear")

    def set_inline_stage_preview_visibility(self, visible: bool) -> None:
        self._show_inline_stage_previews = bool(visible)
        self._refresh_inline_stage_previews()

    def _refresh_inline_stage_previews(self, trace: object | None = None) -> None:
        entries = trace if isinstance(trace, list) else getattr(self._panel, "_pipeline_step_previews", None)
        from ...frame_trials.runtime import active_trials
        trials = active_trials(self._panel)
        if trace is None and trials is not None:
            result = trials.selected_result
            entries = result.pipeline_trace if result is not None else []
        elif trace is None and self.authoring_scope is not None and self.authoring_scope.active:
            run = self.authoring_scope.lab.selected_run()
            entries = run.trace if run is not None else []
        by_step_id = {
            str(entry.get("id") or ""): entry
            for entry in (entries or ())
            if isinstance(entry, dict) and str(entry.get("id") or "")
        }
        for step_id, card in self._step_cards.items():
            card.set_runtime_preview(
                by_step_id.get(step_id),
                visible=self._show_inline_stage_previews,
            )
        self.steps_list.sync_card_sizes()

    def _open_stage_runtime(self) -> None:
        from ..stage_gallery_launcher import open_stage_run_inspection

        open_stage_run_inspection(
            panel=self._panel,
            parent=self,
            source="linear",
        )
