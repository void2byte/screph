"""Own canvas presentation descriptors, pane assignments and runtime frames."""

from __future__ import annotations

from dataclasses import replace
import logging
import uuid

from PySide6.QtCore import QObject, Signal

from screen_selector.selector.application.canvas.presentations.capture import (
    CanvasPresentationCapture,
    capture_pane,
    capture_source,
)
from screen_selector.selector.application.canvas.presentations.descriptor_policy import (
    restore_descriptor,
    export_descriptor,
    descriptor_after_source_change,
)
from screen_selector.selector.application.canvas.presentations.pane_projection import (
    project_frame_to_pane,
)

from screen_selector.selector.application.canvas.presentations.cache import (
    CanvasPresentationCache,
)
from screen_selector.selector.application.canvas.presentations.graph_evaluator import (
    CanvasPresentationGraphEvaluator,
)
from screen_selector.selector.application.canvas.presentations.material_store import (
    CanvasMaterialRecord,
    CanvasMaterialRetention,
    CanvasPresentationMaterialStore,
    presentation_persistence_policy,
)
from screen_selector.selector.application.canvas.presentations.resolver import (
    CanvasPresentationResolver,
)
from screen_selector.selector.application.canvas.presentations.state_store import (
    CanvasPresentationStateStore,
)
from screen_selector.selector.application.canvas.workspace.transaction import (
    CanvasWorkspaceRollbackError,
    CanvasWorkspaceMutationRejected,
    CanvasWorkspaceTransaction,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssue,
    CanvasIssueCategory,
    CanvasIssueCode,
    CanvasOperationFailure,
    CanvasOperationResult,
    canvas_issue,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationFrame,
    CanvasPresentationIssue,
    CanvasPresentationKind,
    CanvasPresentationSampleability,
    CanvasPresentationSpec,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.display_transform import (
    DisplayTransform,
    RAW_DISPLAY_TRANSFORM,
)
from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingState,
    PresentationProcessingStatus,
)

logger = logging.getLogger(__name__)


class CanvasPresentationController(QObject):
    presentation_registered = Signal(object)
    presentation_updated = Signal(object)
    presentation_removed = Signal(str)
    assignment_changed = Signal(str, str)
    frame_changed = Signal(str, object)
    pane_status_changed = Signal(str, object)

    SOURCE_PRESENTATION_ID = "source"

    def __init__(
        self,
        *,
        canvas_controller,
        workspace,
        resolver=None,
        cache=None,
        project_artifact_loader=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._canvas_controller = canvas_controller
        self._workspace = workspace
        self._resolver = resolver or CanvasPresentationResolver(canvas_controller)
        self._cache = cache or CanvasPresentationCache()
        self._graph_evaluator = CanvasPresentationGraphEvaluator(
            resolver=self._resolver,
            cache=self._cache,
        )
        self._state_store = CanvasPresentationStateStore()
        self._frames: dict[str, CanvasPresentationFrame] = {}
        self._request_revision = 0
        self._material_store = CanvasPresentationMaterialStore()
        self._project_artifact_loader = project_artifact_loader
        self._interaction_session = None
        self._upstream_by_presentation: dict[str, tuple[str, ...]] = {}
        self._downstream_by_presentation: dict[str, set[str]] = {}
        self._resolver.register_artifact_adapter(
            "default", self._resolve_registered_artifact
        )
        projection_hub = getattr(canvas_controller, "projection_hub", None)
        claim_display = getattr(
            projection_hub,
            "claim_presentation_display_owner",
            None,
        )
        if callable(claim_display):
            claim_display(self)
        self._install_source_spec()
        pane_attached = getattr(workspace, "pane_attached", None)
        if pane_attached is None:
            pane_attached = workspace.pane_added
        pane_detached = getattr(workspace, "pane_detached", None)
        if pane_detached is None:
            pane_detached = workspace.pane_removed
        pane_attached.connect(self._on_pane_added)
        pane_detached.connect(self._on_pane_removed)
        for pane in workspace.panes():
            self._on_pane_added(pane)
        source_signal = getattr(canvas_controller, "source_image_changed", None)
        if source_signal is not None:
            source_signal.connect(self._on_source_changed)

    @property
    def resolver(self):
        return self._resolver

    def specs(self) -> tuple[CanvasPresentationSpec, ...]:
        return self._state_store.specs()

    def spec(self, presentation_id: str) -> CanvasPresentationSpec | None:
        return self._state_store.spec(presentation_id)

    def frame(self, presentation_id: str) -> CanvasPresentationFrame | None:
        return self._frames.get(str(presentation_id or ""))

    def assignment(self, pane_id: str) -> str:
        return self._state_store.assignment(pane_id)

    def frame_for_pane(self, pane_id: str) -> CanvasPresentationFrame | None:
        return self.frame(self.assignment(pane_id))

    def presentation_capture_for_pane(
        self, pane_id: str
    ) -> CanvasPresentationCapture | None:
        """Capture the selected pane presentation without falling back to source."""
        presentation_id = self.assignment(pane_id)
        return capture_pane(
            self._workspace.pane(str(pane_id or "")),
            self.spec(presentation_id),
            self.frame(presentation_id),
        )

    def canonical_source_capture(self) -> CanvasPresentationCapture | None:
        """Return owned canonical pixels independently of pane assignments."""
        spec = self.spec(self.SOURCE_PRESENTATION_ID)
        if spec is None:
            return None
        frame = self.frame(self.SOURCE_PRESENTATION_ID)
        if frame is None:
            frame = self._resolve_and_publish(self.SOURCE_PRESENTATION_ID)
        return capture_source(spec, frame, pane_id=self._workspace.PRIMARY_PANE_ID)

    def artifact_material(self, artifact_ref: str) -> CanvasArtifactMaterial | None:
        return self._material_store.material(artifact_ref)

    def artifact_material_record(
        self,
        artifact_ref: str,
    ) -> CanvasMaterialRecord | None:
        """Return immutable material ownership metadata for transactions."""

        return self._material_store.record(artifact_ref)

    def set_project_artifact_loader(self, loader) -> None:
        if loader is not None and not (
            callable(loader) or callable(getattr(loader, "load_canvas_material", None))
        ):
            raise TypeError(
                "Canvas project artifact loader must be callable or expose "
                "load_canvas_material()."
            )
        self._project_artifact_loader = loader

    def set_interaction_session(self, session) -> None:
        if session is not None and not callable(
            getattr(session, "cancel_active_gesture", None)
        ):
            raise TypeError(
                "Canvas interaction session must expose cancel_active_gesture()."
            )
        self._interaction_session = session

    def persistence_policy(self, presentation_id: str):
        spec = self._state_store.require_spec(presentation_id)
        return presentation_persistence_policy(
            spec,
            material_record=self._material_store.record(spec.artifact_ref),
        )

    def assigned_panes(self, presentation_id: str) -> tuple[str, ...]:
        return self._state_store.assigned_panes(presentation_id)

    def lease_frame(self, presentation_id: str):
        spec = self._state_store.require_spec(presentation_id)
        return self._cache.lease(spec)

    def register(self, spec: CanvasPresentationSpec) -> CanvasPresentationSpec:
        spec = self._with_inferred_dependencies(spec)
        self._validate_dependencies(spec)
        self._state_store.register(spec)
        self._index_dependencies(spec)
        self.presentation_registered.emit(spec)
        self._refresh_pane_choices()
        frame = self._resolve_and_publish(spec.presentation_id)
        logger.info(
            "Canvas presentation registered: presentation=%s kind=%s "
            "spec_status=%s frame_status=%s",
            spec.presentation_id,
            spec.kind.value,
            spec.status.value,
            frame.status.value,
        )
        return spec

    def update(self, spec: CanvasPresentationSpec) -> CanvasPresentationSpec:
        spec = self._with_inferred_dependencies(spec)
        self._validate_dependencies(spec)
        self._unindex_dependencies(spec.presentation_id)
        self._index_dependencies(spec)
        self._cache.clear_presentation(spec.presentation_id)
        self._state_store.update(spec)
        self.presentation_updated.emit(spec)
        self._refresh_pane_choices()
        frame = self._resolve_and_publish(spec.presentation_id)
        self._mark_downstream_stale(spec.presentation_id)
        logger.info(
            "Canvas presentation updated: presentation=%s kind=%s "
            "spec_status=%s frame_status=%s content_revision=%s",
            spec.presentation_id,
            spec.kind.value,
            spec.status.value,
            frame.status.value,
            spec.content_revision,
        )
        return spec

    def remove(self, presentation_id: str) -> CanvasOperationResult[str]:
        presentation_id = str(presentation_id or "")
        if presentation_id == self.SOURCE_PRESENTATION_ID:
            return CanvasOperationResult.failure(
                canvas_issue(
                    CanvasIssueCode.PRESENTATION_SOURCE_REMOVE_REJECTED,
                    "The canonical source presentation cannot be removed.",
                    CanvasIssueCategory.USER_REJECTION,
                    **self._diagnostic_context(
                        "remove_presentation",
                        presentation_id=presentation_id,
                    ),
                )
            )
        if self._state_store.spec(presentation_id) is None:
            return CanvasOperationResult.failure(
                canvas_issue(
                    CanvasIssueCode.PRESENTATION_MISSING,
                    "Canvas presentation removal targets a missing presentation.",
                    CanvasIssueCategory.STALE_INPUT,
                    **self._diagnostic_context(
                        "remove_presentation",
                        presentation_id=presentation_id,
                    ),
                )
            )
        dependent_ids = tuple(self.dependents(presentation_id))
        assigned_panes = self.assigned_panes(presentation_id)
        if any(
            not self._finalize_assignment_gesture(pane_id) for pane_id in assigned_panes
        ):
            issue = canvas_issue(
                CanvasIssueCode.GESTURE_FINALIZE_REJECTED,
                "Canvas presentation removal requires the active gesture to finish.",
                CanvasIssueCategory.USER_REJECTION,
                **self._diagnostic_context(
                    "remove_presentation",
                    presentation_id=presentation_id,
                    pane_ids=assigned_panes,
                ),
            )
            logger.warning(
                "Canvas presentation removal rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        try:
            if assigned_panes:
                with CanvasWorkspaceTransaction(
                    workspace=self._workspace,
                    presentation_controller=self,
                    operation="remove_canvas_presentation",
                ) as transaction:
                    for pane_id in assigned_panes:
                        transaction.assign(pane_id, self.SOURCE_PRESENTATION_ID)
                    transaction.commit()
        except CanvasWorkspaceMutationRejected as exc:
            return CanvasOperationResult.failure(exc.issue)
        except CanvasWorkspaceRollbackError as exc:
            return CanvasOperationResult.failure(
                CanvasIssue(
                    "canvas_presentation_remove_rollback_failed",
                    str(exc) or "Canvas presentation removal rollback was incomplete.",
                    CanvasIssueCategory.INVARIANT_VIOLATION,
                    self._diagnostic_context(
                        "remove_presentation",
                        presentation_id=presentation_id,
                    ),
                )
            )
        except CanvasOperationFailure as exc:
            return CanvasOperationResult.failure(exc.issue)
        except Exception as exc:
            logger.exception(
                "Canvas presentation removal failed before registry commit: "
                "presentation=%s",
                presentation_id,
            )
            return CanvasOperationResult.failure(
                CanvasIssue(
                    "canvas_presentation_remove_failed",
                    str(exc) or "Canvas presentation could not be removed.",
                    CanvasIssueCategory.RECOVERABLE_RUNTIME,
                    self._diagnostic_context(
                        "remove_presentation",
                        presentation_id=presentation_id,
                    ),
                )
            )
        self._unindex_dependencies(presentation_id)
        removed_spec = self._state_store.remove(presentation_id)
        if removed_spec is None:
            raise RuntimeError(
                "Canvas presentation disappeared during an atomic removal."
            )
        if removed_spec.artifact_ref and not self._artifact_ref_is_referenced(
            removed_spec.artifact_ref
        ):
            self._material_store.discard(removed_spec.artifact_ref)
        self._frames.pop(presentation_id, None)
        self._cache.clear_presentation(presentation_id)
        self.presentation_removed.emit(presentation_id)
        self._mark_dependents_unavailable(
            dependent_ids,
            code="upstream_presentation_missing",
            message=f"Required upstream presentation was removed: {presentation_id}",
        )
        self._refresh_pane_choices()
        logger.info(
            "Canvas presentation removed: presentation=%s reassigned_panes=%s",
            presentation_id,
            assigned_panes,
        )
        return CanvasOperationResult.success(presentation_id)

    def assign(
        self,
        pane_id: str,
        presentation_id: str,
    ) -> CanvasOperationResult[str]:
        pane_id = str(pane_id or "")
        presentation_id = str(presentation_id or "")
        pane = self._workspace.pane(pane_id)
        if pane is None:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_PANE_MISSING,
                "Canvas presentation assignment targets a missing pane.",
                CanvasIssueCategory.STALE_INPUT,
                **self._diagnostic_context(
                    "assign_presentation",
                    pane_id=pane_id,
                    presentation_id=presentation_id,
                ),
            )
            logger.warning(
                "Canvas presentation assignment rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        if self._state_store.spec(presentation_id) is None:
            issue = canvas_issue(
                CanvasIssueCode.PRESENTATION_MISSING,
                "Canvas presentation assignment targets a missing presentation.",
                CanvasIssueCategory.STALE_INPUT,
                **self._diagnostic_context(
                    "assign_presentation",
                    pane_id=pane_id,
                    presentation_id=presentation_id,
                ),
            )
            logger.warning(
                "Canvas presentation assignment rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        previous = self._state_store.assignment(pane_id)
        if previous != presentation_id and not self._finalize_assignment_gesture(
            pane_id
        ):
            issue = canvas_issue(
                CanvasIssueCode.GESTURE_FINALIZE_REJECTED,
                "Canvas presentation assignment requires the active gesture to finish.",
                CanvasIssueCategory.USER_REJECTION,
                **self._diagnostic_context(
                    "assign_presentation",
                    pane_id=pane_id,
                    presentation_id=presentation_id,
                ),
            )
            logger.warning(
                "Canvas presentation assignment rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        try:
            frame = self._resolve_and_publish(presentation_id)
            self._state_store.assign(pane_id, presentation_id)
            # Resolution precedes the assignment commit so a resolver failure
            # cannot mutate membership. Apply the already committed frame to
            # this newly assigned pane explicitly.
            if previous != presentation_id:
                self._apply_to_pane(pane, frame)
            setter = getattr(pane, "set_current_presentation", None)
            if callable(setter):
                setter(presentation_id)
        except Exception as exc:
            rollback_error = None
            try:
                if previous and self._state_store.spec(previous) is not None:
                    self._state_store.assign(pane_id, previous)
                    previous_frame = self.frame(previous)
                    if previous_frame is not None:
                        self._apply_to_pane(pane, previous_frame)
            except Exception as restore_exc:
                rollback_error = restore_exc
                logger.exception(
                    "Canvas assignment rollback failed: pane=%s previous=%s "
                    "requested=%s",
                    pane_id,
                    previous,
                    presentation_id,
                )
            issue = CanvasIssue(
                (
                    "canvas_presentation_assignment_rollback_failed"
                    if rollback_error is not None
                    else "canvas_presentation_assignment_failed"
                ),
                str(rollback_error or exc)
                or "Canvas presentation assignment could not be applied.",
                (
                    CanvasIssueCategory.INVARIANT_VIOLATION
                    if rollback_error is not None
                    else CanvasIssueCategory.RECOVERABLE_RUNTIME
                ),
                self._diagnostic_context(
                    "assign_presentation",
                    pane_id=pane_id,
                    presentation_id=presentation_id,
                    previous_presentation_id=previous,
                ),
            )
            logger.exception(
                "Canvas presentation assignment failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        self.assignment_changed.emit(pane_id, presentation_id)
        logger.info(
            "Canvas presentation assigned: pane=%s previous=%s current=%s "
            "kind=%s frame_status=%s interaction_eligible=%s",
            pane_id,
            previous,
            presentation_id,
            self._state_store.require_spec(presentation_id).kind.value,
            frame.status.value,
            frame.canvas_interaction_eligible,
        )
        return CanvasOperationResult.success(presentation_id)

    def remove_registered_presentation_for_rollback(
        self,
        presentation_id: str,
    ) -> bool:
        """Undo transaction-local registration without starting a transaction."""

        normalized = str(presentation_id or "")
        if (
            not normalized
            or normalized == self.SOURCE_PRESENTATION_ID
            or self._state_store.spec(normalized) is None
        ):
            return False
        self._unindex_dependencies(normalized)
        removed_spec = self._state_store.remove(normalized)
        if removed_spec is None:
            return False
        if removed_spec.artifact_ref and not self._artifact_ref_is_referenced(
            removed_spec.artifact_ref
        ):
            self._material_store.discard(removed_spec.artifact_ref)
        self._frames.pop(normalized, None)
        self._cache.clear_presentation(normalized)
        logger.info(
            "Canvas transaction registration removed during rollback: "
            "presentation=%s",
            normalized,
        )
        return True

    def _finalize_assignment_gesture(self, pane_id: str) -> bool:
        session = self._interaction_session
        if session is None:
            return True
        active_getter = getattr(self._workspace, "active_pane", None)
        active = active_getter() if callable(active_getter) else None
        if str(getattr(active, "pane_id", "") or "") != str(pane_id or ""):
            return True
        if str(getattr(session, "gesture_owner_pane_id", "") or "") != str(
            pane_id or ""
        ):
            return True
        return bool(
            session.cancel_active_gesture(
                reason="canvas_presentation_assignment_changed"
            )
        )

    def set_display_transform_for_pane(
        self,
        pane_id: str,
        transform: DisplayTransform,
    ) -> CanvasOperationResult[str]:
        """Result-based pane display command with stable failure categories."""

        context = self._diagnostic_context(
            "set_display_transform",
            pane_id=str(pane_id or ""),
            presentation_id=self.assignment(pane_id),
        )
        try:
            presentation_id = self._set_display_transform_for_pane(
                pane_id,
                transform,
            )
        except CanvasWorkspaceMutationRejected as exc:
            issue = CanvasIssue(
                exc.code,
                str(exc),
                CanvasIssueCategory.USER_REJECTION,
                {**context, **exc.context},
            )
            logger.warning(
                "Canvas display transform rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        except (TypeError, ValueError) as exc:
            issue = CanvasIssue(
                "canvas_display_transform_input_invalid",
                str(exc) or "Canvas display transform input is invalid.",
                CanvasIssueCategory.STALE_INPUT,
                context,
            )
            logger.warning(
                "Canvas display transform rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        except CanvasWorkspaceRollbackError as exc:
            issue = CanvasIssue(
                "canvas_display_transform_rollback_failed",
                str(exc) or "Canvas display transform rollback was incomplete.",
                CanvasIssueCategory.INVARIANT_VIOLATION,
                context,
            )
            logger.exception(
                "Canvas display transform failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        except CanvasOperationFailure as exc:
            logger.error(
                "Canvas display transform failed: code=%s context=%s",
                exc.issue.code,
                dict(exc.issue.context),
            )
            return CanvasOperationResult.failure(exc.issue)
        except Exception as exc:
            issue = CanvasIssue(
                "canvas_display_transform_commit_failed",
                str(exc) or "Canvas display transform could not be applied.",
                CanvasIssueCategory.RECOVERABLE_RUNTIME,
                context,
            )
            logger.exception(
                "Canvas display transform failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        return CanvasOperationResult.success(presentation_id)

    try_set_display_transform_for_pane = set_display_transform_for_pane

    def _set_display_transform_for_pane(
        self,
        pane_id: str,
        transform: DisplayTransform,
    ) -> str:
        state = transform.normalized()
        assigned = self.assignment(pane_id) or self.SOURCE_PRESENTATION_ID
        current = self._state_store.spec(assigned)
        if (
            current is not None
            and current.kind is CanvasPresentationKind.SOURCE
            and not state.active
        ):
            if assigned == self.SOURCE_PRESENTATION_ID:
                return assigned
            assignment = self.assign(pane_id, self.SOURCE_PRESENTATION_ID)
            if not assignment.ok:
                raise CanvasWorkspaceMutationRejected(
                    issue=assignment.primary_issue,
                )
            return self.SOURCE_PRESENTATION_ID
        options = {
            "channel": state.channel,
            "low": state.low,
            "high": state.high,
            "lookup_table": [list(row) for row in state.lookup_table],
        }
        if (
            current is not None
            and current.kind is CanvasPresentationKind.DISPLAY_TRANSFORM
        ):
            if current.to_dict()["display_options"] == options:
                return current.presentation_id
            spec = replace(
                current,
                display_options=options,
                content_revision=current.content_revision + 1,
            )
            self.update(spec)
            return spec.presentation_id
        input_frame = self.frame(assigned)
        if input_frame is None:
            input_frame = self._resolve_and_publish(assigned)
        if (
            input_frame.status is not CanvasPresentationStatus.READY
            or input_frame.material_kind != "image"
            or input_frame.sampleability
            is not CanvasPresentationSampleability.EXACT_IMAGE
            or input_frame.material_payload is None
        ):
            raise ValueError("Display transform requires an exact-image presentation.")
        presentation_id = f"display-{uuid.uuid4().hex}"
        spec = self._new_spec(
            presentation_id,
            CanvasPresentationKind.DISPLAY_TRANSFORM,
            f"Display {len(self._state_store.specs())}",
            display_options=options,
            upstream_presentation_ids=(
                () if assigned == self.SOURCE_PRESENTATION_ID else (assigned,)
            ),
        )
        with CanvasWorkspaceTransaction(
            workspace=self._workspace,
            presentation_controller=self,
            operation="create_canvas_display_transform",
        ) as transaction:
            transaction.register(spec)
            transaction.assign(pane_id, presentation_id)
            transaction.commit()
        return presentation_id

    def display_transform_for_pane(self, pane_id: str) -> DisplayTransform:
        spec = self.spec(self.assignment(pane_id))
        if spec is None or spec.kind is not CanvasPresentationKind.DISPLAY_TRANSFORM:
            return RAW_DISPLAY_TRANSFORM
        options = dict(spec.display_options)
        return DisplayTransform(
            channel=options.get("channel", "rgb"),
            low=options.get("low", 0.0),
            high=options.get("high", 255.0),
            lookup_table=tuple(tuple(row) for row in options.get("lookup_table", ())),
        ).normalized()

    def register_artifact_material(
        self,
        artifact_ref: str,
        material: CanvasArtifactMaterial,
        *,
        retention: CanvasMaterialRetention | str | None = None,
        owner: str = "canvas.presentation",
    ) -> CanvasMaterialRecord:
        normalized = str(artifact_ref or "").strip()
        if not normalized:
            raise ValueError("artifact_ref must be non-empty")
        record = self._material_store.register(
            normalized,
            material,
            retention=retention,
            owner=owner,
        )
        self._refresh_artifact_presentations(normalized)
        return record

    def discard_artifact_material(
        self,
        artifact_ref: str,
    ) -> CanvasMaterialRecord | None:
        """Discard one runtime material and invalidate referencing frames."""

        normalized = str(artifact_ref or "").strip()
        if not normalized:
            return None
        record = self._material_store.discard(normalized)
        if record is not None:
            self._refresh_artifact_presentations(normalized)
        return record

    def _refresh_artifact_presentations(self, artifact_ref: str) -> None:
        for spec in self._state_store.specs():
            presentation_id = spec.presentation_id
            if spec.artifact_ref == artifact_ref:
                self._cache.clear_presentation(presentation_id)
                self._resolve_and_publish(presentation_id)
                self._mark_downstream_stale(presentation_id)

    def _artifact_ref_is_referenced(self, artifact_ref: str) -> bool:
        normalized = str(artifact_ref or "")
        return any(
            spec.artifact_ref == normalized for spec in self._state_store.specs()
        )

    def publish_processed_material(
        self,
        presentation_id: str,
        *,
        state: PresentationProcessingState,
        material: CanvasArtifactMaterial,
    ) -> CanvasPresentationSpec:
        """Publish pixels, revision and full recipe as one observable transition."""
        spec = self._state_store.require_spec(presentation_id)
        if spec.kind is not CanvasPresentationKind.PROCESSED_RASTER:
            raise ValueError("processed material belongs only to processed_raster")
        if not isinstance(state, PresentationProcessingState):
            raise TypeError("state must be PresentationProcessingState")
        if not isinstance(material, CanvasArtifactMaterial):
            raise TypeError("material must be CanvasArtifactMaterial")
        if not state.result_artifact_ref:
            raise ValueError("accepted processing state requires result_artifact_ref")
        if (
            state.status is not PresentationProcessingStatus.READY
            or not state.last_applied_recipe
            or state.applied_recipe_hash != material.execution_recipe_hash
            or state.applied_pipeline_revision != material.applied_pipeline_revision
            or state.result_material_revision != material.material_revision
            or state.result_material_kind != material.material_kind
            or material.source_revision != spec.source_revision
            or material.context_revision != spec.context_revision
        ):
            raise ValueError(
                "material, applied recipe and processing revisions must be accepted atomically"
            )
        artifact_ref = state.result_artifact_ref
        previous_ref = spec.artifact_ref
        self._material_store.register(
            artifact_ref,
            material,
            retention=CanvasMaterialRetention.REPRODUCIBLE,
            owner="presentation_processing",
        )
        updated = replace(
            spec,
            artifact_ref=artifact_ref,
            processing=state.to_dict(),
            status=CanvasPresentationStatus.READY,
            issues=(),
            provenance={
                **dict(spec.provenance),
                "adapter_id": "default",
                "material_revision": material.material_revision,
                "artifact_revision": material.artifact_revision,
                "execution_recipe_hash": material.execution_recipe_hash,
                "applied_pipeline_revision": material.applied_pipeline_revision,
            },
            content_revision=spec.content_revision + 1,
        )
        self._cache.clear_presentation(presentation_id)
        self._state_store.update(updated)
        if (
            previous_ref
            and previous_ref != artifact_ref
            and not self._artifact_ref_is_referenced(previous_ref)
        ):
            self._material_store.discard(previous_ref)
        self.presentation_updated.emit(updated)
        self._refresh_pane_choices()
        self._resolve_and_publish(presentation_id)
        self._mark_downstream_stale(presentation_id)
        return updated

    def register_artifact_adapter(self, adapter_id: str, adapter) -> None:
        self._resolver.register_artifact_adapter(adapter_id, adapter)

    def dependencies(self, presentation_id: str) -> tuple[str, ...]:
        return self._upstream_by_presentation.get(str(presentation_id or ""), ())

    def dependents(self, presentation_id: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                self._downstream_by_presentation.get(str(presentation_id or ""), set())
            )
        )

    def set_processing_state(
        self,
        presentation_id: str,
        state: PresentationProcessingState,
    ) -> CanvasPresentationSpec:
        spec = self._state_store.require_spec(presentation_id)
        if spec.kind is not CanvasPresentationKind.PROCESSED_RASTER:
            raise ValueError(
                "processing state belongs only to processed_raster presentations"
            )
        if not isinstance(state, PresentationProcessingState):
            raise TypeError("state must be PresentationProcessingState")
        return self.update(
            replace(
                spec,
                processing=state.to_dict(),
                content_revision=spec.content_revision + 1,
            )
        )

    def update_processing_draft(
        self,
        presentation_id: str,
        state: PresentationProcessingState,
    ) -> CanvasPresentationSpec:
        """Update panel-local draft metadata without invalidating applied material."""
        spec = self._state_store.require_spec(presentation_id)
        if spec.kind is not CanvasPresentationKind.PROCESSED_RASTER:
            raise ValueError(
                "processing state belongs only to processed_raster presentations"
            )
        if not isinstance(state, PresentationProcessingState):
            raise TypeError("state must be PresentationProcessingState")
        updated = replace(spec, processing=state.to_dict())
        self._state_store.update(updated)
        self.presentation_updated.emit(updated)
        self._refresh_pane_choices()
        return updated

    def create_processed_raster(
        self,
        *,
        input_presentation_id: str = SOURCE_PRESENTATION_ID,
        label: str = "Processed",
        state: PresentationProcessingState | None = None,
    ) -> CanvasPresentationSpec:
        presentation_id = f"processed-{uuid.uuid4().hex}"
        processing = state or PresentationProcessingState(
            input_presentation_id=input_presentation_id,
            input_source_revision=int(
                getattr(self._canvas_controller, "source_revision", 0)
            ),
            input_context_revision=int(
                getattr(self._canvas_controller, "context_revision", 0)
            ),
        )
        if processing.input_presentation_id != input_presentation_id:
            raise ValueError(
                "processing state input_presentation_id must match the "
                "working presentation dependency"
            )
        spec = self._new_spec(
            presentation_id,
            CanvasPresentationKind.PROCESSED_RASTER,
            label,
            processing=processing.to_dict(),
            upstream_presentation_ids=(input_presentation_id,),
        )
        return self.register(spec)

    def swap_assignments(
        self,
        first_pane_id: str,
        second_pane_id: str,
    ) -> CanvasOperationResult[tuple[str, str]]:
        first, second = self.assignment(first_pane_id), self.assignment(second_pane_id)
        if not first or not second:
            return CanvasOperationResult.failure(
                canvas_issue(
                    CanvasIssueCode.PRESENTATION_ASSIGNMENT_REJECTED,
                    "Both Canvas panes must have presentations before swapping.",
                    CanvasIssueCategory.STALE_INPUT,
                    **self._diagnostic_context(
                        "swap_presentations",
                        first_pane_id=str(first_pane_id or ""),
                        second_pane_id=str(second_pane_id or ""),
                    ),
                )
            )
        try:
            with CanvasWorkspaceTransaction(
                workspace=self._workspace,
                presentation_controller=self,
                operation="swap_canvas_presentations",
            ) as transaction:
                transaction.assign(first_pane_id, second)
                transaction.assign(second_pane_id, first)
                transaction.commit()
        except CanvasWorkspaceMutationRejected as exc:
            return CanvasOperationResult.failure(exc.issue)
        except CanvasWorkspaceRollbackError as exc:
            return CanvasOperationResult.failure(
                CanvasIssue(
                    "canvas_presentation_swap_rollback_failed",
                    str(exc) or "Canvas presentation swap rollback was incomplete.",
                    CanvasIssueCategory.INVARIANT_VIOLATION,
                    self._diagnostic_context("swap_presentations"),
                )
            )
        except CanvasOperationFailure as exc:
            return CanvasOperationResult.failure(exc.issue)
        except Exception as exc:
            logger.exception(
                "Canvas presentation swap failed: first_pane=%s second_pane=%s",
                first_pane_id,
                second_pane_id,
            )
            return CanvasOperationResult.failure(
                CanvasIssue(
                    "canvas_presentation_swap_failed",
                    str(exc) or "Canvas presentations could not be swapped.",
                    CanvasIssueCategory.RECOVERABLE_RUNTIME,
                    self._diagnostic_context("swap_presentations"),
                )
            )
        return CanvasOperationResult.success((second, first))

    def restore_descriptor(
        self, spec: CanvasPresentationSpec
    ) -> CanvasPresentationSpec:
        """Restore a complete pixel-free descriptor, then register it once."""
        source = getattr(self._canvas_controller, "image_source", None)
        restored = restore_descriptor(
            spec,
            source_ref=str(getattr(source, "source_ref", "") or ""),
            source_revision=int(getattr(self._canvas_controller, "source_revision", 0)),
            context_revision=int(
                getattr(self._canvas_controller, "context_revision", 0)
            ),
            material_record=self._material_store.record(spec.artifact_ref),
            load_project_material=self._load_project_artifact_material,
        )
        logger.info(
            "Canvas presentation descriptor restored: presentation=%s kind=%s status=%s issues=%s",
            restored.presentation_id,
            restored.kind.value,
            restored.status.value,
            tuple(issue.code for issue in restored.issues),
        )
        return self.register(restored)

    def reset_to_source(self) -> CanvasOperationResult[bool]:
        """Result-based Reset command for UI and automation boundaries."""

        try:
            self._reset_to_source()
        except CanvasWorkspaceMutationRejected as exc:
            issue = CanvasIssue(
                exc.code,
                str(exc),
                CanvasIssueCategory.USER_REJECTION,
                {
                    **self._diagnostic_context("reset_to_source"),
                    **exc.context,
                },
            )
            logger.warning(
                "Canvas reset rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        except CanvasWorkspaceRollbackError as exc:
            issue = CanvasIssue(
                "canvas_reset_rollback_failed",
                str(exc) or "Canvas reset rollback was incomplete.",
                CanvasIssueCategory.INVARIANT_VIOLATION,
                self._diagnostic_context("reset_to_source"),
            )
            logger.exception("Canvas reset failed: code=%s", issue.code)
            return CanvasOperationResult.failure(issue)
        except CanvasOperationFailure as exc:
            logger.error(
                "Canvas reset failed: code=%s context=%s",
                exc.issue.code,
                dict(exc.issue.context),
            )
            return CanvasOperationResult.failure(exc.issue)
        except Exception as exc:
            issue = CanvasIssue(
                "canvas_reset_commit_failed",
                str(exc) or "Canvas reset could not be committed.",
                CanvasIssueCategory.RECOVERABLE_RUNTIME,
                self._diagnostic_context("reset_to_source"),
            )
            logger.exception("Canvas reset failed: code=%s", issue.code)
            return CanvasOperationResult.failure(issue)
        return CanvasOperationResult.success(True)

    try_reset_to_source = reset_to_source

    def _reset_to_source(self) -> None:
        session = self._interaction_session
        if (
            session is not None
            and getattr(session, "gesture_owner_pane_id", None)
            and not session.cancel_active_gesture(reason="canvas_reset_to_source")
        ):
            logger.warning(
                "Canvas reset rejected: reason=gesture_finalize_failed pane=%s",
                session.gesture_owner_pane_id,
            )
            raise CanvasWorkspaceMutationRejected(
                "Canvas reset requires the active gesture to finish first.",
                code=CanvasIssueCode.GESTURE_FINALIZE_REJECTED,
                context={"pane_id": str(session.gesture_owner_pane_id)},
            )
        with CanvasWorkspaceTransaction(
            workspace=self._workspace,
            presentation_controller=self,
            operation="reset_canvas_to_source",
        ) as transaction:
            primary_id = self._workspace.PRIMARY_PANE_ID
            # Source must be assigned first: a stale/unavailable primary frame
            # is deliberately blocked by the activation guard, while Reset
            # itself is the recovery action that makes it compatible.
            transaction.assign(primary_id, self.SOURCE_PRESENTATION_ID)
            transaction.activate(primary_id)
            transaction.retain_panes((primary_id,))
            transaction.set_layout("single")
            transaction.commit()

    def create_pair_composite(
        self,
        first_id: str,
        second_id: str,
        *,
        mode="wipe",
        amount=0.5,
        label="Comparison",
    ) -> CanvasPresentationSpec:
        presentation_id = f"pair-{uuid.uuid4().hex}"
        spec = self._new_spec(
            presentation_id,
            CanvasPresentationKind.PAIR_COMPOSITE,
            label,
            display_options={
                "presentation_ids": [first_id, second_id],
                "mode": mode,
                "amount": amount,
            },
            upstream_presentation_ids=(first_id, second_id),
        )
        return self.register(spec)

    def export_safe_descriptors(self) -> list[dict]:
        return [
            export_descriptor(spec, self._material_store.record(spec.artifact_ref))
            for spec in self._state_store.specs()
            if spec.presentation_id != self.SOURCE_PRESENTATION_ID
        ]

    def _diagnostic_context(
        self,
        operation: str,
        **context,
    ) -> dict[str, object]:
        source = getattr(self._canvas_controller, "image_source", None)
        return {
            "operation": str(operation),
            "source_ref": str(getattr(source, "source_ref", "") or ""),
            "source_revision": int(
                getattr(self._canvas_controller, "source_revision", 0) or 0
            ),
            "context_revision": int(
                getattr(self._canvas_controller, "context_revision", 0) or 0
            ),
            "request_revision": int(self._request_revision),
            **context,
        }

    def diagnostic_context(
        self,
        operation: str,
        **context,
    ) -> dict[str, object]:
        """Public identity/revision context for command-boundary diagnostics."""

        return self._diagnostic_context(operation, **context)

    def _new_spec(self, presentation_id, kind, label, **kwargs):
        source = getattr(self._canvas_controller, "image_source", None)
        return CanvasPresentationSpec(
            presentation_id=presentation_id,
            kind=kind,
            label=label,
            canonical_source_ref=str(getattr(source, "source_ref", "") or ""),
            source_revision=int(getattr(self._canvas_controller, "source_revision", 0)),
            context_revision=int(
                getattr(self._canvas_controller, "context_revision", 0)
            ),
            frame_ref=str(getattr(source, "frame_ref", "") or ""),
            **kwargs,
        )

    def _install_source_spec(self) -> None:
        source_spec = self._new_spec(
            self.SOURCE_PRESENTATION_ID,
            CanvasPresentationKind.SOURCE,
            "Source",
        )
        if self._state_store.spec(self.SOURCE_PRESENTATION_ID) is None:
            self._state_store.register(source_spec)
        else:
            self._state_store.update(source_spec)

    def _resolve_and_publish(self, presentation_id: str) -> CanvasPresentationFrame:
        evaluation = self._graph_evaluator.evaluate(
            presentation_id,
            specs=self._state_store.spec_mapping(),
            request_revision=self._request_revision,
        )

        # Commit every computed frame before any pane or signal can observe the
        # graph. This is the presentation graph's only UI publication boundary.
        for entry in evaluation.cache_entries:
            if not self._cache.put(entry.request, entry.spec, entry.frame):
                logger.warning(
                    "Canvas presentation frame was not retained by cache: "
                    "presentation=%s request_revision=%s",
                    entry.spec.presentation_id,
                    entry.request.request_revision,
                )
        self._request_revision = evaluation.request_revision
        for resolved_id in evaluation.order:
            self._frames[resolved_id] = evaluation.frames[resolved_id]

        for resolved_id in evaluation.order:
            frame = evaluation.frames[resolved_id]
            for pane_id, assigned in tuple(self._state_store.assignments().items()):
                if assigned != resolved_id:
                    continue
                pane = self._workspace.pane(pane_id)
                if pane is not None:
                    self._apply_to_pane(pane, frame)
            self.frame_changed.emit(resolved_id, frame)
        return evaluation.target_frame

    def _apply_to_pane(self, pane, frame) -> None:
        status = project_frame_to_pane(
            pane,
            frame,
            projection_hub=getattr(self._canvas_controller, "projection_hub", None),
        )
        self.pane_status_changed.emit(pane.pane_id, status)

    def _on_pane_added(self, pane) -> None:
        self._state_store.assign(pane.pane_id, self.SOURCE_PRESENTATION_ID)
        selected = getattr(pane, "presentation_selected", None)
        if selected is not None:
            selected.connect(
                lambda presentation_id, pane_id=pane.pane_id: self.assign(
                    pane_id, presentation_id
                )
            )
        self._refresh_pane_choices()
        self.assign(pane.pane_id, self.SOURCE_PRESENTATION_ID)

    def _on_pane_removed(self, pane_id: str) -> None:
        self._state_store.remove_assignment(pane_id)

    def _on_source_changed(self, _source) -> None:
        previous_source = self._state_store.require_spec(self.SOURCE_PRESENTATION_ID)
        old_revision = previous_source.source_revision
        previous_source_ref = previous_source.canonical_source_ref
        self._cache.clear_source(old_revision)
        removed_materials = self._material_store.clear_source(old_revision)
        self._install_source_spec()
        current_source = self._state_store.require_spec(self.SOURCE_PRESENTATION_ID)
        initial_source_binding = bool(
            not previous_source_ref and current_source.canonical_source_ref
        )
        logger.info(
            "Canvas canonical source changed: previous_ref=%s current_ref=%s "
            "previous_revision=%s current_revision=%s initial_binding=%s",
            previous_source_ref,
            current_source.canonical_source_ref,
            old_revision,
            current_source.source_revision,
            initial_source_binding,
        )
        if removed_materials:
            logger.info(
                "Canvas runtime materials released after source change: "
                "source_revision=%s count=%s",
                old_revision,
                removed_materials,
            )
        for spec in self._state_store.specs():
            presentation_id = spec.presentation_id
            if presentation_id == self.SOURCE_PRESENTATION_ID:
                continue
            updated = descriptor_after_source_change(
                spec,
                current_source,
                initial_binding=initial_source_binding,
            )
            if updated is not spec:
                self._state_store.update(updated)
            self._cache.clear_presentation(presentation_id)
            self.presentation_updated.emit(updated)
            logger.info(
                "Canvas presentation after source change: presentation=%s kind=%s status=%s issues=%s",
                presentation_id,
                updated.kind.value,
                updated.status.value,
                tuple(issue.code for issue in updated.issues),
            )
        self._refresh_pane_choices()
        for presentation_id in set(self._state_store.assignments().values()):
            self._resolve_and_publish(presentation_id)

    def _refresh_pane_choices(self) -> None:
        choices = tuple(
            (spec.presentation_id, spec.label) for spec in self._state_store.specs()
        )
        for pane in self._workspace.panes():
            setter = getattr(pane, "set_presentation_choices", None)
            if callable(setter):
                setter(choices, self.assignment(pane.pane_id))

    def _resolve_registered_artifact(self, spec):
        return self._material_store.material(spec.artifact_ref)

    def _load_project_artifact_material(self, spec):
        loader = self._project_artifact_loader
        if loader is None:
            return None, ""
        operation = getattr(loader, "load_canvas_material", None)
        if not callable(operation):
            operation = loader if callable(loader) else None
        if not callable(operation):
            return None, "loader capability is unavailable"
        try:
            material = operation(spec)
        except Exception as exc:
            logger.exception(
                "Canvas project artifact load failed: presentation=%s "
                "artifact_ref=%s",
                spec.presentation_id,
                spec.artifact_ref,
            )
            return None, str(exc) or type(exc).__name__
        if material is None:
            return None, ""
        if not isinstance(material, CanvasArtifactMaterial):
            return None, (
                "loader returned unsupported payload " f"{type(material).__name__}"
            )
        self._material_store.register(
            spec.artifact_ref,
            material,
            retention=CanvasMaterialRetention.PROJECT_ARTIFACT,
            owner="project_artifact_loader",
        )
        logger.info(
            "Canvas project artifact loaded: presentation=%s artifact_ref=%s "
            "material_revision=%s",
            spec.presentation_id,
            spec.artifact_ref,
            material.material_revision,
        )
        return self._material_store.record(spec.artifact_ref), ""

    def _with_inferred_dependencies(
        self, spec: CanvasPresentationSpec
    ) -> CanvasPresentationSpec:
        if spec.upstream_presentation_ids:
            return spec
        if spec.kind is CanvasPresentationKind.PAIR_COMPOSITE:
            ids = tuple(
                str(item) for item in spec.display_options.get("presentation_ids", ())
            )
            return replace(spec, upstream_presentation_ids=ids)
        return spec

    def _validate_dependencies(self, spec: CanvasPresentationSpec) -> None:
        for upstream_id in spec.upstream_presentation_ids:
            if self._state_store.spec(upstream_id) is None:
                raise ValueError(f"Missing upstream presentation: {upstream_id}")
        graph = dict(self._upstream_by_presentation)
        graph[spec.presentation_id] = tuple(spec.upstream_presentation_ids)
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(presentation_id: str) -> None:
            if presentation_id in visiting:
                raise ValueError("Canvas presentation dependency cycle detected")
            if presentation_id in visited:
                return
            visiting.add(presentation_id)
            for upstream_id in graph.get(presentation_id, ()):
                visit(upstream_id)
            visiting.remove(presentation_id)
            visited.add(presentation_id)

        visit(spec.presentation_id)

    def _index_dependencies(self, spec: CanvasPresentationSpec) -> None:
        upstream = tuple(spec.upstream_presentation_ids)
        self._upstream_by_presentation[spec.presentation_id] = upstream
        for upstream_id in upstream:
            self._downstream_by_presentation.setdefault(upstream_id, set()).add(
                spec.presentation_id
            )

    def _unindex_dependencies(self, presentation_id: str) -> None:
        for upstream_id in self._upstream_by_presentation.pop(presentation_id, ()):
            downstream = self._downstream_by_presentation.get(upstream_id)
            if downstream is not None:
                downstream.discard(presentation_id)
                if not downstream:
                    self._downstream_by_presentation.pop(upstream_id, None)

    def _mark_downstream_stale(self, presentation_id: str) -> None:
        issue = CanvasPresentationIssue(
            code="upstream_material_changed",
            message=f"Upstream presentation changed: {presentation_id}",
            severity="warning",
        )
        queue = list(self.dependents(presentation_id))
        seen: set[str] = set()
        while queue:
            dependent_id = queue.pop(0)
            spec = self._state_store.spec(dependent_id)
            if dependent_id in seen or spec is None:
                continue
            seen.add(dependent_id)
            self._state_store.update(
                replace(
                    spec,
                    status=CanvasPresentationStatus.STALE,
                    issues=(issue,),
                )
            )
            self._cache.clear_presentation(dependent_id)
            self._resolve_and_publish(dependent_id)
            queue.extend(self.dependents(dependent_id))

    def _mark_dependents_unavailable(
        self, dependent_ids, *, code: str, message: str
    ) -> None:
        issue = CanvasPresentationIssue(code=code, message=message)
        queue = list(dependent_ids)
        seen: set[str] = set()
        while queue:
            dependent_id = queue.pop(0)
            spec = self._state_store.spec(dependent_id)
            if dependent_id in seen or spec is None:
                continue
            seen.add(dependent_id)
            self._state_store.update(
                replace(
                    spec,
                    status=CanvasPresentationStatus.UNAVAILABLE,
                    issues=(issue,),
                )
            )
            self._cache.clear_presentation(dependent_id)
            self._resolve_and_publish(dependent_id)
            queue.extend(self.dependents(dependent_id))
