from __future__ import annotations

from ui_common import notifications

from copy import deepcopy
import logging
from typing import Optional

from PySide6.QtCore import QEvent, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...panel.constants import (
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
)
from ..models import PipelineSpec, new_step
from ..registry import (
    get_step_definitions_from_registry,
    normalize_step_params,
)
from ..persistence import (
    DraftPersistenceOutcome,
    DraftPersistenceStatus,
)
from ..ui.editor_widget import (
    PipelineEditor,
    PipelineGraphReconciliationFailed,
)
from .host_widget import AdvancedCVMethodFlowHost
from .adapters import pipeline_spec_to_graph_spec
from .view_projection import linear_view_projection
from .persistence import (
    METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    MethodFlowArtifactHealth,
    load_method_flow_state,
    save_method_flow_active_tab,
    save_method_flow_state,
)
from .relationship import (
    DRAFT_RELATIONSHIP_SCHEMA_VERSION,
    DraftRelationship,
    DraftRelationshipState,
    DraftSemanticRelation,
    LinearProjectionSupport,
    classify_draft_relationship,
    establish_equivalent_relationship,
)
from ...async_ops.run_journal import record_refused_run
from ...settings_access import cv_app_mode_for_panel
from ..authoring_scope import active_authoring_scope
from .validation import analyze_graph_spec

logger = logging.getLogger(__name__)


class CVMethodFlowWorkspace(QWidget):
    """Hosts the processing chain and processing graph as separate sections."""

    MINIMUM_WORKING_HEIGHT = 600
    MAXIMUM_WORKING_HEIGHT = MINIMUM_WORKING_HEIGHT * 3
    MINIMUM_SECTION_HEIGHT = 520
    MINIMUM_EDITOR_HEIGHT = 460

    changed = Signal()

    def __init__(self, panel, parent: Optional[QWidget] = None):
        super().__init__(parent or panel)
        self._panel = panel
        self.variant_scope = None
        self._syncing_graph = False
        self._graph_dirty = False
        self._draft_relationship = DraftRelationship(
            schema_version=DRAFT_RELATIONSHIP_SCHEMA_VERSION,
            semantic_relation=DraftSemanticRelation.STALE,
            linear_projection=LinearProjectionSupport.INVALID,
            linear_semantic_digest="",
            graph_semantic_digest="",
            graph_layout_digest="",
            graph_valid=False,
            reason_codes=("workspace_not_initialized",),
        )
        self._quarantined_graph_artifact = None
        self._cv_settings_signal_source = None
        self._runtime_mode_key = UI_MODE_PIPELINE_LINEAR
        self._method_flow_save_pending = False
        self._method_flow_save_timer = QTimer(self)
        self._method_flow_save_timer.setSingleShot(True)
        self._method_flow_save_timer.setInterval(300)
        self._method_flow_save_timer.timeout.connect(
            self._flush_pending_method_flow_save
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setMinimumHeight(self.MINIMUM_WORKING_HEIGHT)
        self.setMaximumHeight(self.MAXIMUM_WORKING_HEIGHT)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )

        mode_header = QHBoxLayout()
        mode_header.setContentsMargins(0, 0, 0, 0)
        mode_header.setSpacing(6)
        self.mode_hint = QLabel("", self)
        self.mode_hint.setWordWrap(True)
        self.resolve_draft_mode_btn = QPushButton(self)
        self.resolve_draft_mode_btn.setVisible(False)
        self.task_catalog_btn = QPushButton(self)
        self.task_catalog_btn.setObjectName("CVOpenTaskCatalog")
        self.task_catalog_btn.clicked.connect(self._open_task_catalog)
        mode_header.addWidget(self.mode_hint, 1)
        mode_header.addWidget(self.task_catalog_btn)
        mode_header.addWidget(self.resolve_draft_mode_btn)
        root.addLayout(mode_header)

        self.linear_group = QGroupBox(self)
        self.linear_group.setMinimumHeight(self.MINIMUM_SECTION_HEIGHT)
        self.linear_group.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        linear_layout = QVBoxLayout(self.linear_group)
        linear_layout.setContentsMargins(6, 6, 6, 6)
        linear_layout.setSpacing(6)
        linear_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

        linear_header = QHBoxLayout()
        linear_header.setContentsMargins(0, 0, 0, 0)
        linear_header.setSpacing(6)
        self.linear_state_label = QLabel(self.linear_group)
        self.linear_state_label.setWordWrap(True)
        linear_header.addWidget(self.linear_state_label, 1)
        from application_test_lab.context_help import DemoHelpButton

        self.linear_demo_button = DemoHelpButton(
            "cv-pipeline",
            getattr(getattr(panel, "mw", None), "settings_manager", None),
            self.linear_group,
        )
        linear_header.addWidget(self.linear_demo_button)
        linear_layout.addLayout(linear_header)

        self.linear_editor = PipelineEditor(panel, self.linear_group)
        self.linear_editor.setMinimumHeight(self.MINIMUM_EDITOR_HEIGHT)
        self.linear_editor.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        linear_layout.addWidget(self.linear_editor, 1)
        root.addWidget(self.linear_group, 1)

        self.graph_group = QGroupBox(self)
        self.graph_group.setMinimumHeight(self.MINIMUM_SECTION_HEIGHT)
        self.graph_group.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        graph_layout = QVBoxLayout(self.graph_group)
        graph_layout.setContentsMargins(6, 6, 6, 6)
        graph_layout.setSpacing(6)
        graph_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

        graph_header = QHBoxLayout()
        graph_header.setContentsMargins(0, 0, 0, 0)
        graph_header.setSpacing(6)
        self.graph_state_label = QLabel(self.graph_group)
        self.graph_state_label.setWordWrap(True)
        self.graph_save_status_label = QLabel(self.graph_group)
        self.graph_save_status_label.setWordWrap(True)
        self.graph_save_status_label.setVisible(False)
        self.retry_graph_save_btn = QPushButton(self.graph_group)
        self.retry_graph_save_btn.setVisible(False)
        self.save_named_graph_btn = QPushButton(self.graph_group)
        self.graph_stage_gallery_btn = QToolButton(self.graph_group)
        self.graph_stage_gallery_btn.setObjectName("CVExpandGraph")
        from ..stage_gallery_launcher import configure_stage_gallery_button

        configure_stage_gallery_button(
            self.graph_stage_gallery_btn,
            tooltip=self.tr(
                "Открыть редактор графа обработки в отдельном окне"
            ),
        )
        graph_header.addWidget(self.graph_state_label, 1)
        graph_header.addWidget(self.graph_save_status_label, 1)
        graph_header.addWidget(self.retry_graph_save_btn)
        graph_header.addWidget(self.graph_stage_gallery_btn)
        graph_header.addWidget(self.save_named_graph_btn)
        graph_layout.addLayout(graph_header)

        self.graph_host = AdvancedCVMethodFlowHost(panel, self.graph_group)
        self.graph_host.setMinimumHeight(self.MINIMUM_EDITOR_HEIGHT)
        self.graph_host.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        graph_layout.addWidget(self.graph_host, 1)
        root.addWidget(self.graph_group, 1)

        self.linear_editor.changed.connect(self._on_linear_editor_changed)
        self.graph_host.changed.connect(self._on_graph_changed)
        self.graph_host.layoutChanged.connect(self._on_graph_layout_changed)
        self.graph_host.resyncRequested.connect(self._on_graph_resync_requested)
        self.graph_host.applyLinearRequested.connect(self._on_apply_graph_to_linear_requested)
        self.graph_stage_gallery_btn.clicked.connect(self._expand_graph)
        self.save_named_graph_btn.clicked.connect(
            self._on_save_named_graph_requested
        )
        self.retry_graph_save_btn.clicked.connect(
            self._retry_method_flow_save
        )
        self.resolve_draft_mode_btn.clicked.connect(
            self._on_resolve_draft_mode_requested
        )

        self._sync_graph_from_linear(clear_dirty=True)
        self.restore_persisted_state()
        self._connect_cv_settings_changed()
        self.retranslate_texts()
        self._update_runtime_labels()

        from ...variant_lab.editor_scope import VariantEditorScope
        from ...variant_lab.widget import VariantLabWidget
        self.variant_lab = VariantLabWidget(self)
        self.variant_scope = VariantEditorScope(self, self.variant_lab)
        self.linear_editor.authoring_scope = self.variant_scope
        root.insertWidget(1, self.variant_lab)

    def get_spec(self) -> PipelineSpec:
        return self.linear_editor.get_spec()

    def linear_view_available(self) -> bool:
        """Whether the current processing can be edited as a chain safely."""
        if self._quarantined_graph_artifact is not None:
            return False
        if not self._draft_relationship.graph_semantic_local and not self._draft_relationship.transition_failure_reason:
            return True
        return linear_view_projection(self.linear_editor.get_spec(), self.graph_host.get_graph_spec()) is not None

    def show_linear_view(self) -> bool:
        """Project graph edits without replacing the graph or its layout/history."""
        if not self.linear_view_available():
            return False
        if self._draft_relationship.graph_semantic_local:
            spec = linear_view_projection(self.linear_editor.get_spec(), self.graph_host.get_graph_spec())
            if spec is None:
                return False
            self._syncing_graph = True
            try:
                self.linear_editor.import_spec(
                    spec, silent=True, mutation_origin="ui",
                    mutation_operation="show_linear_view",
                )
                self.graph_host.bind_pipeline_spec(self.linear_editor.get_spec())
                self.linear_editor._flush_pending_pipeline_save()
            finally:
                self._syncing_graph = False
        self._establish_draft_relationship_baseline(reason_code="show_linear_view")
        self._set_runtime_mode(UI_MODE_PIPELINE_LINEAR, persist=True)
        return True

    def start_method_chain(self, spec: PipelineSpec) -> None:
        """Start a new chain from the explicitly selected single operation."""
        self._syncing_graph = True
        try:
            self.linear_editor.import_spec(
                spec, silent=True, mutation_origin="ui",
                mutation_operation="start_method_chain",
            )
            self.graph_host.bind_pipeline_spec(self.linear_editor.get_spec())
            self.graph_host.import_pipeline_spec(self.linear_editor.get_spec())
            self._quarantined_graph_artifact = None
            self._establish_draft_relationship_baseline(reason_code="start_method_chain")
            self.linear_editor._flush_pending_pipeline_save()
        finally:
            self._syncing_graph = False
        self._update_hint()
        self._set_runtime_mode(UI_MODE_PIPELINE_LINEAR, persist=True)
        self.changed.emit()

    def set_spec(self, spec: PipelineSpec, silent: bool = False) -> None:
        self.import_spec(spec, silent=silent)

    def import_spec(
        self,
        spec: PipelineSpec,
        *,
        silent: bool = False,
        mutation_origin: str = "import",
        mutation_operation: str = "import_pipeline_spec",
    ) -> None:
        before_generation = self.get_pipeline_authority_generation()
        self.linear_editor.import_spec(
            spec,
            silent=silent,
            mutation_origin=mutation_origin,
            mutation_operation=mutation_operation,
        )
        if (
            silent
            and self.get_pipeline_authority_generation()
            != before_generation
        ):
            self.reconcile_graph_after_linear_authority_change(
                context="pipeline import"
            )

    def hydrate_spec(
        self,
        spec: PipelineSpec,
        *,
        silent: bool = True,
        mutation_origin: str = "persistence",
        mutation_operation: str = "hydrate_pipeline_spec",
    ) -> None:
        before_generation = self.get_pipeline_authority_generation()
        self.linear_editor.hydrate_spec(
            spec,
            silent=silent,
            mutation_origin=mutation_origin,
            mutation_operation=mutation_operation,
        )
        if (
            silent
            and self.get_pipeline_authority_generation()
            != before_generation
        ):
            self.reconcile_graph_after_linear_authority_change(
                context="pipeline hydration"
            )

    def apply_spec_transition(self, spec: PipelineSpec, **expected):
        require_reconciliation = bool(
            expected.pop("require_graph_reconciliation_success", False)
        )
        before_generation = self.get_pipeline_authority_generation()
        prepared = self.linear_editor.apply_spec_transition(spec, **expected)
        if (
            bool(expected.get("silent", False))
            and self.get_pipeline_authority_generation()
            != before_generation
        ):
            try:
                reconciled = self.reconcile_graph_after_linear_authority_change(
                    context="guarded pipeline transition"
                )
            except Exception as exc:
                if require_reconciliation:
                    raise PipelineGraphReconciliationFailed(
                        "Linear draft committed, but graph reconciliation raised."
                    ) from exc
                raise
            if require_reconciliation and not reconciled:
                raise PipelineGraphReconciliationFailed(
                    "Linear draft committed, but graph reconciliation failed."
                )
            if (
                require_reconciliation
                and self._draft_relationship.transition_failure_reason
            ):
                raise PipelineGraphReconciliationFailed(
                    "Linear draft committed, but graph relationship "
                    "finalization failed."
                )
        if expected.get("mutation_identity_policy") == "replace":
            self._activate_replaced_draft(UI_MODE_PIPELINE_LINEAR)
        return prepared

    def _activate_replaced_draft(self, mode_key: str) -> None:
        """A new authored recipe becomes the run/assignment target as well."""
        from ...panel.constants import set_current_algo_ui_mode
        from ...panel.params import explicit_parameter_edit

        # Keep the other draft intact, including independently edited graphs.
        # This is selection, not a graph-to-chain conversion or an automatic run.
        with explicit_parameter_edit(self._panel):
            if not set_current_algo_ui_mode(self._panel, mode_key):
                raise RuntimeError("CV panel cannot activate the replaced draft")
            self.select_runtime_mode(mode_key)

    def get_pipeline_authority_generation(self) -> int:
        return self.linear_editor.get_pipeline_authority_generation()

    def refresh_selected_step_params(self) -> None:
        """Refresh the parameter card without publishing authored state."""

        self.linear_editor.refresh_selected_step_params()

    def reconcile_graph_after_linear_authority_change(
        self,
        *,
        context: str,
        persist_immediately: bool = True,
    ) -> bool:
        """Preserve protected graph edits or resync an unmodified graph."""

        spec = self.linear_editor.get_spec()
        if self._graph_dirty:
            try:
                self.graph_host.bind_pipeline_spec(spec)
            except Exception:
                logger.exception(
                    "Method-flow workspace: failed to bind changed linear "
                    "pipeline while graph has protected edits"
                )
            self._refresh_draft_relationship(
                reason_code="linear_changed_while_graph_protected",
            )
            self.graph_host.set_status_message(
                self.tr(
                    "Processing chain changed while graph has local edits"
                )
            )
            self._update_hint()
            self._update_runtime_labels()
            if persist_immediately:
                self._persist_method_flow_state()
            return True

        synced = self._sync_graph_from_linear_safely(
            clear_dirty=True,
            context=context,
        )
        if persist_immediately:
            self._persist_method_flow_state()
        return synced

    def refresh_runtime_previews(self) -> None:
        self.linear_editor.refresh_step_previews()

    def refresh_program_mode_context(self) -> None:
        """Refresh mismatch affordances without mutating either authored draft."""

        self._update_runtime_labels()

    def _expand_graph(self) -> None:
        from ..stage_gallery import show_stage_gallery

        show_stage_gallery(panel=self._panel, parent=self, source="graph")

    def get_graph_spec(self):
        return self.graph_host.get_graph_spec()

    def set_graph_spec(self, spec) -> None:
        before_generation = self.get_graph_authority_generation()
        self.graph_host.import_graph_spec(spec)
        if self.get_graph_authority_generation() != before_generation:
            self._set_graph_dirty(True)

    def apply_graph_spec_transition(self, spec, **expected) -> None:
        before_generation = self.get_graph_authority_generation()
        self.graph_host.apply_graph_spec_transition(spec, **expected)
        if self.get_graph_authority_generation() != before_generation:
            self._set_graph_dirty(True)
        if expected.get("mutation_identity_policy") == "replace":
            self._activate_replaced_draft(UI_MODE_PIPELINE_GRAPH)

    def get_graph_authority_generation(self) -> int:
        return self.graph_host.get_graph_authority_generation()

    def get_draft_relationship(self) -> DraftRelationship:
        return self._draft_relationship

    def get_draft_relationship_state(self) -> DraftRelationshipState:
        return self._draft_relationship.state

    def get_quarantined_graph_artifact(self):
        return deepcopy(self._quarantined_graph_artifact)

    def is_advanced_runtime_selected(self) -> bool:
        return self._runtime_mode_key == UI_MODE_PIPELINE_GRAPH

    def get_runtime_graph_spec(self):
        if self.is_advanced_runtime_selected():
            return self.graph_host.get_graph_spec()
        return None

    def get_runtime_mode_key(self) -> str:
        return self._runtime_mode_key

    def capture_draft_state(self) -> dict:
        """Snapshot exact authored drafts and their local relationship/history."""
        return {
            "linear": deepcopy(self.linear_editor.get_spec()),
            "graph": deepcopy(self.graph_host.get_graph_spec()),
            "relationship": deepcopy(self._draft_relationship),
            "graph_dirty": self._graph_dirty,
            "runtime_mode": self._runtime_mode_key,
            "graph_quarantine": deepcopy(self._quarantined_graph_artifact),
            "linear_artifact": deepcopy(self.linear_editor._pipeline_artifact_state),
            "graph_history": self.graph_host._history.checkpoint(),
            "bound_linear": deepcopy(getattr(self.graph_host, "_pending_pipeline_spec", None)),
        }

    def restore_draft_state(self, state: dict, *, mutation_origin: str) -> None:
        """Restore through editor authorities without persisting temporary state."""
        self._method_flow_save_timer.stop()
        self._method_flow_save_pending = False
        self.linear_editor._pipeline_save_timer.stop()
        self.linear_editor._pipeline_save_pending = False
        previous = self._syncing_graph
        self._syncing_graph = True
        try:
            self.linear_editor.restore_authoring_snapshot(deepcopy(state["linear"]))
            self.graph_host.restore_authoring_snapshot(deepcopy(state["graph"]))
            self._draft_relationship = deepcopy(state["relationship"])
            self._graph_dirty = bool(state["graph_dirty"])
            self._runtime_mode_key = state["runtime_mode"]
            self._quarantined_graph_artifact = deepcopy(state["graph_quarantine"])
            self.linear_editor._pipeline_artifact_state = deepcopy(state["linear_artifact"])
            self.graph_host._history.restore_checkpoint(state["graph_history"])
            self.graph_host._pending_pipeline_spec = deepcopy(state["bound_linear"])
            self.graph_host._update_history_buttons()
            adapter = getattr(self.graph_host, "_unified_history_adapter", None)
            if adapter is not None:
                adapter.notify_source_changed()
            self._update_hint()
            self._update_runtime_labels()
        finally:
            self._syncing_graph = previous

    def select_runtime_mode(self, mode_key: str) -> None:
        self._set_runtime_mode(mode_key, persist=True)

    def run_linear_pipeline(
        self,
        *,
        force_save: bool = True,
        show_warning_dialogs: bool | None = None,
        initiator: str = "user",
    ) -> None:
        if self.linear_editor.is_pipeline_artifact_quarantined():
            logger.warning(
                "Method-flow workspace: blocked linear runtime for "
                "quarantined artifact"
            )
            return
        self._apply_runtime_mode(
            UI_MODE_PIPELINE_LINEAR,
            force_save=force_save,
            show_warning_dialogs=show_warning_dialogs,
            initiator=initiator,
        )

    def run_graph_pipeline(
        self,
        *,
        force_save: bool = True,
        show_warning_dialogs: bool | None = None,
        initiator: str = "user",
    ) -> None:
        validation = analyze_graph_spec(self.graph_host.get_graph_spec())
        if not validation.compatible:
            reasons = [
                str(item or "").strip()
                for item in tuple(validation.issues or ())
                if str(item or "").strip()
            ]
            if not reasons:
                reasons = [
                    str(issue or "").strip()
                    for node_report in validation.node_reports.values()
                    for issue in tuple(node_report.issues or ())
                    if str(issue or "").strip()
                ]
            reason = reasons[0] if reasons else self.tr("исправьте связи блоков")
            self._set_runtime_mode(UI_MODE_PIPELINE_GRAPH, persist=True)
            record_refused_run(self._panel, "graph_incompatible", reason, mode="Pipeline",
                               ui_mode=UI_MODE_PIPELINE_GRAPH, initiator=initiator)
            self.graph_host.set_status_message(
                self.tr("Граф пока нельзя запустить: {reason}").format(
                    reason=reason
                )
            )
            return
        self._apply_runtime_mode(
            UI_MODE_PIPELINE_GRAPH,
            force_save=force_save,
            show_warning_dialogs=show_warning_dialogs,
            initiator=initiator,
        )

    def restore_persisted_state(self) -> None:
        state = load_method_flow_state(self._panel)
        self._quarantined_graph_artifact = (
            state
            if state.graph_artifact_health
            is MethodFlowArtifactHealth.QUARANTINED
            else None
        )
        if state.graph_spec is not None:
            self._syncing_graph = True
            try:
                persisted_relationship = state.relationship_evidence
                if persisted_relationship is not None:
                    self._draft_relationship = persisted_relationship
                self.graph_host.hydrate_graph_spec(state.graph_spec)
                self._refresh_draft_relationship(
                    legacy_graph_dirty=bool(state.graph_dirty),
                    reason_code="draft_restored",
                )
                if (
                    persisted_relationship is not None
                    and persisted_relationship.state
                    is not self._draft_relationship.state
                ):
                    logger.info(
                        "Method-flow workspace: persisted relationship %s "
                        "was reclassified as %s against current drafts",
                        persisted_relationship.state.value,
                        self._draft_relationship.state.value,
                    )
                if (
                    persisted_relationship is None
                    and self._draft_relationship.semantic_relation
                    is DraftSemanticRelation.EQUIVALENT
                    and self._draft_relationship.linearly_exportable
                    and not self._graph_dirty
                ):
                    self._establish_draft_relationship_baseline(
                        reason_code="legacy_relationship_reconstructed",
                    )
                if self._graph_dirty:
                    self.graph_host.set_status_message(self.tr("Processing graph draft restored"))
                else:
                    self.graph_host.set_status_message(self.tr("Processing graph restored"))
            finally:
                self._syncing_graph = False
        runtime_mode = (
            UI_MODE_PIPELINE_GRAPH
            if state.active_tab == "advanced"
            and self._quarantined_graph_artifact is None
            else UI_MODE_PIPELINE_LINEAR
        )
        self._set_runtime_mode(runtime_mode, persist=False)
        if self._quarantined_graph_artifact is not None:
            self.graph_host.set_status_message(
                self.tr(
                    "Saved processing graph artifact is quarantined and preserved; "
                    "use explicit resync to replace it."
                )
            )
        self.graph_host.refresh_view()
        self._update_hint()

    def retranslate_texts(self) -> None:
        self.task_catalog_btn.setText(self.tr("Готовые задачи…"))
        self.linear_group.setTitle(self.tr("Цепочка"))
        self.graph_group.setTitle(self.tr("Граф обработки"))
        self.graph_stage_gallery_btn.setToolTip(
            self.tr("Открыть редактор графа обработки в отдельном окне")
        )
        self.graph_stage_gallery_btn.setAccessibleName(
            self.graph_stage_gallery_btn.toolTip()
        )
        self.save_named_graph_btn.setText(
            self.tr("Сохранить граф как artifact")
        )
        self.retry_graph_save_btn.setText(self.tr("Повторить сохранение"))
        self.resolve_draft_mode_btn.setText(self.tr("Режим draft…"))
        if hasattr(self.linear_editor, "retranslate_ui"):
            self.linear_editor.retranslate_ui()
        if hasattr(self.graph_host, "retranslate_ui"):
            self.graph_host.retranslate_ui()
        self._update_hint()
        self._update_runtime_labels()

    def retranslate_ui(self) -> None:
        self.retranslate_texts()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_texts()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        dialog = getattr(self, "_task_catalog_dialog", None)
        if dialog is not None:
            dialog.close()
        if self.variant_scope is not None and self.variant_scope.active:
            self.variant_scope.leave()
        if hasattr(self, "variant_lab"):
            self.variant_lab.shutdown()
        if getattr(self.linear_editor, "_pipeline_save_pending", False):
            self.linear_editor._flush_pending_pipeline_save()
        if self._method_flow_save_pending:
            self._flush_pending_method_flow_save()
        super().closeEvent(event)

    def _open_task_catalog(self) -> None:
        from screen_selector.cv.task_catalog.ui import open_task_catalog_dialog

        current = getattr(self, "_task_catalog_dialog", None)
        if current is not None:
            current.raise_()
            current.activateWindow()
            return
        self._task_catalog_dialog = open_task_catalog_dialog(self._panel, self)
        self._task_catalog_dialog.destroyed.connect(self._task_catalog_closed)

    def _task_catalog_closed(self, *_args) -> None:
        self._task_catalog_dialog = None

    def _refresh_draft_relationship(
        self,
        *,
        legacy_graph_dirty: bool | None = None,
        reason_code: str = "",
        transition_failure_reason: str | None = None,
    ) -> DraftRelationship:
        try:
            relationship = classify_draft_relationship(
                self.linear_editor.get_spec(),
                self.graph_host.get_graph_spec(),
                previous=self._draft_relationship,
                legacy_graph_dirty=legacy_graph_dirty,
                reason_code=reason_code,
                transition_failure_reason=transition_failure_reason,
            )
        except Exception:
            logger.exception(
                "Method-flow workspace: failed to classify draft "
                "relationship"
            )
            relationship = DraftRelationship(
                schema_version=DRAFT_RELATIONSHIP_SCHEMA_VERSION,
                semantic_relation=DraftSemanticRelation.STALE,
                linear_projection=LinearProjectionSupport.INVALID,
                linear_semantic_digest="",
                graph_semantic_digest="",
                graph_layout_digest="",
                graph_valid=False,
                transition_failure_reason=(
                    str(transition_failure_reason or "")
                ),
                reason_codes=("relationship_classification_failed",),
            )
        self._draft_relationship = relationship
        self._graph_dirty = relationship.has_graph_local_edits
        return relationship

    def _establish_draft_relationship_baseline(
        self,
        *,
        reason_code: str,
    ) -> DraftRelationship:
        relationship = establish_equivalent_relationship(
            self.linear_editor.get_spec(),
            self.graph_host.get_graph_spec(),
            reason_code=reason_code,
        )
        self._draft_relationship = relationship
        self._graph_dirty = False
        return relationship

    def _set_graph_dirty(
        self,
        value: bool,
        *,
        relationship_reason: str = "",
        transition_failure_reason: str | None = None,
    ) -> None:
        self._refresh_draft_relationship(
            legacy_graph_dirty=bool(value),
            reason_code=relationship_reason,
            transition_failure_reason=transition_failure_reason,
        )
        self._update_hint()
        self._update_runtime_labels()

    def _set_runtime_mode(
        self,
        mode_key: str,
        *,
        persist: bool,
    ) -> None:
        normalized = (
            UI_MODE_PIPELINE_GRAPH
            if str(mode_key) == UI_MODE_PIPELINE_GRAPH
            else UI_MODE_PIPELINE_LINEAR
        )
        if (
            normalized == UI_MODE_PIPELINE_GRAPH
            and self._quarantined_graph_artifact is not None
        ):
            normalized = UI_MODE_PIPELINE_LINEAR
            self.graph_host.set_status_message(
                self.tr(
                    "Quarantined processing graph artifact cannot be executed."
                )
            )
        self._runtime_mode_key = normalized
        self._update_runtime_labels()
        scope = active_authoring_scope(self._panel)
        if scope is not None:
            scope.authored()
            return
        if persist:
            outcome = self._persist_method_flow_state()
            if outcome.durable:
                save_method_flow_active_tab(
                    self._panel,
                    "advanced" if self.is_advanced_runtime_selected() else "linear",
                )

    def _apply_runtime_mode(
        self,
        mode_key: str,
        *,
        force_save: bool,
        show_warning_dialogs: bool | None = None,
        initiator: str = "user",
    ) -> None:
        self._set_runtime_mode(mode_key, persist=True)
        if self.variant_scope is not None and self.variant_scope.active:
            self.variant_lab.run_preview()
            return
        if self._panel is None:
            return
        previous_override = getattr(self._panel, "_runtime_algo_mode_override", None)
        try:
            setattr(self._panel, "_runtime_algo_mode_override", "Pipeline")
            self._panel.apply(
                force_save=force_save,
                show_warning_dialogs=show_warning_dialogs,
                initiator=initiator,
            )
        finally:
            setattr(self._panel, "_runtime_algo_mode_override", previous_override)

    def _connect_cv_settings_changed(self) -> None:
        source = None
        try:
            main_window = getattr(self._panel, "mw", None)
            if main_window is None:
                for widget in QApplication.topLevelWidgets():
                    if hasattr(widget, "cv_settings_tab"):
                        main_window = widget
                        break
            source = getattr(main_window, "cv_settings_tab", None)
        except Exception as exc:
            logger.debug("Method-flow workspace: failed to resolve CV settings tab source", exc_info=exc)
            source = None
        if source is None or not hasattr(source, "settings_changed"):
            return
        if self._cv_settings_signal_source is source:
            return
        if self._cv_settings_signal_source is not None:
            try:
                self._cv_settings_signal_source.settings_changed.disconnect(
                    self._on_external_cv_settings_changed
                )
            except Exception as exc:
                logger.debug("Method-flow workspace: failed to disconnect previous CV settings signal source", exc_info=exc)
        try:
            source.settings_changed.connect(self._on_external_cv_settings_changed)
            self._cv_settings_signal_source = source
        except Exception as exc:
            logger.debug("Method-flow workspace: failed to connect external CV settings signal", exc_info=exc)
            self._cv_settings_signal_source = None

    def _on_external_cv_settings_changed(self) -> None:
        self.graph_host.refresh_view()
        self.graph_host.set_status_message(self.tr("Processing graph settings updated"))
        self._update_runtime_labels()
        self._persist_method_flow_state()

    def _current_program_mode(self):
        return cv_app_mode_for_panel(
            self._panel,
            context="CVMethodFlowWorkspace.program_mode",
        )

    def _draft_mode_mismatch(self) -> bool:
        current_mode = self._current_program_mode()
        if current_mode is None:
            return False
        target = str(getattr(current_mode, "value", current_mode) or "")
        draft_modes = {
            str(getattr(mode, "value", mode) or "")
            for mode in (
                getattr(self.linear_editor.get_spec(), "cv_mode", None),
                getattr(self.graph_host.get_graph_spec(), "cv_mode", None),
            )
            if mode is not None
        }
        return bool(draft_modes and any(mode != target for mode in draft_modes))

    def _mode_conversion_missing_steps(self, target_mode) -> tuple[str, ...]:
        definitions = get_step_definitions_from_registry(cv_mode=target_mode)
        return tuple(
            str(step.type)
            for step in tuple(self.linear_editor.get_spec().steps or ())
            if str(step.type) not in definitions
        )

    def _build_default_draft_for_mode(self, target_mode) -> PipelineSpec:
        return PipelineSpec(
            cv_mode=target_mode,
            metadata={"created_for_program_mode": target_mode.value},
        )

    def _convert_linear_draft_to_mode(self, target_mode) -> PipelineSpec:
        source = self.linear_editor.get_spec()
        missing = self._mode_conversion_missing_steps(target_mode)
        if missing:
            raise ValueError(
                "Target mode does not register steps: " + ", ".join(missing)
            )
        converted = PipelineSpec(
            cv_mode=target_mode,
            metadata={
                **dict(source.metadata or {}),
                "converted_from_cv_mode": str(
                    getattr(source.cv_mode, "value", source.cv_mode)
                ),
                "converted_to_cv_mode": target_mode.value,
            },
        )
        converted.steps = []
        for source_step in tuple(source.steps or ()):
            step = new_step(
                str(source_step.type),
                normalize_step_params(
                    str(source_step.type),
                    dict(source_step.params or {}),
                    cv_mode=target_mode,
                ),
            )
            step.enabled = bool(source_step.enabled)
            converted.steps.append(step)
        return converted

    def replace_drafts_for_program_mode(self, *, strategy: str) -> None:
        target_mode = self._current_program_mode()
        if target_mode is None:
            raise RuntimeError("Current CV program mode is unavailable.")
        if strategy == "new_default":
            candidate = self._build_default_draft_for_mode(target_mode)
        elif strategy == "convert_linear":
            candidate = self._convert_linear_draft_to_mode(target_mode)
        else:
            raise ValueError(f"Unknown draft mode strategy: {strategy!r}")
        self.linear_editor.import_spec(
            candidate,
            silent=False,
            mutation_origin="program_mode_resolution",
            mutation_operation=strategy,
        )
        self.linear_editor._flush_pending_pipeline_save()
        if not self._sync_graph_from_linear_safely(
            clear_dirty=True,
            context="program mode draft resolution",
            failure_reason="program_mode_draft_resolution_failed",
        ):
            raise RuntimeError(
                "Linear draft was replaced, but graph synchronization failed."
            )
        self._persist_method_flow_state()
        self._update_runtime_labels()

    def _on_resolve_draft_mode_requested(self) -> None:
        target_mode = self._current_program_mode()
        if target_mode is None or not self._draft_mode_mismatch():
            return
        linear_mode = getattr(self.linear_editor.get_spec(), "cv_mode", None)
        missing = self._mode_conversion_missing_steps(target_mode)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(self.tr("Режим pipeline draft"))
        box.setText(
            self.tr(
                "Pipeline draft создан для {draft}, а текущий режим программы — {program}."
            ).format(
                draft=str(getattr(linear_mode, "value", linear_mode) or "—"),
                program=target_mode.value,
            )
        )
        box.setInformativeText(
            self.tr(
                "Можно продолжить работу с исходным draft, создать новый draft "
                "по умолчанию или преобразовать совместимые шаги. Создание и "
                "преобразование явно заменят linear и graph drafts."
            )
        )
        continue_btn = box.addButton(
            self.tr("Продолжить с текущим draft"),
            QMessageBox.ButtonRole.RejectRole,
        )
        new_btn = box.addButton(
            self.tr("Создать для текущего режима"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        convert_btn = box.addButton(
            self.tr("Преобразовать совместимые шаги"),
            QMessageBox.ButtonRole.ActionRole,
        )
        convert_btn.setEnabled(not missing)
        if missing:
            convert_btn.setToolTip(
                self.tr("Недоступные шаги: {steps}").format(
                    steps=", ".join(missing)
                )
            )
        box.setDefaultButton(continue_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked == new_btn:
            self.replace_drafts_for_program_mode(strategy="new_default")
        elif clicked == convert_btn:
            self.replace_drafts_for_program_mode(strategy="convert_linear")

    def _persist_method_flow_state(self) -> DraftPersistenceOutcome:
        self._method_flow_save_timer.stop()
        self._method_flow_save_pending = False
        scope = active_authoring_scope(self._panel)
        if scope is not None:
            scope.authored()
            return DraftPersistenceOutcome(status=DraftPersistenceStatus.SAVED)
        if self._quarantined_graph_artifact is not None:
            outcome = DraftPersistenceOutcome(
                status=DraftPersistenceStatus.BLOCKED,
                failed_keys=(METHOD_FLOW_DRAFT_ENVELOPE_KEY,),
            )
            self._publish_method_flow_persistence_outcome(outcome)
            return outcome
        outcome = save_method_flow_state(
            self._panel,
            self.graph_host.get_graph_spec(),
            graph_dirty=self._graph_dirty,
            relationship_evidence=self._draft_relationship,
        )
        self._publish_method_flow_persistence_outcome(outcome)
        return outcome

    def _schedule_method_flow_save(self) -> None:
        scope = active_authoring_scope(self._panel)
        if scope is not None:
            scope.authored()
            return
        if self._quarantined_graph_artifact is not None:
            return
        self._method_flow_save_pending = True
        self._method_flow_save_timer.start()

    def _flush_pending_method_flow_save(self) -> DraftPersistenceOutcome:
        return self._persist_method_flow_state()

    def _retry_method_flow_save(self) -> None:
        self._persist_method_flow_state()

    def _publish_method_flow_persistence_outcome(
        self,
        outcome: DraftPersistenceOutcome,
    ) -> None:
        if outcome.status is DraftPersistenceStatus.SAVED:
            self.graph_save_status_label.setVisible(False)
            self.retry_graph_save_btn.setVisible(False)
            return
        if outcome.status is DraftPersistenceStatus.BLOCKED:
            text = self.tr(
                "Черновик графа изолирован; требуется явное восстановление."
            )
        else:
            text = self.tr(
                "Graph draft не сохранён. Изменения остаются в текущей "
                "сессии."
            )
        self.graph_save_status_label.setText(text)
        self.graph_save_status_label.setVisible(True)
        self.retry_graph_save_btn.setVisible(outcome.retryable)

    def _update_hint(self) -> None:
        if self._quarantined_graph_artifact is not None:
            self.mode_hint.setText(
                self.tr(
                    "Saved graph artifact is quarantined and kept for recovery. "
                    "Explicitly resync from the processing chain to replace it."
                )
            )
            return
        relationship = self._draft_relationship.state
        if not self._draft_relationship.graph_valid:
            self.mode_hint.setText(
                self.tr(
                    "The graph is invalid. Fix graph diagnostics before "
                    "running or exporting it."
                )
            )
            return
        if (
            self._draft_relationship.linear_projection
            is LinearProjectionSupport.INVALID
        ):
            self.mode_hint.setText(
                self.tr(
                    "Linear export evaluation failed. Graph runtime validity "
                    "is unchanged; inspect export diagnostics before export."
                )
            )
            return
        if relationship is DraftRelationshipState.UNSUPPORTED:
            self.mode_hint.setText(
                self.tr(
                    "Эту схему можно редактировать только в графе. "
                    "Упростите соединения, чтобы стала доступна вкладка «Цепочка»."
                )
            )
            return
        if relationship is DraftRelationshipState.DIVERGED:
            self.mode_hint.setText(
                self.tr(
                    "Схема изменена в графе. Если вкладка «Цепочка» доступна, "
                    "переключение перенесёт в неё текущие изменения."
                )
            )
            return
        if relationship is DraftRelationshipState.STALE:
            self.mode_hint.setText(
                self.tr(
                    "The graph draft is stale relative to the processing "
                    "chain. Resync it before relying on equivalence."
                )
            )
            return
        if self._graph_dirty:
            self.mode_hint.setText(
                self.tr(
                    "Изменения графа сохранены. Переключение представления "
                    "сохраняет параметры и расположение узлов."
                )
            )
            return
        if not self._draft_relationship.projection_matches_current_linear:
            self.mode_hint.setText(
                self.tr(
                    "Цепочка и граф описывают одну обработку. "
                    "Вкладки переключают представление схемы."
                )
            )
            return
        self.mode_hint.setText(
            self.tr(
                "Добавляйте операции кнопками + в списке. "
                "Вкладки «Цепочка» и «Граф» переключают представление схемы."
            )
        )

    def _update_runtime_labels(self) -> None:
        linear_active = self._runtime_mode_key == UI_MODE_PIPELINE_LINEAR
        graph_active = self._runtime_mode_key == UI_MODE_PIPELINE_GRAPH

        def mode_value(value) -> str:
            return str(getattr(value, "value", value) or "").strip()

        try:
            current_app_mode = mode_value(
                cv_app_mode_for_panel(
                    self._panel,
                    context="CVMethodFlowWorkspace.labels",
                )
            )
        except Exception:
            current_app_mode = ""
        linear_mode = mode_value(getattr(self.linear_editor.get_spec(), "cv_mode", ""))
        graph_mode = mode_value(
            getattr(self.graph_host.get_graph_spec(), "cv_mode", "")
        )

        def with_mode(state: str, draft_mode: str) -> str:
            if not draft_mode:
                return state
            text = self.tr("{state} · draft: {mode}").format(
                state=state,
                mode=draft_mode,
            )
            if current_app_mode and current_app_mode != draft_mode:
                text += self.tr(" · режим программы: {mode}").format(
                    mode=current_app_mode
                )
            return text

        self.linear_state_label.setText(
            with_mode(
                self.tr("Текущая обработка")
                if linear_active
                else self.tr("Выберите «Цепочка»"),
                linear_mode,
            )
        )
        if self._quarantined_graph_artifact is not None:
            graph_state = self.tr("Quarantined artifact preserved")
        elif not self._draft_relationship.graph_valid:
            graph_state = self.tr("Граф невалиден")
        elif (
            self._draft_relationship.linear_projection
            is LinearProjectionSupport.INVALID
        ):
            graph_state = self.tr("Ошибка оценки linear export")
        elif (
            self._draft_relationship.state
            is DraftRelationshipState.UNSUPPORTED
        ):
            graph_state = self.tr("Не экспортируется в цепочку")
        elif (
            self._draft_relationship.state
            is DraftRelationshipState.DIVERGED
        ):
            graph_state = self.tr("Расходится с цепочкой")
        elif (
            self._draft_relationship.state
            is DraftRelationshipState.STALE
        ):
            graph_state = self.tr("Устарел относительно цепочки")
        elif self._graph_dirty:
            graph_state = self.tr("Эквивалентен, есть локальные правки")
        elif not self._draft_relationship.projection_matches_current_linear:
            graph_state = self.tr("Эквивалентен, экспорт изменит цепочку")
        elif graph_active:
            graph_state = self.tr("Текущая обработка")
        else:
            graph_state = self.tr("Выберите «Граф»")
        self.graph_state_label.setText(with_mode(graph_state, graph_mode))
        mode_mismatch = bool(
            current_app_mode
            and any(
                draft_mode and draft_mode != current_app_mode
                for draft_mode in (linear_mode, graph_mode)
            )
        )
        self.resolve_draft_mode_btn.setVisible(mode_mismatch)
        self.resolve_draft_mode_btn.setText(self.tr("Режим draft…"))
        self.resolve_draft_mode_btn.setToolTip(
            self.tr(
                "Продолжить с исходным draft, создать новый для текущего "
                "Program Mode или явно преобразовать совместимые шаги."
            )
        )

    def _sync_graph_from_linear(self, *, clear_dirty: bool) -> None:
        if self._syncing_graph:
            return
        self._syncing_graph = True
        try:
            spec = self.linear_editor.get_spec()
            self.graph_host.bind_pipeline_spec(spec)
            graph = pipeline_spec_to_graph_spec(spec)
            # Switching views and editing a chain retain positions of surviving
            # nodes. A tab switch alone never rebuilds the graph authority.
            previous_graph = self.graph_host.get_graph_spec()
            previous_nodes = {node.id: node for node in previous_graph.nodes}
            for node in graph.nodes:
                previous = previous_nodes.get(node.id)
                if previous is not None:
                    node.position = previous.position
                    if previous.node_type == node.node_type:
                        node.title = previous.title
                    for key in ("layout", "locked"):
                        if key in previous.metadata:
                            node.metadata[key] = deepcopy(previous.metadata[key])
            if "comment_frames" in previous_graph.metadata:
                graph.metadata["comment_frames"] = deepcopy(previous_graph.metadata["comment_frames"])
            self.graph_host.import_graph_spec(graph)
            if clear_dirty:
                try:
                    self._establish_draft_relationship_baseline(
                        reason_code="linear_to_graph_sync_succeeded",
                    )
                except Exception:
                    logger.exception(
                        "Method-flow workspace: graph authority committed "
                        "but relationship finalization failed"
                    )
                    self._refresh_draft_relationship(
                        reason_code="linear_to_graph_relationship_failed",
                        transition_failure_reason=(
                            "linear_to_graph_relationship_failed"
                        ),
                    )
                for refresh in (
                    self._update_hint,
                    self._update_runtime_labels,
                    lambda: self.graph_host.set_status_message(
                        self.tr("Processing graph synced from processing chain")
                    ),
                ):
                    try:
                        refresh()
                    except Exception:
                        logger.exception(
                            "Method-flow workspace: post-sync UI refresh failed"
                        )
        finally:
            self._syncing_graph = False

    def _sync_graph_from_linear_safely(
        self,
        *,
        clear_dirty: bool,
        context: str,
        failure_reason: str = "linear_to_graph_sync_failed",
    ) -> bool:
        try:
            self._sync_graph_from_linear(clear_dirty=clear_dirty)
            return True
        except Exception:
            logger.exception(
                "Method-flow workspace: graph sync failed after %s",
                str(context or "linear change"),
            )
            self._set_graph_dirty(
                self._graph_dirty,
                relationship_reason=failure_reason,
                transition_failure_reason=failure_reason,
            )
            try:
                self.graph_host.bind_pipeline_spec(
                    self.linear_editor.get_spec()
                )
                self.graph_host.set_status_message(
                    self.tr(
                        "Processing chain changed; graph synchronization "
                        "failed"
                    )
                )
            except Exception:
                logger.exception(
                    "Method-flow workspace: failed to publish graph "
                    "divergence state"
                )
            self._update_hint()
            return False

    def _on_linear_editor_changed(self) -> None:
        if self._syncing_graph:
            return
        self.reconcile_graph_after_linear_authority_change(
            context="linear editor change",
            persist_immediately=False,
        )
        self._schedule_method_flow_save()
        if active_authoring_scope(self._panel) is not None:
            return
        self.changed.emit()

    def _on_graph_changed(self) -> None:
        if self._syncing_graph:
            return
        self._set_graph_dirty(True)
        self._schedule_method_flow_save()
        if active_authoring_scope(self._panel) is not None:
            return
        # Hydrating an element's binding changes the displayed graph, but
        # contributes no unsaved parameter edit or automatic calculation.
        if getattr(self._panel, "_restoring_selection_analysis_state", False):
            return
        setattr(self._panel, "_params_dirty", True)
        request_recalculate = getattr(
            self._panel,
            "request_auto_recalculate_result",
            None,
        )
        if callable(request_recalculate):
            request_recalculate("method_graph_changed")

    def _on_graph_layout_changed(self) -> None:
        if self._syncing_graph:
            return
        self._set_graph_dirty(True)
        self._schedule_method_flow_save()
        if active_authoring_scope(self._panel) is not None:
            return

    def _on_graph_resync_requested(self) -> None:
        if not self._sync_graph_from_linear_safely(
            clear_dirty=True,
            context="explicit graph resync",
            failure_reason="explicit_graph_resync_failed",
        ):
            self.graph_host.set_status_message(
                self.tr(
                    "Graph resync failed. The previous graph artifact was "
                    "preserved; fix the reported issue and retry."
                )
            )
            self._update_hint()
            self._update_runtime_labels()
            return
        self._quarantined_graph_artifact = None
        self._update_hint()
        self._update_runtime_labels()
        self._persist_method_flow_state()

    def _on_save_named_graph_requested(self) -> None:
        recipe_port = getattr(
            getattr(self._panel, "context_ports", None),
            "recipe",
            None,
        )
        publish = getattr(recipe_port, "publish_graph_artifact", None)
        if not callable(publish):
            self.graph_host.set_status_message(
                self.tr("Named graph artifact owner is unavailable.")
            )
            return
        name, accepted = QInputDialog.getText(
            self,
            self.tr("Сохранить граф как artifact"),
            self.tr("Имя graph artifact:"),
        )
        if not accepted or not str(name or "").strip():
            return
        try:
            publish(
                panel=self._panel,
                artifact_name=str(name),
                overwrite=False,
            )
        except FileExistsError:
            answer = QMessageBox.question(
                self,
                self.tr("Перезаписать graph artifact?"),
                self.tr(
                    "Graph artifact с таким именем уже существует. "
                    "Перезаписать его?"
                ),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                publish(
                    panel=self._panel,
                    artifact_name=str(name),
                    overwrite=True,
                )
            except Exception as exc:
                self.graph_host.set_status_message(
                    self.tr("Graph artifact не сохранён: {error}").format(
                        error=exc
                    )
                )
                return
        except Exception as exc:
            self.graph_host.set_status_message(
                self.tr("Graph artifact не сохранён: {error}").format(
                    error=exc
                )
            )
            return
        self.graph_host.set_status_message(
            self.tr("Graph artifact сохранён: {name}").format(
                name=" ".join(str(name).split()).strip()
            )
        )

    def _on_apply_graph_to_linear_requested(self) -> None:
        if self._quarantined_graph_artifact is not None:
            self.graph_host.set_status_message(
                self.tr(
                    "Quarantined processing graph artifact cannot overwrite the "
                    "linear pipeline."
                )
            )
            return
        conversion = self.graph_host.export_graph_to_pipeline()
        if not conversion.compatible or conversion.spec is None:
            self._refresh_draft_relationship(
                reason_code="graph_to_linear_conversion_unsupported",
            )
            self._update_hint()
            self._update_runtime_labels()
            self.graph_host.set_status_message(self.tr("Processing graph cannot be applied to the processing chain"))
            self.graph_host.show_linear_export_status()
            return
        if bool(getattr(conversion, "requires_confirmation", False)):
            self.graph_host.show_linear_export_status()
            diagnostic_lines = [
                str(getattr(item, "message", "") or "").strip()
                for item in tuple(
                    getattr(conversion, "diagnostics", ()) or ()
                )
                if str(getattr(item, "message", "") or "").strip()
            ]
            message = self.tr(
                "The graph can be converted only with documented lowering. "
                "Review the conversion report before replacing the processing "
                "pipeline."
            )
            if diagnostic_lines:
                message += "\n\n" + "\n".join(
                    f"• {line}" for line in diagnostic_lines[:6]
                )
            answer = QMessageBox.question(
                self,
                self.tr("Confirm Lowered Conversion"),
                message,
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.graph_host.set_status_message(
                    self.tr("Processing-chain replacement cancelled after conversion review")
                )
                return
        self.linear_editor.import_spec(
            conversion.spec,
            silent=False,
            mutation_origin="conversion",
            mutation_operation="graph_to_linear",
        )
        self.linear_editor._flush_pending_pipeline_save()
        if not self._sync_graph_from_linear_safely(
            clear_dirty=True,
            context="graph to linear resync",
            failure_reason="graph_to_linear_resync_failed",
        ):
            self._persist_method_flow_state()
            self.graph_host.set_status_message(
                self.tr(
                    "Processing chain was updated, but graph resync failed. "
                    "The existing graph draft was preserved; retry explicit "
                    "resync."
                )
            )
            try:
                notifications.warning(
                    self,
                    self.tr("Processing Graph Partially Applied"),
                    self.tr(
                        "The processing chain was updated, but the graph "
                        "could not be resynchronized. The existing graph "
                        "draft was preserved."
                    ),
                )
            except Exception:
                logger.exception(
                    "Method-flow workspace: failed to show partial graph "
                    "resync warning"
                )
            return
        self._set_runtime_mode(UI_MODE_PIPELINE_LINEAR, persist=True)
        self.graph_host.set_status_message(self.tr("Processing graph applied to processing chain"))
        try:
            notifications.information(
                self,
                self.tr("Processing Graph Applied"),
                self.tr(
                    "The processing graph was exported back to the processing chain."
                ),
            )
        except Exception as exc:
            logger.debug("Method-flow workspace: failed to show graph-applied information dialog", exc_info=exc)


AdvancedPipelineWorkspace = CVMethodFlowWorkspace
