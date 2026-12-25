"""Application controller for the immutable point-prompt candidate flow."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import importlib.util
import json
import logging
from typing import Any, Mapping

import cv2
import numpy as np

from runtime.qt_jobs import JobResult, JobStatus
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
from screen_selector.cv.methods.core.param_normalization import (
    normalize_params_against_schema,
)
from screen_selector.cv.methods.core.params_store import load_method_params
from screen_selector.cv.methods.core.registry import get_all_methods, get_method
from screen_selector.cv.methods.core.types import CVDataKind, is_problem_status
from screen_selector.cv.mode_markup import (
    ModeMarkupRefPackage,
    ModeMarkupReviewDecision,
    make_mode_markup_ref,
)
from screen_selector.cv.mode_markup_store import mode_markup_store_for_panel
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.point_prompt_contracts import (
    POINT_PROMPT_AUTO_HEURISTIC_VERSION,
    PointPromptApplyRequestPort,
    PointPromptCandidate,
    PointPromptCandidateRequest,
    PointPromptControllerError,
    PointPromptInputBudget,
    PointPromptIssue,
    PointPromptIssueCode,
    PointPromptPolicyAction,
    PointPromptProviderReadiness,
    PointPromptUIAdapterPort,
    canonical_point_prompt_json,
    evaluate_point_prompt_policy,
    is_exact_point_prompt_snapshot,
)
from screen_selector.cv.point_prompt_settings import (
    PointPromptScope,
    point_prompt_settings_for_panel,
)
from screen_selector.cv.region_correction import (
    RegionCorrectionArtifactV1,
    RegionCorrectionBudget,
    RegionCorrectionError,
    RegionCorrectionIssueCode,
    RegionCorrectionOperation,
    RegionCorrectionSession,
    RegionVectorizationPlan,
    vectorize_binary_region,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.selector.application.canvas.interaction.session import (CanvasGestureKind)
from screen_selector.selector.application.selector_mode import selector_mode_profile


logger = logging.getLogger(__name__)


def point_prompt_provider_readiness(
    method: Any,
    *,
    panel: Any,
) -> PointPromptProviderReadiness:
    """Resolve provider readiness before the immutable request is submitted."""

    if method is None:
        return PointPromptProviderReadiness(
            False,
            "provider_missing",
            "The selected point-prompt provider is not registered.",
        )
    backend_name = str(getattr(method, "backend_name", "") or "").strip()
    if not backend_name:
        return PointPromptProviderReadiness(True)
    dependencies = {
        "mobile_sam": ("torch", "mobile_sam"),
        "fast_sam": ("torch", "ultralytics"),
        "efficient_sam": ("torch",),
    }.get(backend_name)
    if dependencies is None:
        return PointPromptProviderReadiness(
            False,
            "sam_backend_unknown",
            f"Unknown SAM point-prompt backend: {backend_name}.",
        )
    missing = tuple(
        package
        for package in dependencies
        if importlib.util.find_spec(package) is None
    )
    if missing:
        return PointPromptProviderReadiness(
            False,
            "sam_dependency_missing",
            "SAM runtime dependencies are missing: " + ", ".join(missing) + ".",
            "Open CV runtime dependencies and repair ml.runtime.",
        )
    from vision.model_settings_access import load_sam_runtime_settings

    manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if manager is None:
        return PointPromptProviderReadiness(
            False,
            "sam_settings_backend_missing",
            "SAM readiness requires the CV settings backend.",
        )
    try:
        settings = load_sam_runtime_settings(
            manager,
            context="PointPromptProviderReadiness",
            report_missing_backend=False,
        )
        checkpoint = settings.checkpoint_path_for_backend(backend_name)
    except (RuntimeError, TypeError, ValueError) as exc:
        return PointPromptProviderReadiness(
            False,
            "sam_settings_invalid",
            str(exc),
            "Open CV model settings and repair the SAM configuration.",
        )
    if checkpoint is None or not checkpoint.expanduser().is_file():
        return PointPromptProviderReadiness(
            False,
            "sam_checkpoint_missing",
            f"SAM checkpoint is not provisioned for {backend_name}.",
            "Provision the checkpoint from the CV Models tab.",
        )
    return PointPromptProviderReadiness(True)


class PointPromptCandidateController:
    """Own provider/review state; delegate Qt events and rendering to one adapter."""

    _AUTO_PREFERENCE = (
        "Point-Region-Grow",
        "SAM-Mobile",
        "SAM-Fast",
        "SAM-Efficient",
    )

    def __init__(
        self,
        panel: Any,
        *,
        ui_adapter: PointPromptUIAdapterPort,
        apply_request_capture: PointPromptApplyRequestPort,
        input_budget: PointPromptInputBudget | None = None,
    ) -> None:
        if not all(
            callable(getattr(ui_adapter, name, None))
            for name in (
                "set_status",
                "render_rgb_preview",
                "render_image_preview",
                "refresh_correction_ui",
            )
        ):
            raise TypeError("Point-prompt controller requires a complete UI adapter.")
        if not callable(apply_request_capture):
            raise TypeError(
                "Point-prompt controller requires an apply-request capture port."
            )
        self.panel = panel
        self._ui_adapter = ui_adapter
        self._apply_request_capture = apply_request_capture
        self.input_budget = input_budget or PointPromptInputBudget()
        self.current_candidate: PointPromptCandidate | None = None
        self.correction_session: RegionCorrectionSession | None = None
        self.vectorization_plan: RegionVectorizationPlan | None = None
        self.published_correction: RegionCorrectionArtifactV1 | None = None
        self.published_review_decision: ModeMarkupReviewDecision | None = None
        self.last_issue: PointPromptIssue | None = None
        self._pending_request: PointPromptCandidateRequest | None = None
        self._lease_pane_id = ""
        self._review_reader_lease = None
        self._review_store = None
        self._review_source_id = ""
        self._review_markup_ref = ""
        self._review_candidate_id = ""
        self._vector_source_id = ""
        self._vector_markup_ref = ""
        self._applied_vector_candidate_ids: tuple[str, ...] = ()

    @property
    def armed(self) -> bool:
        try:
            return bool(point_prompt_settings_for_panel(self.panel).enabled)
        except (RuntimeError, TypeError, ValueError):
            return False

    def mode_review_action_allowed(
        self,
        action: PointPromptPolicyAction | str,
    ) -> bool:
        try:
            self._current_mode_catalog()
            self._enforce_current_candidate_policy(PointPromptPolicyAction(action))
            return True
        except (PointPromptControllerError, RuntimeError, TypeError, ValueError):
            return False

    def handle_canvas_click(self, pos_x: int, pos_y: int) -> bool:
        if not self.armed:
            return False
        if self.correction_session is not None:
            self._set_status(
                "Finish or cancel the active point-prompt correction first."
            )
            return True
        self.last_issue = None
        if not self._acquire_canvas_lease():
            self._reject(
                PointPromptIssueCode.GESTURE_LEASE_UNAVAILABLE,
                "Point-prompt gesture could not acquire the active Canvas pane.",
            )
            return True
        try:
            settings = point_prompt_settings_for_panel(self.panel)
            snapshot = self._capture_input(settings.scope)
            if snapshot is None:
                self._reject(
                    PointPromptIssueCode.INPUT_UNAVAILABLE,
                    "The selected point-prompt scope has no exact image input.",
                )
                self._release_canvas_lease()
                return True
            local_point = self._local_point(snapshot, pos_x, pos_y)
            self._validate_input_budget(snapshot)
            app_mode = cv_app_mode_for_panel(
                self.panel,
                context="PointPromptCandidateController",
            )
            method, auto_decision, readiness = self._resolve_method(
                app_mode,
                requested=settings.method_id,
                automatic=settings.auto_method,
            )
            descriptor = method.get_descriptor() if method is not None else None
            profile = selector_mode_profile(app_mode.value)
            exact_source = is_exact_point_prompt_snapshot(snapshot)
            policy = evaluate_point_prompt_policy(
                profile=profile,
                action=PointPromptPolicyAction.CANDIDATE,
                provider_available=method is not None,
                provider_ready=readiness.ready,
                provider_supports_point=bool(
                    descriptor is not None and descriptor.supports_point_prompt
                ),
                provider_outputs=(
                    descriptor.output_kinds() if descriptor is not None else ()
                ),
                exact_source=exact_source,
            )
            if not policy.allowed:
                assert policy.issue is not None
                issue = policy.issue
                if (
                    issue.code is PointPromptIssueCode.PROVIDER_NOT_READY
                    and readiness.message
                ):
                    issue = PointPromptIssue(
                        PointPromptIssueCode.PROVIDER_NOT_READY,
                        readiness.message,
                        readiness.repair_action,
                    )
                self._reject_issue(issue)
                self._release_canvas_lease()
                return True
            assert method is not None
            params = self._capture_provider_params(method, app_mode=app_mode)
            params_revision = hashlib.sha256(
                canonical_point_prompt_json(params).encode("utf-8")
            ).hexdigest()
            input_token = self._input_token(snapshot)
            candidate_request = PointPromptCandidateRequest(
                scope=settings.scope,
                canvas_point=(float(pos_x), float(pos_y)),
                local_point=local_point,
                method_id=method.name,
                params_revision=params_revision,
                input_token=input_token,
                input_rect=snapshot.rect,
                auto_decision=auto_decision,
            )
            worker_request = self._apply_request_capture(
                self.panel,
                input_snapshot=snapshot,
                mode=method.name,
                ui_mode="point_prompt",
                pipeline_runtime="",
                force_save=False,
                is_full_image=settings.scope is PointPromptScope.FULL_SOURCE,
                show_warning_dialogs=False,
                execution_mode="point_prompt",
                point_prompt=local_point,
                point_prompt_request=candidate_request.to_dict(),
                params_override=params,
            )
            jobs = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
            if jobs is None or not jobs.submit(
                worker_request,
                lambda result, request=candidate_request: self._on_finished(
                    request,
                    result,
                ),
            ):
                self._reject(
                    PointPromptIssueCode.JOB_BUSY,
                    "Another CV request currently owns the execution lane.",
                )
                self._release_canvas_lease()
                return True
            self._pending_request = candidate_request
            self._set_status("Point-prompt candidate is running…")
        except PointPromptControllerError as exc:
            self._reject_issue(exc.issue)
            self._release_canvas_lease()
        except (RuntimeError, TypeError, ValueError) as exc:
            logger.exception("Point-prompt request capture failed")
            self._reject(PointPromptIssueCode.EXECUTION_FAILED, str(exc))
            self._release_canvas_lease()
        return True

    def begin_correction(
        self,
        *,
        pane_id: str,
        mode_revision: str,
        budget: RegionCorrectionBudget | None = None,
        review_store: Any | None = None,
        source_id: str = "",
    ) -> RegionCorrectionSession:
        candidate = self.current_candidate
        if candidate is None:
            raise RuntimeError("Point-prompt correction requires a current candidate.")
        self._enforce_current_candidate_policy(PointPromptPolicyAction.CORRECTION)
        mask = cv2.imdecode(
            np.frombuffer(candidate.mask_png, dtype=np.uint8),
            cv2.IMREAD_GRAYSCALE,
        )
        if (review_store is None) != (not bool(str(source_id or "").strip())):
            raise ValueError(
                "Correction review_store and source_id must be provided together."
            )
        lease = None
        if review_store is not None:
            lease = review_store.acquire_review_reader_lease(source_id=source_id)
        try:
            self.correction_session = RegionCorrectionSession(
                mask,
                base_candidate_digest=candidate.candidate_digest,
                source_token=candidate.request.input_token,
                pane_id=pane_id,
                mode_revision=mode_revision,
                budget=budget,
            )
        except Exception:
            if lease is not None:
                lease.release()
            raise
        self._release_review_reader_lease()
        self._review_reader_lease = lease
        return self.correction_session

    def cancel_correction(self) -> PointPromptCandidate:
        if self.correction_session is None or self.current_candidate is None:
            raise RuntimeError("No point-prompt correction session is active.")
        self.correction_session.cancel()
        self.correction_session = None
        self.vectorization_plan = None
        self.published_correction = None
        self.published_review_decision = None
        self._review_store = None
        self._review_source_id = ""
        self._review_markup_ref = ""
        self._review_candidate_id = ""
        self._vector_source_id = ""
        self._vector_markup_ref = ""
        self._applied_vector_candidate_ids = ()
        self._release_review_reader_lease()
        mask = cv2.imdecode(
            np.frombuffer(self.current_candidate.mask_png, dtype=np.uint8),
            cv2.IMREAD_GRAYSCALE,
        )
        self._render_mask_preview(mask)
        self._set_status("Point-prompt correction cancelled; candidate restored.")
        self._refresh_correction_ui()
        return self.current_candidate

    def vectorize_correction(
        self,
        *,
        pane_id: str,
        mode_revision: str,
        source_token: Mapping[str, Any],
        origin: tuple[float, float] | None = None,
        source_size: tuple[int, int] | None = None,
        source_revision: str = "",
        simplify_epsilon: float = 1.0,
    ) -> RegionVectorizationPlan:
        session = self.correction_session
        candidate = self.current_candidate
        if session is None or candidate is None:
            raise RuntimeError("No point-prompt correction session is active.")
        self._enforce_current_candidate_policy(PointPromptPolicyAction.VECTOR_APPLY)
        session.ensure_current(
            pane_id=pane_id,
            mode_revision=mode_revision,
            source_token=source_token,
        )
        resolved_origin = origin or (
            candidate.request.input_rect[0],
            candidate.request.input_rect[1],
        )
        return vectorize_binary_region(
            session.snapshot(),
            origin=resolved_origin,
            source_size=source_size,
            source_revision=source_revision,
            simplify_epsilon=simplify_epsilon,
            max_points=session.budget.max_vector_points,
        )

    def publish_correction(
        self,
        *,
        review_store: Any,
        decision: Any,
        corrected_artifact_ref: str,
        pane_id: str,
        mode_revision: str,
        source_token: Mapping[str, Any],
    ) -> tuple[Any, RegionCorrectionArtifactV1]:
        """Atomically publish the mask artifact with its existing review decision."""

        session = self.correction_session
        if session is None:
            raise RuntimeError("No point-prompt correction session is active.")
        session.ensure_current(
            pane_id=pane_id,
            mode_revision=mode_revision,
            source_token=source_token,
        )
        artifact, encoded = session.build_artifact(
            corrected_artifact_ref=corrected_artifact_ref,
        )
        updated = replace(decision, region_correction=artifact)
        published = review_store.publish_corrected_review_decision(updated, encoded)
        self.correction_session = None
        self._release_review_reader_lease()
        return published, artifact

    def persist_vectorization(
        self,
        *,
        review_store: Any,
        plan: RegionVectorizationPlan,
        source_id: str,
        correction: RegionCorrectionArtifactV1,
    ) -> Any:
        """Persist reviewed Geometry V1 components through the mode owner."""

        self._enforce_current_candidate_policy(
            PointPromptPolicyAction.VECTOR_APPLY
        )
        persist = getattr(review_store, "persist_region_vectorization", None)
        if not callable(persist):
            raise TypeError(
                "Point-prompt vectorization requires a mode review repository."
            )
        return persist(
            plan,
            source_id=source_id,
            correction=correction,
        )

    def begin_mode_review_correction(
        self,
        *,
        budget: RegionCorrectionBudget | None = None,
    ) -> RegionCorrectionSession:
        """Open the existing mode-review owner for the current candidate."""

        candidate = self.current_candidate
        if candidate is None:
            raise RuntimeError("Point-prompt correction requires a current candidate.")
        pane_id, mode_revision, _source_token, _roi_token = (
            self._current_candidate_context()
        )
        catalog = self._current_mode_catalog()
        store = mode_markup_store_for_panel(
            self.panel,
            type_catalog_id=catalog,
        )
        source_id = f"point_prompt_{candidate.request.request_id}"
        candidate_id = f"{catalog}:point_prompt:{candidate.candidate_digest}"
        package = ModeMarkupRefPackage(
            source_id=source_id,
            type_catalog_id=catalog,
            refs=(
                make_mode_markup_ref(
                    source_id=source_id,
                    catalog_id=catalog,
                    type_value="REGION",
                    markup_candidate_id=candidate_id,
                    evidence_kind="point_prompt_mask",
                    evidence_id=candidate.candidate_digest,
                    properties={
                        "candidate_digest": candidate.candidate_digest,
                        "mask_sha256": candidate.mask_sha256,
                        "mask_size": [candidate.width, candidate.height],
                        "method_id": candidate.request.method_id,
                        "params_revision": candidate.request.params_revision,
                        "point_prompt_request": candidate.request.to_dict(),
                    },
                ),
            ),
        )
        stored = store.persist_markup_refs(package)
        session = self.begin_correction(
            pane_id=pane_id,
            mode_revision=mode_revision,
            budget=budget,
            review_store=store,
            source_id=source_id,
        )
        self._review_store = store
        self._review_source_id = source_id
        self._review_markup_ref = stored.markup_refs_ref
        self._review_candidate_id = candidate_id
        self.vectorization_plan = None
        self.published_correction = None
        self.published_review_decision = None
        self._vector_source_id = ""
        self._vector_markup_ref = ""
        self._applied_vector_candidate_ids = ()
        self._publish_mode_workspace_state(package, stored.markup_refs_ref)
        self._render_correction_preview()
        self._set_status("Point-prompt correction is active; edits are transient.")
        self._refresh_correction_ui()
        return session

    def apply_correction_brush(
        self,
        points: tuple[tuple[float, float], ...] | list[tuple[float, float]],
        *,
        radius: int,
        operation: RegionCorrectionOperation | str,
    ) -> bool:
        session = self._require_current_correction()
        changed = session.apply_brush(
            points,
            radius=radius,
            operation=operation,
        )
        return self._after_correction_edit(changed)

    def remove_correction_islands(self, *, max_pixels: int) -> bool:
        return self._after_correction_edit(
            self._require_current_correction().remove_islands(max_pixels=max_pixels)
        )

    def fill_correction_holes(self) -> bool:
        return self._after_correction_edit(
            self._require_current_correction().fill_holes()
        )

    def enforce_correction_min_component(self, *, min_pixels: int) -> bool:
        return self._after_correction_edit(
            self._require_current_correction().enforce_min_component(
                min_pixels=min_pixels
            )
        )

    def simplify_correction(self, *, epsilon: float) -> bool:
        return self._after_correction_edit(
            self._require_current_correction().simplify(epsilon=epsilon)
        )

    def undo_correction(self) -> bool:
        return self._after_correction_edit(self._require_current_correction().undo())

    def redo_correction(self) -> bool:
        return self._after_correction_edit(self._require_current_correction().redo())

    def prepare_vectorization_preview(
        self,
        *,
        simplify_epsilon: float = 1.0,
    ) -> RegionVectorizationPlan:
        pane_id, mode_revision, source_token, roi_token = (
            self._current_candidate_context()
        )
        geometry = tuple(int(value) for value in roi_token.get("geometry", ()))
        if len(geometry) != 2 or min(geometry) <= 0:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.STALE_SESSION,
                "Point-prompt source geometry is unavailable for Geometry V1.",
            )
        plan = self.vectorize_correction(
            pane_id=pane_id,
            mode_revision=mode_revision,
            source_token=source_token,
            source_size=(geometry[0], geometry[1]),
            source_revision=self._geometry_source_revision(roi_token),
            simplify_epsilon=simplify_epsilon,
        )
        self.vectorization_plan = plan
        self._render_vectorization_preview(plan)
        self._set_status(
            f"Geometry V1 preview ready: {len(plan.candidates)} component(s)."
        )
        self._refresh_correction_ui()
        return plan

    def publish_mode_review_correction(
        self,
    ) -> tuple[ModeMarkupReviewDecision, RegionCorrectionArtifactV1, Any]:
        session = self.correction_session
        plan = self.vectorization_plan
        store = self._review_store
        if session is None or plan is None or store is None:
            raise RuntimeError(
                "Correction publish requires an active Geometry V1 preview."
            )
        self._enforce_current_candidate_policy(PointPromptPolicyAction.CORRECTION)
        pane_id, mode_revision, source_token, _roi_token = (
            self._current_candidate_context()
        )
        review_session_id = session.session_id
        decision = ModeMarkupReviewDecision(
            decision_id=f"point_prompt_correction_{review_session_id}",
            source_id=self._review_source_id,
            artifact_ref=self._review_markup_ref,
            markup_candidate_id=self._review_candidate_id,
            type_catalog_id=store.type_catalog_id,
            type_id="REGION",
            decision="accepted",
            metadata={
                "point_prompt_candidate_digest": (
                    self.current_candidate.candidate_digest
                    if self.current_candidate is not None
                    else ""
                ),
                "vectorization_preview": plan.preview(),
            },
        )
        published, artifact = self.publish_correction(
            review_store=store,
            decision=decision,
            corrected_artifact_ref=(
                f"review/artifacts/point_prompt_{review_session_id}.png"
            ),
            pane_id=pane_id,
            mode_revision=mode_revision,
            source_token=source_token,
        )
        vector_source_id = f"{self._review_source_id}_vectors_{review_session_id}"
        stored = self.persist_vectorization(
            review_store=store,
            plan=plan,
            source_id=vector_source_id,
            correction=artifact,
        )
        vector_package = store.read_markup_refs(source_id=vector_source_id)
        self.published_review_decision = published
        self.published_correction = artifact
        self._vector_source_id = vector_source_id
        self._vector_markup_ref = stored.markup_refs_ref
        self._publish_mode_workspace_state(
            vector_package,
            stored.markup_refs_ref,
            review=published,
        )
        self._render_vectorization_preview(plan)
        self._set_status(
            "Correction and Geometry V1 candidates were published to mode review."
        )
        self._refresh_correction_ui()
        return published, artifact, stored

    def apply_selected_vector_candidates(
        self,
        markup_candidate_ids: tuple[str, ...] | list[str],
    ) -> tuple[Any, ...]:
        store = self._review_store
        if (
            store is None
            or self.published_correction is None
            or self.published_review_decision is None
            or self.vectorization_plan is None
            or not self._vector_source_id
            or not self._vector_markup_ref
        ):
            raise RuntimeError(
                "Vector candidates must be published before project apply."
            )
        self._enforce_current_candidate_policy(PointPromptPolicyAction.VECTOR_APPLY)
        self._current_candidate_context()
        selected = tuple(str(value or "").strip() for value in markup_candidate_ids)
        if not selected or any(not value for value in selected):
            raise ValueError("Select at least one Geometry V1 component to apply.")
        if len(set(selected)) != len(selected):
            raise ValueError("Selected Geometry V1 component ids must be unique.")
        if self._applied_vector_candidate_ids:
            raise RuntimeError("This correction has already been applied to the project.")
        package = store.read_markup_refs(source_id=self._vector_source_id)
        refs_by_id = {ref.markup_candidate_id: ref for ref in package.refs}
        unknown = tuple(value for value in selected if value not in refs_by_id)
        if unknown:
            raise ValueError(
                "Selected Geometry V1 components are not part of this correction: "
                + ", ".join(unknown)
            )
        decisions = tuple(
            ModeMarkupReviewDecision(
                decision_id=(
                    "point_prompt_vector_"
                    + hashlib.sha256(
                        f"{self.published_review_decision.decision_id}:{candidate_id}".encode(
                            "utf-8"
                        )
                    ).hexdigest()[:24]
                ),
                source_id=self._vector_source_id,
                artifact_ref=self._vector_markup_ref,
                markup_candidate_id=candidate_id,
                type_catalog_id=store.type_catalog_id,
                type_id="REGION",
                decision="accepted",
                edited_geometry=dict(refs_by_id[candidate_id].geometry),
                metadata={
                    "correction_decision_id": self.published_review_decision.decision_id,
                    "candidate_group_id": self.vectorization_plan.group_id,
                },
            )
            for candidate_id in selected
        )
        existing_by_id = {
            row.decision_id: row for row in store.list_review_decisions()
        }
        decisions_to_append: list[ModeMarkupReviewDecision] = []
        resolved_decisions: list[ModeMarkupReviewDecision] = []
        for decision in decisions:
            existing = existing_by_id.get(decision.decision_id)
            if existing is None:
                decisions_to_append.append(decision)
                resolved_decisions.append(decision)
                continue
            if replace(decision, created_at=existing.created_at) != existing:
                raise FileExistsError(
                    "A vector review decision id already exists with different content: "
                    f"{decision.decision_id}."
                )
            resolved_decisions.append(existing)
        if decisions_to_append:
            store.append_review_decisions(tuple(decisions_to_append))
        patches = store.build_markup_promotion_patches(
            source_id=self._vector_source_id,
            markup_candidate_ids=selected,
        )
        from screen_selector.cv.candidate_to_markup import (
            apply_candidate_to_markup_batch,
        )

        plans = apply_candidate_to_markup_batch(
            patches,
            canvas=self._canvas_controller(),
            operation_label="Point-prompt corrected region batch",
            after_apply=self._refresh_after_vector_apply,
        )
        self._applied_vector_candidate_ids = selected
        self._publish_mode_workspace_state(
            package,
            self._vector_markup_ref,
            review=resolved_decisions[-1],
        )
        setattr(
            self.panel,
            "point_prompt_vector_apply_result",
            {
                "schema_version": "cv-point-prompt-vector-apply.v1",
                "source_id": self._vector_source_id,
                "candidate_group_id": self.vectorization_plan.group_id,
                "markup_candidate_ids": list(selected),
                "target_refs": [plan.target_ref for plan in plans],
                "applied": True,
            },
        )
        self._set_status(
            f"Applied {len(plans)} corrected region component(s) in one transaction."
        )
        self._refresh_correction_ui()
        return plans

    def shutdown(self) -> None:
        jobs = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
        if self._pending_request is not None and jobs is not None:
            jobs.cancel("Point-prompt controller was closed.")
        self._pending_request = None
        self.correction_session = None
        self.vectorization_plan = None
        self._review_store = None
        self._release_review_reader_lease()
        self._release_canvas_lease()

    def _current_candidate_context(
        self,
    ) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
        candidate = self.current_candidate
        if candidate is None:
            raise RuntimeError("Point-prompt candidate is unavailable.")
        snapshot = self._capture_input(candidate.request.scope)
        if snapshot is None or not is_exact_point_prompt_snapshot(snapshot):
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.STALE_SESSION,
                "Point-prompt source is no longer an exact identity-mapped input.",
            )
        source_token = self._input_token(snapshot)
        if canonical_point_prompt_json(source_token) != canonical_point_prompt_json(
            candidate.request.input_token
        ):
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.STALE_SESSION,
                "Point-prompt correction became stale after source change.",
            )
        roi_token = dict(source_token.get("roi_input_token") or {})
        pane_id = str(roi_token.get("pane_id") or snapshot.pane_id or "").strip()
        if not pane_id:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.STALE_SESSION,
                "Point-prompt source no longer identifies an active Canvas pane.",
            )
        return pane_id, self._current_mode_revision(), source_token, roi_token

    def _require_current_correction(self) -> RegionCorrectionSession:
        session = self.correction_session
        if session is None:
            raise RuntimeError("No point-prompt correction session is active.")
        self._enforce_current_candidate_policy(PointPromptPolicyAction.CORRECTION)
        pane_id, mode_revision, source_token, _roi_token = (
            self._current_candidate_context()
        )
        session.ensure_current(
            pane_id=pane_id,
            mode_revision=mode_revision,
            source_token=source_token,
        )
        return session

    def _after_correction_edit(self, changed: bool) -> bool:
        if changed:
            self._invalidate_vector_preview()
            self._render_correction_preview()
        self._refresh_correction_ui()
        return changed

    def _invalidate_vector_preview(self) -> None:
        self.vectorization_plan = None

    def _current_mode_catalog(self) -> str:
        app_mode = cv_app_mode_for_panel(
            self.panel,
            context="PointPromptModeReview",
        )
        if app_mode is AppMode.GENERAL:
            return "general_image"
        if app_mode is AppMode.GUI_AUTOMATION:
            return "gui_automation"
        raise PointPromptControllerError(
            PointPromptIssue(
                PointPromptIssueCode.CAPABILITY_BLOCKED,
                "Point-prompt mode review is available only in General Image "
                "and GUI Automation modes with registered mask providers.",
            )
        )

    def _current_mode_revision(self) -> str:
        app_mode = cv_app_mode_for_panel(
            self.panel,
            context="PointPromptCorrectionModeRevision",
        )
        if app_mode is None:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.STALE_SESSION,
                "Point-prompt mode is no longer available.",
            )
        canvas = self._canvas_controller()
        value = getattr(canvas, "mode_revision", None)
        revision = value() if callable(value) else value
        if revision is None:
            raise RuntimeError("CanvasController mode_revision is required.")
        return f"{app_mode.value}:{int(revision)}"

    def _canvas_controller(self) -> Any:
        for candidate in (
            getattr(self.panel, "canvas_controller", None),
            getattr(self.panel, "canvas", None),
            getattr(getattr(self.panel, "mw", None), "canvas_controller", None),
            getattr(getattr(self.panel, "mw", None), "canvas", None),
            getattr(
                getattr(self.panel, "main_window", None),
                "canvas_controller",
                None,
            ),
            getattr(getattr(self.panel, "main_window", None), "canvas", None),
        ):
            if candidate is not None:
                return candidate
        raise RuntimeError("CanvasController is required for point-prompt correction.")

    @staticmethod
    def _geometry_source_revision(roi_token: Mapping[str, Any]) -> str:
        return "|".join(
            str(roi_token.get(key) or "")
            for key in (
                "canonical_source_ref",
                "source_revision",
                "presentation_id",
                "material_revision",
                "applied_pipeline_revision",
            )
        )

    def _publish_mode_workspace_state(
        self,
        package: ModeMarkupRefPackage,
        markup_refs_ref: str,
        *,
        review: ModeMarkupReviewDecision | None = None,
    ) -> None:
        store = self._review_store
        if store is None:
            return
        if package.type_catalog_id == "general_image":
            prefix = "general_image"
            from screen_selector.cv.panel.general_image_workspace import (
                refresh_general_image_cv_workspace as refresh,
            )
        elif package.type_catalog_id == "gui_automation":
            prefix = "gui_automation"
            from screen_selector.cv.panel.gui_automation_workspace import (
                refresh_gui_automation_cv_workspace as refresh,
            )
        else:
            raise ValueError("Unsupported point-prompt mode review catalog.")
        setattr(self.panel, f"{prefix}_cv_markup_refs", package.to_dict())
        setattr(self.panel, f"{prefix}_cv_markup_refs_ref", markup_refs_ref)
        setattr(
            self.panel,
            f"{prefix}_cv_review_decision",
            review.to_dict() if review is not None else None,
        )
        refresh(self.panel)

    def _refresh_after_vector_apply(self, plans: tuple[Any, ...]) -> None:
        target_ref = plans[-1].target_ref if plans else ""
        for owner in (
            self._canvas_controller(),
            getattr(self.panel, "mw", None),
            getattr(self.panel, "main_window", None),
        ):
            if owner is None:
                continue
            for name in (
                "refresh_elements_from_graph_manager",
                "refresh_element_tree",
                "refresh_save_profile_ui",
            ):
                callback = getattr(owner, name, None)
                if callable(callback):
                    try:
                        callback()
                    except TypeError:
                        callback(target_ref)

    def _render_correction_preview(self) -> None:
        if self.correction_session is not None:
            self._render_mask_preview(self.correction_session.snapshot())

    def _render_vectorization_preview(self, plan: RegionVectorizationPlan) -> None:
        if self.correction_session is None:
            return
        mask = self.correction_session.snapshot()
        rgb = np.zeros((mask.shape[0], mask.shape[1], 3), dtype=np.uint8)
        rgb[mask > 0] = (40, 130, 40)
        candidate = self.current_candidate
        origin_x = candidate.request.input_rect[0] if candidate is not None else 0.0
        origin_y = candidate.request.input_rect[1] if candidate is not None else 0.0
        for component in plan.candidates:
            points = np.asarray(
                [
                    [int(round(x - origin_x)), int(round(y - origin_y))]
                    for x, y in component.geometry.points
                ],
                dtype=np.int32,
            )
            cv2.polylines(rgb, [points], True, (255, 180, 20), 2)
        self._ui_adapter.render_rgb_preview(rgb)

    def _render_mask_preview(self, mask: np.ndarray) -> None:
        rgb = np.zeros((mask.shape[0], mask.shape[1], 3), dtype=np.uint8)
        rgb[mask > 0] = (70, 190, 90)
        self._ui_adapter.render_rgb_preview(rgb)

    def _refresh_correction_ui(self) -> None:
        self._ui_adapter.refresh_correction_ui()

    def _capture_input(self, scope: PointPromptScope) -> CVPanelInputSnapshot | None:
        input_port = getattr(getattr(self.panel, "context_ports", None), "input", None)
        if input_port is None:
            return None
        if scope is PointPromptScope.ACTIVE_ROI:
            capture = getattr(input_port, "capture_active_region_draft", None)
        elif scope is PointPromptScope.ACTIVE_OBJECT:
            capture = getattr(input_port, "capture_selected_roi", None)
        else:
            capture = getattr(input_port, "capture_full_image", None)
        return capture(self.panel) if callable(capture) else None

    def _resolve_method(
        self,
        app_mode: AppMode,
        *,
        requested: str,
        automatic: bool,
    ) -> tuple[Any | None, Mapping[str, Any], PointPromptProviderReadiness]:
        methods = tuple(get_all_methods(cv_mode=app_mode))
        point_methods = {
            method.name: method
            for method in methods
            if method.get_descriptor().supports_point_prompt
            and CVDataKind.MASK.value in method.get_descriptor().output_kinds()
        }
        readiness = {
            name: point_prompt_provider_readiness(method, panel=self.panel)
            for name, method in point_methods.items()
        }
        if automatic:
            selected = next(
                (
                    point_methods[name]
                    for name in self._AUTO_PREFERENCE
                    if name in point_methods and readiness[name].ready
                ),
                None,
            )
            if selected is None:
                selected = next(
                    (
                        point_methods[name]
                        for name in sorted(point_methods)
                        if readiness[name].ready
                    ),
                    None,
                )
            selected_readiness = point_prompt_provider_readiness(
                selected,
                panel=self.panel,
            )
            return selected, {
                "automatic": True,
                "heuristic_version": POINT_PROMPT_AUTO_HEURISTIC_VERSION,
                "considered_method_ids": sorted(point_methods),
                "readiness": {
                    name: {
                        "ready": item.ready,
                        "issue_code": item.issue_code,
                    }
                    for name, item in sorted(readiness.items())
                },
                "selected_method_id": str(getattr(selected, "name", "") or ""),
                "decision": "first_ready_mask_provider" if selected is not None else "none_ready",
            }, selected_readiness
        selected = get_method(requested, cv_mode=app_mode)
        selected_readiness = point_prompt_provider_readiness(
            selected,
            panel=self.panel,
        )
        return selected, {
            "automatic": False,
            "heuristic_version": "",
            "considered_method_ids": [str(requested or "")],
            "selected_method_id": str(requested or ""),
            "decision": "explicit",
        }, selected_readiness

    def _capture_provider_params(self, method: Any, *, app_mode) -> dict[str, Any]:
        schema = tuple(method.get_params_schema(self.panel) or ())
        defaults = dict(method.get_default_params(self.panel) or {})
        stored = load_method_params(
            self.panel,
            method.name,
            cv_mode=app_mode,
        )
        return normalize_params_against_schema(
            schema,
            {**defaults, **dict(stored or {})},
            defaults=defaults,
            include_defaults=True,
        )

    def _enforce_current_candidate_policy(
        self,
        action: PointPromptPolicyAction,
    ) -> None:
        candidate = self.current_candidate
        if candidate is None:
            raise RuntimeError("Point-prompt candidate is unavailable.")
        app_mode = cv_app_mode_for_panel(
            self.panel,
            context="PointPromptCandidatePolicy",
        )
        if app_mode is None:
            raise PointPromptControllerError(
                PointPromptIssue(
                    PointPromptIssueCode.CAPABILITY_BLOCKED,
                    "The effective CV mode is unavailable.",
                )
            )
        method = get_method(candidate.request.method_id, cv_mode=app_mode)
        readiness = point_prompt_provider_readiness(method, panel=self.panel)
        descriptor = method.get_descriptor() if method is not None else None
        roi_token = dict(candidate.request.input_token.get("roi_input_token") or {})
        exact_source = bool(
            candidate.request.input_token.get("canonical_source_ref")
            and roi_token
            and str(roi_token.get("mapping_ref") or "") == "identity"
        )
        policy = evaluate_point_prompt_policy(
            profile=selector_mode_profile(app_mode.value),
            action=action,
            provider_available=method is not None,
            provider_ready=readiness.ready,
            provider_supports_point=bool(
                descriptor is not None and descriptor.supports_point_prompt
            ),
            provider_outputs=(
                descriptor.output_kinds() if descriptor is not None else ()
            ),
            exact_source=exact_source,
        )
        if policy.allowed:
            return
        assert policy.issue is not None
        issue = policy.issue
        if (
            issue.code is PointPromptIssueCode.PROVIDER_NOT_READY
            and readiness.message
        ):
            issue = PointPromptIssue(
                PointPromptIssueCode.PROVIDER_NOT_READY,
                readiness.message,
                readiness.repair_action,
            )
        raise PointPromptControllerError(issue)

    def _local_point(
        self,
        snapshot: CVPanelInputSnapshot,
        pos_x: int,
        pos_y: int,
    ) -> tuple[float, float]:
        x, y, width, height = snapshot.rect
        local = (float(pos_x) - x, float(pos_y) - y)
        if not (0.0 <= local[0] < width and 0.0 <= local[1] < height):
            raise PointPromptControllerError(
                PointPromptIssue(
                    PointPromptIssueCode.POINT_OUTSIDE_INPUT,
                    "The point lies outside the selected prompt scope.",
                )
            )
        return local

    def _validate_input_budget(self, snapshot: CVPanelInputSnapshot) -> None:
        image = np.asarray(snapshot.image)
        height, width = image.shape[:2]
        if width > self.input_budget.max_width or height > self.input_budget.max_height:
            raise PointPromptControllerError(
                PointPromptIssue(
                    PointPromptIssueCode.INPUT_DIMENSION_BUDGET_EXCEEDED,
                    "Point-prompt input dimensions exceed the configured budget.",
                )
            )
        if image.nbytes > self.input_budget.max_decoded_bytes:
            raise PointPromptControllerError(
                PointPromptIssue(
                    PointPromptIssueCode.INPUT_BYTE_BUDGET_EXCEEDED,
                    "Point-prompt decoded input exceeds the configured byte budget.",
                )
            )

    @staticmethod
    def _input_token(snapshot: CVPanelInputSnapshot) -> dict[str, Any]:
        return {
            "canonical_source_ref": snapshot.canonical_source_ref,
            "source_revision": snapshot.source_revision,
            "context_revision": snapshot.context_revision,
            "presentation_id": snapshot.presentation_id,
            "material_revision": snapshot.material_revision,
            "applied_pipeline_revision": snapshot.applied_pipeline_revision,
            "pane_id": snapshot.pane_id,
            "rect": list(snapshot.rect),
            "roi_input_token": dict(snapshot.roi_input_token or {}),
            "scope_token": dict(snapshot.scope_token or {}),
        }

    def _on_finished(
        self,
        request: PointPromptCandidateRequest,
        result: JobResult,
    ) -> None:
        if self._pending_request is None or request.request_id != self._pending_request.request_id:
            return
        self._release_canvas_lease()
        self._pending_request = None
        if result.status is JobStatus.CANCELLED:
            latency_ms = result.cancellation_latency_ms
            if (
                latency_ms is not None
                and latency_ms > self.input_budget.max_cancellation_latency_ms
            ):
                self._reject(
                    PointPromptIssueCode.CANCELLATION_LATENCY_BUDGET_EXCEEDED,
                    "Point-prompt cancellation latency exceeded the configured "
                    f"budget: {latency_ms:.3f} ms > "
                    f"{self.input_budget.max_cancellation_latency_ms} ms.",
                )
                return
            self._reject(PointPromptIssueCode.JOB_CANCELLED, "Point-prompt execution was cancelled.")
            return
        if result.status is JobStatus.STALE:
            self._reject(
                PointPromptIssueCode.STALE_RESULT,
                "Point-prompt result was discarded because its source changed.",
            )
            return
        worker = result.value
        if result.status is not JobStatus.SUCCEEDED or not isinstance(
            worker, CVApplyWorkerResult
        ):
            self._reject(
                PointPromptIssueCode.EXECUTION_FAILED,
                str(getattr(getattr(result, "error", None), "message", "") or "Point-prompt execution failed."),
            )
            return
        metadata = json.loads(worker.request.point_prompt_request_json)
        if metadata != request.to_dict():
            self._reject(
                PointPromptIssueCode.STALE_RESULT,
                "Point-prompt worker result does not match the immutable request.",
            )
            return
        frame = worker.frame
        if is_problem_status(frame.normalized_status()) or frame.mask is None:
            issue_message = next(
                (
                    str(issue.message or "")
                    for issue in frame.normalized_issues()
                    if str(issue.message or "")
                ),
                str(frame.metrics.get("error") or "Point-prompt provider returned no candidate."),
            )
            self._reject(PointPromptIssueCode.EMPTY_RESULT, issue_message)
            return
        try:
            candidate = PointPromptCandidate.create(request, frame.mask, frame.metrics)
        except ValueError as exc:
            self._reject(PointPromptIssueCode.EMPTY_RESULT, str(exc))
            return
        self._release_review_reader_lease()
        self.current_candidate = candidate
        self.correction_session = None
        self.vectorization_plan = None
        self.published_correction = None
        self.published_review_decision = None
        self._review_store = None
        self._review_source_id = ""
        self._review_markup_ref = ""
        self._review_candidate_id = ""
        self._vector_source_id = ""
        self._vector_markup_ref = ""
        self._applied_vector_candidate_ids = ()
        setattr(self.panel, "point_prompt_candidate", candidate)
        if frame.preview_qimg is not None:
            self._ui_adapter.render_image_preview(frame.preview_qimg)
        self._set_status(
            f"Point-prompt candidate ready: {request.method_id} "
            f"({candidate.width}×{candidate.height})."
        )
        ports = getattr(self.panel, "context_ports", None)
        if ports is not None:
            ports.result.publish(worker)
        signal = getattr(self.panel, "result_ready", None)
        if signal is not None:
            signal.emit(candidate)
        self._refresh_correction_ui()

    def _acquire_canvas_lease(self) -> bool:
        session = getattr(getattr(self.panel, "mw", None), "canvas_interaction_session", None)
        if session is None:
            return False
        pane_id = str(getattr(session, "active_pane_id", "") or "")
        lease = session.acquire_gesture(pane_id, kind=CanvasGestureKind.POINT_PROMPT)
        if lease is None:
            return False
        if lease.kind is not CanvasGestureKind.POINT_PROMPT:
            if not session.promote_gesture(pane_id, CanvasGestureKind.POINT_PROMPT):
                return False
            lease = session.gesture_lease
        if lease is None or lease.kind is not CanvasGestureKind.POINT_PROMPT:
            return False
        self._lease_pane_id = pane_id
        return True

    def _release_canvas_lease(self) -> None:
        pane_id = self._lease_pane_id
        self._lease_pane_id = ""
        if not pane_id:
            return
        session = getattr(getattr(self.panel, "mw", None), "canvas_interaction_session", None)
        if session is not None:
            session.finish_gesture(pane_id, kind=CanvasGestureKind.POINT_PROMPT)

    def _release_review_reader_lease(self) -> None:
        lease = self._review_reader_lease
        self._review_reader_lease = None
        if lease is not None:
            lease.release()

    def _reject(self, code: PointPromptIssueCode, message: str) -> None:
        self._reject_issue(PointPromptIssue(code, str(message or code.value)))

    def _reject_issue(self, issue: PointPromptIssue) -> None:
        self.last_issue = issue
        setattr(
            self.panel,
            "point_prompt_issue",
            {
                "code": issue.code.value,
                "message": issue.message,
                "repair_action": issue.repair_action,
            },
        )
        self._set_status(issue.message)

    def _set_status(self, message: str) -> None:
        self._ui_adapter.set_status(str(message or ""))


__all__ = [
    "PointPromptCandidateController",
    "point_prompt_provider_readiness",
]
