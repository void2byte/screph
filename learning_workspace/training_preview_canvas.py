"""Side-by-side training-input preview on Screph's existing Canvas workspace."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Mapping

from PySide6.QtCore import QObject
from PySide6.QtGui import QImageReader

from screen_selector.selector.application.canvas.presentations.material_store import (CanvasMaterialRetention)
from screen_selector.selector.domain.canvas_diagnostics import CanvasOperationFailure
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationSampleability,
    CanvasPresentationSpec,
)

from .inference_canvas import TrainingInputOverlayController

PREVIEW_PRESENTATION_ID = "learning-training-input-preview"


@dataclass(frozen=True, slots=True)
class _WorkspaceSnapshot:
    layout_mode: str
    pane_ids: tuple[str, ...]
    assignments: tuple[tuple[str, str], ...]
    titles: tuple[tuple[str, str], ...]
    close_enabled: tuple[tuple[str, bool], ...]
    active_pane_id: str
    splitter_sizes: dict[str, tuple[int, ...]]


def _require_canvas_operation(result, operation: str) -> None:
    if result.ok:
        return
    issue = result.primary_issue
    if issue is None:
        raise RuntimeError(operation)
    raise CanvasOperationFailure(issue)


class TrainingPreviewCanvasController(QObject):
    """Temporarily compare two worker-produced images without another editor."""

    def __init__(
        self,
        *,
        canvas_controller,
        workspace,
        presentation_controller,
        canvas_adapter,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._canvas_controller = canvas_controller
        self._workspace = workspace
        self._presentations = presentation_controller
        self._canvas_adapter = canvas_adapter
        self._overlay = TrainingInputOverlayController(
            canvas_controller,
            workspace,
            parent=self,
        )
        self._snapshot: _WorkspaceSnapshot | None = None
        self._created_pane_id = ""
        self._artifact_ref = ""

    @property
    def active(self) -> bool:
        return self._snapshot is not None

    def show(
        self,
        item: Mapping[str, object],
        *,
        preview_seed: int,
        experiment_digest: str,
        source_overlay: Mapping[str, object],
        transformed_overlay: Mapping[str, object],
    ) -> None:
        if self._snapshot is None:
            self._snapshot = self._capture_workspace()
        self._remove_current_presentation()

        source_path = Path(str(item["source_image_path"])).resolve(strict=True)
        transformed_path = Path(str(item["transformed_image_path"])).resolve(
            strict=True
        )
        source = self._canvas_adapter.open_preview_image(source_path)
        reader = QImageReader(str(transformed_path))
        reader.setAutoTransform(False)
        transformed = reader.read()
        if transformed.isNull():
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Не удалось открыть transformed preview: {errorstring}",
                ).format(errorstring=reader.errorString())
            )
        if (source.width, source.height) != (
            transformed.width(),
            transformed.height(),
        ):
            raise RuntimeError(
                "Worker preview images have incompatible Canvas geometry"
            )

        secondary = self._ensure_secondary_pane()
        source_spec = self._presentations.spec(
            self._presentations.SOURCE_PRESENTATION_ID
        )
        if source_spec is None:
            raise RuntimeError("Canvas source presentation is unavailable")
        identity = hashlib.sha256(
            (
                f"{item['sample_id']}\0{preview_seed}\0"
                f"{item['transformed_image_digest']}"
            ).encode("utf-8")
        ).hexdigest()
        artifact_ref = f"runtime:learning-training-preview:{identity}"
        material = CanvasArtifactMaterial(
            payload=transformed,
            material_kind="image",
            pixel_format="rgba8",
            geometry=(transformed.width(), transformed.height()),
            space="model_input_px",
            material_revision=1,
            artifact_revision=1,
            source_revision=source_spec.source_revision,
            context_revision=source_spec.context_revision,
            provenance={
                "purpose": "reproducible_training_input_example",
                "experiment_spec_digest": str(experiment_digest),
                "preview_seed": int(preview_seed),
                "sample_id": str(item["sample_id"]),
            },
        )
        self._presentations.register_artifact_material(
            artifact_ref,
            material,
            retention=CanvasMaterialRetention.SESSION,
            owner="learning.training_input_preview",
        )
        try:
            self._presentations.register(
                CanvasPresentationSpec(
                    presentation_id=PREVIEW_PRESENTATION_ID,
                    kind="raster_artifact",
                    label=QCoreApplication.translate(
                        "LearningMessages",
                        "После преобразований обучения",
                    ),
                    canonical_source_ref=source.source_ref,
                    source_revision=source_spec.source_revision,
                    context_revision=source_spec.context_revision,
                    artifact_ref=artifact_ref,
                    source_space="model_input_px",
                    presentation_space="model_input_px",
                    mapping_ref="identity",
                    frame_transform_summary={
                        "preview_seed": int(preview_seed),
                        "sample_id": str(item["sample_id"]),
                    },
                    provenance={
                        "adapter_id": "default",
                        "material_revision": 1,
                        "artifact_revision": 1,
                        "sampleability": (
                            CanvasPresentationSampleability.NOT_SAMPLEABLE.value
                        ),
                        "purpose": "reproducible_training_input_example",
                        "experiment_spec_digest": str(experiment_digest),
                    },
                )
            )
        except Exception:
            self._presentations.discard_artifact_material(artifact_ref)
            raise
        self._artifact_ref = artifact_ref

        _require_canvas_operation(
            self._presentations.assign(
                self._workspace.PRIMARY_PANE_ID,
                self._presentations.SOURCE_PRESENTATION_ID,
            ),
            "Canvas could not show the source training input",
        )
        _require_canvas_operation(
            self._presentations.assign(secondary.pane_id, PREVIEW_PRESENTATION_ID),
            "Canvas could not show the transformed training input",
        )
        primary = self._workspace.primary_pane()
        primary.title_label.setText(QCoreApplication.translate('TrainingPreviewCanvasController', 'Без случайных преобразований'))
        secondary.title_label.setText(QCoreApplication.translate('TrainingPreviewCanvasController', 'После преобразований обучения'))
        secondary.close_button.setEnabled(False)

        source_frame = self._presentations.frame(
            self._presentations.SOURCE_PRESENTATION_ID
        )
        transformed_frame = self._presentations.frame(PREVIEW_PRESENTATION_ID)
        if source_frame is None or transformed_frame is None:
            raise RuntimeError(
                "Canvas did not materialize training-input presentations"
            )
        self._overlay.show(
            (
                (
                    source_frame.presentation_id,
                    source_frame.material_revision,
                    source_overlay,
                ),
                (
                    transformed_frame.presentation_id,
                    transformed_frame.material_revision,
                    transformed_overlay,
                ),
            )
        )

    def close(self) -> None:
        snapshot = self._snapshot
        if snapshot is None:
            return
        self._overlay.clear()
        self._remove_current_presentation()

        for pane_id, presentation_id in snapshot.assignments:
            if (
                self._workspace.pane(pane_id) is not None
                and self._presentations.spec(presentation_id) is not None
            ):
                _require_canvas_operation(
                    self._presentations.assign(pane_id, presentation_id),
                    "Canvas could not restore a previous presentation",
                )
        for pane_id, title in snapshot.titles:
            pane = self._workspace.pane(pane_id)
            if pane is not None:
                pane.title_label.setText(title)
        for pane_id, enabled in snapshot.close_enabled:
            pane = self._workspace.pane(pane_id)
            if pane is not None:
                pane.close_button.setEnabled(enabled)

        if self._created_pane_id:
            self._workspace.activate_pane(self._workspace.PRIMARY_PANE_ID)
            _require_canvas_operation(
                self._workspace.close_pane(self._created_pane_id),
                "Canvas could not remove the temporary comparison pane",
            )
            self._created_pane_id = ""
        if tuple(pane.pane_id for pane in self._workspace.panes()) == snapshot.pane_ids:
            _require_canvas_operation(
                self._workspace.set_layout(snapshot.layout_mode),
                "Canvas could not restore its previous layout",
            )
            self._workspace.restore_splitter_size_state(snapshot.splitter_sizes)
        if self._workspace.pane(snapshot.active_pane_id) is not None:
            self._workspace.activate_pane(snapshot.active_pane_id)
        self._snapshot = None

    def _capture_workspace(self) -> _WorkspaceSnapshot:
        panes = self._workspace.panes()
        active = self._workspace.active_pane()
        return _WorkspaceSnapshot(
            layout_mode=str(self._workspace.layout_mode),
            pane_ids=tuple(pane.pane_id for pane in panes),
            assignments=tuple(
                (
                    pane.pane_id,
                    self._presentations.assignment(pane.pane_id),
                )
                for pane in panes
            ),
            titles=tuple((pane.pane_id, pane.title_label.text()) for pane in panes),
            close_enabled=tuple(
                (pane.pane_id, pane.close_button.isEnabled()) for pane in panes
            ),
            active_pane_id=active.pane_id,
            splitter_sizes=self._workspace.splitter_size_state(),
        )

    def _ensure_secondary_pane(self):
        panes = self._workspace.panes()
        if len(panes) > 1:
            return panes[1]
        result = self._workspace.add_pane("view_b")
        _require_canvas_operation(result, "Canvas could not add a comparison pane")
        self._created_pane_id = "view_b"
        _require_canvas_operation(
            self._workspace.set_layout(self._workspace.SPLIT_VERTICAL_LAYOUT),
            "Canvas could not switch to side-by-side comparison",
        )
        pane = self._workspace.pane("view_b")
        if pane is None:
            raise RuntimeError("Canvas comparison pane was not created")
        return pane

    def _remove_current_presentation(self) -> None:
        self._overlay.clear()
        if self._presentations.spec(PREVIEW_PRESENTATION_ID) is not None:
            _require_canvas_operation(
                self._presentations.remove(PREVIEW_PRESENTATION_ID),
                "Canvas could not replace the previous training preview",
            )
        if self._artifact_ref:
            self._presentations.discard_artifact_material(self._artifact_ref)
            self._artifact_ref = ""


__all__ = ["PREVIEW_PRESENTATION_ID", "TrainingPreviewCanvasController"]
