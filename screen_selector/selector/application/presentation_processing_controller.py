"""Application service for full-image working presentation processing."""

from __future__ import annotations

from dataclasses import replace
import logging
from typing import Any, Mapping

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeBuilder,
    CVExecutionRecipeInput,
    CVRecipeInputSource,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationKind,
    CanvasPresentationSampleability,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    canvas_operation_succeeded,
)
from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingIssue,
    PresentationProcessingState,
    PresentationProcessingStatus,
)


logger = logging.getLogger(__name__)


class PresentationProcessingController(QObject):
    """Own processing transitions, never presentation identity or pane state."""

    processing_state_changed = Signal(str, object)

    def __init__(
        self,
        *,
        canvas_controller,
        presentation_controller,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._canvas_controller = canvas_controller
        self._presentations = presentation_controller
        self._pinned: set[str] = set()
        self._identity_builder = CVExecutionRecipeBuilder(
            descriptor_resolver=lambda _key: None,
            params_normalizer=lambda _key, params: dict(params),
        )

    @property
    def presentation_controller(self):
        return self._presentations

    def processing_state(self, presentation_id: str) -> PresentationProcessingState:
        spec = self._require_working(presentation_id)
        return PresentationProcessingState.from_dict(spec.processing or {})

    def create_working_copy(
        self,
        *,
        pane_id: str,
        input_presentation_id: str | None = None,
        label: str = "Working",
    ):
        requested_input_id = str(
            input_presentation_id
            or self._presentations.assignment(pane_id)
            or self._presentations.SOURCE_PRESENTATION_ID
        )
        input_id = self.working_input_presentation_id(requested_input_id)
        if input_id != requested_input_id:
            logger.info(
                "Presentation CV input normalized: pane=%s requested=%s input=%s",
                pane_id,
                requested_input_id,
                input_id,
            )
        input_frame = self._require_exact_image(input_id)
        initial = PresentationProcessingState(
            status=PresentationProcessingStatus.IDLE,
            input_presentation_id=input_id,
            input_source_revision=input_frame.source_revision,
            input_context_revision=input_frame.context_revision,
            input_material_revision=input_frame.material_revision,
        )
        spec = self._presentations.create_processed_raster(
            input_presentation_id=input_id,
            label=label,
            state=initial,
        )
        self.publish_identity(spec.presentation_id)
        self._presentations.assign(pane_id, spec.presentation_id)
        return self._presentations.spec(spec.presentation_id)

    def working_input_presentation_id(self, presentation_id: str) -> str:
        """Resolve a presentation to pixels suitable for a new CV working copy."""

        normalized = str(presentation_id or self._presentations.SOURCE_PRESENTATION_ID)
        visited: set[str] = set()
        while True:
            if normalized in visited:
                raise ValueError("display transform dependency cycle")
            visited.add(normalized)
            spec = self._presentations.spec(normalized)
            if spec is None:
                raise KeyError(normalized)
            if spec.kind is not CanvasPresentationKind.DISPLAY_TRANSFORM:
                return normalized
            # LUT/levels are view-only.  Preserve an exact processed upstream
            # as the next recipe input without baking the visual transform in.
            upstream = tuple(spec.upstream_presentation_ids)
            normalized = (
                upstream[0]
                if len(upstream) == 1
                else self._presentations.SOURCE_PRESENTATION_ID
            )

    def can_create_working_copy(self, presentation_id: str) -> bool:
        try:
            input_id = self.working_input_presentation_id(presentation_id)
            frame = self._require_exact_image(input_id)
        except (KeyError, TypeError, ValueError, RuntimeError):
            return False
        return bool(
            input_id == self._presentations.SOURCE_PRESENTATION_ID
            or frame.applied_pipeline_revision > 0
        )

    def publish_identity(self, presentation_id: str):
        spec = self._require_working(presentation_id)
        state = PresentationProcessingState.from_dict(spec.processing or {})
        input_frame = self._require_exact_image(state.input_presentation_id)
        source_ref = self._canonical_source_ref()
        derived = state.input_presentation_id != self._presentations.SOURCE_PRESENTATION_ID
        applied_revision = 1
        input_applied_revision = (
            input_frame.applied_pipeline_revision if derived else 0
        )
        if derived and input_applied_revision <= 0:
            raise ValueError(
                "derived working copy requires immutable upstream recipe lineage"
            )
        lineage = CVExecutionLineage(
            canonical_source_ref=source_ref,
            source_revision=input_frame.source_revision,
            context_revision=input_frame.context_revision,
            input_presentation_id=state.input_presentation_id if derived else "",
            input_material_revision=input_frame.material_revision if derived else 0,
            applied_pipeline_revision=input_applied_revision,
        )
        recipe_input = CVExecutionRecipeInput(
            input_id="input",
            source=(
                CVRecipeInputSource.PRESENTATION_MATERIAL
                if derived
                else CVRecipeInputSource.CANONICAL_SOURCE
            ),
            data_kind="image",
            source_ref=source_ref,
            source_revision=input_frame.source_revision,
            context_revision=input_frame.context_revision,
            presentation_id=state.input_presentation_id if derived else "",
            material_revision=input_frame.material_revision if derived else 0,
            applied_pipeline_revision=input_applied_revision,
            pixel_format=str(input_frame.pixel_format or "uint8"),
            color_space=(
                "gray"
                if "gray" in str(input_frame.pixel_format or "").lower()
                else "rgba"
                if "rgba" in str(input_frame.pixel_format or "").lower()
                else "rgb"
            ),
            shape=(
                int(input_frame.geometry[1]),
                int(input_frame.geometry[0]),
                *_material_channel_shape(input_frame.pixel_format),
            ),
            dtype="uint8",
            coordinate_space=str(input_frame.material_space or "canvas_image"),
            mapping_ref="identity",
        )
        recipe = self._identity_builder.build_identity(
            recipe_id=f"{presentation_id}:identity:{applied_revision}",
            cv_mode="general",
            lineage=lineage,
            input_contract=recipe_input,
        )
        recipe_payload = recipe.to_dict()
        material_revision = max(1, state.result_material_revision + 1)
        artifact_ref = f"working:{presentation_id}:{material_revision}"
        accepted = replace(
            state,
            status=PresentationProcessingStatus.READY,
            state_revision=state.state_revision + 1,
            input_source_revision=input_frame.source_revision,
            input_context_revision=input_frame.context_revision,
            input_material_revision=input_frame.material_revision,
            last_applied_recipe=recipe_payload,
            applied_recipe_hash=recipe.recipe_hash,
            applied_pipeline_revision=applied_revision,
            result_material_kind="image",
            result_material_revision=material_revision,
            result_artifact_ref=artifact_ref,
            active_job_id="",
            issues=(),
        )
        material = CanvasArtifactMaterial(
            payload=input_frame.material_payload,
            material_kind="image",
            pixel_format=input_frame.pixel_format,
            geometry=input_frame.geometry,
            space=input_frame.material_space,
            material_revision=material_revision,
            artifact_revision=material_revision,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            provenance={
                "processing": "identity",
                "upstream_presentation_id": state.input_presentation_id,
            },
            execution_recipe=recipe_payload,
            execution_recipe_hash=recipe.recipe_hash,
            applied_pipeline_revision=applied_revision,
        )
        updated = self._presentations.publish_processed_material(
            presentation_id,
            state=accepted,
            material=material,
        )
        self.processing_state_changed.emit(presentation_id, accepted)
        return updated

    def update_draft(
        self,
        presentation_id: str,
        draft: Mapping[str, Any],
    ) -> PresentationProcessingState:
        state = self.processing_state(presentation_id)
        draft_payload = dict(draft or {})
        if dict(state.draft_recipe) == draft_payload:
            return state
        updated = replace(
            state,
            status=PresentationProcessingStatus.DIRTY,
            state_revision=state.state_revision + 1,
            draft_recipe=draft_payload,
            active_job_id="",
            issues=(),
        )
        self._presentations.update_processing_draft(presentation_id, updated)
        self.processing_state_changed.emit(presentation_id, updated)
        pipeline = draft_payload.get("pipeline", {})
        pipeline_steps = (
            len(tuple(pipeline.get("steps", ()) or ()))
            if isinstance(pipeline, Mapping)
            else 0
        )
        logger.info(
            "Presentation CV draft updated: presentation=%s state_revision=%s "
            "ui_mode=%s single_method=%s pipeline_steps=%s",
            presentation_id,
            updated.state_revision,
            draft_payload.get("ui_mode", ""),
            draft_payload.get("single_method", ""),
            pipeline_steps,
        )
        return updated

    def mark_queued(self, presentation_id: str, job_id: str = "") -> None:
        state = self.processing_state(presentation_id)
        updated = replace(
            state,
            status=PresentationProcessingStatus.QUEUED,
            state_revision=state.state_revision + 1,
            active_job_id=str(job_id or "queued"),
            issues=(),
        )
        self._presentations.update_processing_draft(presentation_id, updated)
        self.processing_state_changed.emit(presentation_id, updated)
        logger.info(
            "Presentation CV job queued: presentation=%s job=%s state_revision=%s",
            presentation_id,
            updated.active_job_id,
            updated.state_revision,
        )

    def mark_job_failed(
        self,
        presentation_id: str,
        *,
        stale: bool,
        message: str,
    ) -> None:
        state = self.processing_state(presentation_id)
        issue = PresentationProcessingIssue(
            code="presentation_job_stale" if stale else "presentation_job_failed",
            message=str(message or "Presentation CV job failed."),
            severity="warning" if stale else "error",
        )
        updated = replace(
            state,
            status=(
                PresentationProcessingStatus.STALE
                if stale
                else PresentationProcessingStatus.ERROR
            ),
            state_revision=state.state_revision + 1,
            active_job_id="",
            issues=(issue,),
        )
        self._presentations.update_processing_draft(presentation_id, updated)
        self.processing_state_changed.emit(presentation_id, updated)

    def accept_worker_result(
        self,
        presentation_id: str,
        result: CVApplyWorkerResult,
    ) -> bool:
        if not isinstance(result, CVApplyWorkerResult):
            logger.warning(
                "Presentation CV result rejected: presentation=%s reason=result_type "
                "actual=%s",
                presentation_id,
                type(result).__name__,
            )
            return False
        spec = self._require_working(presentation_id)
        state = PresentationProcessingState.from_dict(spec.processing or {})
        input_frame = self._require_exact_image(state.input_presentation_id)
        recipe = result.request.execution_recipe()
        rejection_reason = next(
            (
                reason
                for reason, rejected in (
                    (
                        "owner_mismatch",
                        result.request.owner_id != f"presentation:{presentation_id}",
                    ),
                    (
                        "recipe_already_applied",
                        str(state.last_applied_recipe.get("recipe_id", ""))
                        == recipe.recipe_id,
                    ),
                    (
                        "recipe_source_revision",
                        recipe.lineage.source_revision != input_frame.source_revision,
                    ),
                    (
                        "recipe_context_revision",
                        recipe.lineage.context_revision != input_frame.context_revision,
                    ),
                    (
                        "state_source_revision",
                        state.input_source_revision != input_frame.source_revision,
                    ),
                    (
                        "state_context_revision",
                        state.input_context_revision != input_frame.context_revision,
                    ),
                    (
                        "state_material_revision",
                        state.input_material_revision != input_frame.material_revision,
                    ),
                    (
                        "presentation_not_ready",
                        spec.status is not CanvasPresentationStatus.READY,
                    ),
                )
                if rejected
            ),
            "",
        )
        if rejection_reason:
            logger.warning(
                "Presentation CV result rejected: presentation=%s reason=%s "
                "recipe=%s spec_status=%s processing_status=%s",
                presentation_id,
                rejection_reason,
                recipe.recipe_id,
                spec.status.value,
                state.status.value,
            )
            return False
        kind = str(recipe.nodes[-1].output_kind or "").lower()
        if kind == "mask":
            payload = result.frame.mask
            if payload is None:
                logger.warning(
                    "Presentation CV result rejected: presentation=%s "
                    "reason=mask_payload_missing recipe=%s",
                    presentation_id,
                    recipe.recipe_id,
                )
                return False
            material_kind = "mask"
            pixel_format = "u8"
        else:
            image = result.frame.working_image
            if image is not None:
                payload = _bgr_to_qimage(image)
            else:
                payload = result.frame.preview_qimg
            if payload is None:
                logger.warning(
                    "Presentation CV result rejected: presentation=%s "
                    "reason=image_payload_missing recipe=%s",
                    presentation_id,
                    recipe.recipe_id,
                )
                return False
            material_kind = "image"
            pixel_format = "rgba8"
        material_revision = max(1, state.result_material_revision + 1)
        applied_revision = max(1, state.applied_pipeline_revision + 1)
        artifact_ref = f"working:{presentation_id}:{material_revision}"
        recipe_payload = recipe.to_dict()
        accepted = replace(
            state,
            status=PresentationProcessingStatus.READY,
            state_revision=state.state_revision + 1,
            input_source_revision=input_frame.source_revision,
            input_context_revision=input_frame.context_revision,
            input_material_revision=input_frame.material_revision,
            last_applied_recipe=recipe_payload,
            applied_recipe_hash=recipe.recipe_hash,
            applied_pipeline_revision=applied_revision,
            result_material_kind=material_kind,
            result_material_revision=material_revision,
            result_artifact_ref=artifact_ref,
            active_job_id="",
            issues=(),
        )
        material = CanvasArtifactMaterial(
            payload=payload,
            material_kind=material_kind,
            pixel_format=pixel_format,
            geometry=input_frame.geometry,
            space=input_frame.material_space,
            material_revision=material_revision,
            artifact_revision=material_revision,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            provenance={
                "processing": "cv_apply",
                "upstream_presentation_id": state.input_presentation_id,
                "duration_ms": result.duration_ms,
            },
            execution_recipe=recipe_payload,
            execution_recipe_hash=recipe.recipe_hash,
            applied_pipeline_revision=applied_revision,
        )
        self._presentations.publish_processed_material(
            presentation_id,
            state=accepted,
            material=material,
        )
        self.processing_state_changed.emit(presentation_id, accepted)
        logger.info(
            "Presentation CV result published: presentation=%s recipe=%s "
            "material_kind=%s material_revision=%s pipeline_revision=%s",
            presentation_id,
            recipe.recipe_id,
            material_kind,
            material_revision,
            applied_revision,
        )
        return True

    def input_snapshot(self, presentation_id: str) -> CVPanelInputSnapshot:
        state = self.processing_state(presentation_id)
        frame = self._require_exact_image(state.input_presentation_id)
        image = _material_to_bgr(
            frame.material_payload,
            frame.pixel_format,
            expected_geometry=frame.geometry,
        )
        if image.size <= 0:
            raise RuntimeError("working presentation input pixels are unavailable")
        derived = state.input_presentation_id != self._presentations.SOURCE_PRESENTATION_ID
        return CVPanelInputSnapshot(
            image=image,
            rect=(0.0, 0.0, float(frame.geometry[0]), float(frame.geometry[1])),
            canonical_source_ref=self._canonical_source_ref(),
            source_revision=frame.source_revision,
            context_revision=frame.context_revision,
            data_kind="image",
            presentation_id=state.input_presentation_id if derived else "",
            material_revision=frame.material_revision if derived else 0,
            applied_pipeline_revision=(
                frame.applied_pipeline_revision if derived else 0
            ),
            roi_input_token={
                "pixel_format": str(frame.pixel_format or "uint8"),
                "color_space": (
                    "gray"
                    if "gray" in str(frame.pixel_format or "").lower()
                    else "rgba"
                    if "rgba" in str(frame.pixel_format or "").lower()
                    else "bgr"
                ),
                "material_space": str(frame.material_space or "canvas_image"),
                "mapping_ref": "identity",
            },
        )

    def can_run(self, presentation_id: str) -> bool:
        return not self.run_blocker(presentation_id)

    def run_blocker(self, presentation_id: str) -> str:
        """Return a stable diagnostic code when presentation CV cannot run."""

        try:
            spec = self._require_working(presentation_id)
            state = PresentationProcessingState.from_dict(spec.processing or {})
            self._require_exact_image(state.input_presentation_id)
        except KeyError:
            return "presentation_missing"
        except TypeError:
            return "processing_state_invalid"
        except ValueError:
            return "presentation_not_processed_raster"
        except RuntimeError:
            return "input_exact_image_unavailable"
        if spec.status is not CanvasPresentationStatus.READY:
            return f"presentation_{spec.status.value}"
        if state.status in {
            PresentationProcessingStatus.STALE,
            PresentationProcessingStatus.UNAVAILABLE,
        }:
            return f"processing_{state.status.value}"
        return ""

    def pin(self, presentation_id: str) -> None:
        self._pinned.add(str(presentation_id or ""))

    def unpin(self, presentation_id: str) -> None:
        self._pinned.discard(str(presentation_id or ""))

    def cleanup_orphans(self) -> tuple[str, ...]:
        removed = []
        for spec in tuple(self._presentations.specs()):
            if (
                spec.kind is CanvasPresentationKind.PROCESSED_RASTER
                and spec.presentation_id not in self._pinned
                and not self._presentations.assigned_panes(spec.presentation_id)
            ):
                result = self._presentations.remove(spec.presentation_id)
                if canvas_operation_succeeded(result):
                    removed.append(spec.presentation_id)
        return tuple(removed)

    def _require_working(self, presentation_id: str):
        spec = self._presentations.spec(str(presentation_id or ""))
        if spec is None:
            raise KeyError(presentation_id)
        if spec.kind is not CanvasPresentationKind.PROCESSED_RASTER:
            raise ValueError("only processed_raster has presentation processing state")
        return spec

    def _require_exact_image(self, presentation_id: str):
        frame = self._presentations.frame(str(presentation_id or ""))
        if (
            frame is None
            or frame.status is not CanvasPresentationStatus.READY
            or frame.material_kind != "image"
            or frame.sampleability is not CanvasPresentationSampleability.EXACT_IMAGE
            or frame.material_payload is None
        ):
            raise RuntimeError("presentation does not expose exact IMAGE material")
        return frame

    def _canonical_source_ref(self) -> str:
        source = getattr(self._canvas_controller, "image_source", None)
        return str(getattr(source, "source_ref", "") or "selector:canonical-source")


def _bgr_to_qimage(image: Any) -> QImage:
    array = np.asarray(image)
    if array.dtype != np.uint8:
        raise ValueError("processed image material currently requires uint8 pixels")
    if array.ndim == 2:
        height, width = array.shape
        return QImage(
            np.ascontiguousarray(array).data,
            width,
            height,
            width,
            QImage.Format.Format_Grayscale8,
        ).copy()
    if array.ndim != 3 or array.shape[2] not in (3, 4):
        raise ValueError("processed image material requires gray/BGR/BGRA geometry")
    import cv2

    rgba = (
        cv2.cvtColor(array, cv2.COLOR_BGR2RGBA)
        if array.shape[2] == 3
        else cv2.cvtColor(array, cv2.COLOR_BGRA2RGBA)
    )
    height, width = rgba.shape[:2]
    return QImage(
        rgba.data,
        width,
        height,
        width * 4,
        QImage.Format.Format_RGBA8888,
    ).copy()


def _material_channel_shape(pixel_format: str) -> tuple[int, ...]:
    normalized = str(pixel_format or "").strip().lower()
    if normalized in {"gray8", "u8"}:
        return ()
    if normalized in {"rgba8", "bgra8"}:
        return (4,)
    return (3,)


def _material_to_bgr(
    payload: Any,
    pixel_format: str,
    *,
    expected_geometry: tuple[int, int],
) -> np.ndarray:
    if isinstance(payload, QImage):
        from screen_selector.cv.utils import qimage_to_numpy_bgr

        image = qimage_to_numpy_bgr(payload)
    else:
        import cv2

        array = np.asarray(payload)
        if array.dtype != np.uint8:
            raise ValueError("working presentation input requires uint8 pixels")
        normalized = str(pixel_format or "").strip().lower()
        if normalized in {"gray8", "u8"} and array.ndim == 2:
            image = cv2.cvtColor(array, cv2.COLOR_GRAY2BGR)
        elif normalized == "bgr8" and array.ndim == 3 and array.shape[2] == 3:
            image = array
        elif normalized == "rgb8" and array.ndim == 3 and array.shape[2] == 3:
            image = cv2.cvtColor(array, cv2.COLOR_RGB2BGR)
        elif normalized == "rgba8" and array.ndim == 3 and array.shape[2] == 4:
            image = cv2.cvtColor(array, cv2.COLOR_RGBA2BGR)
        elif normalized == "bgra8" and array.ndim == 3 and array.shape[2] == 4:
            image = cv2.cvtColor(array, cv2.COLOR_BGRA2BGR)
        else:
            raise ValueError(
                f"working presentation pixels do not match {normalized or 'unknown'}"
            )
    if image.shape[:2] != (int(expected_geometry[1]), int(expected_geometry[0])):
        raise ValueError("working presentation pixels do not match declared geometry")
    return np.ascontiguousarray(image)
