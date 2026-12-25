"""Owned presentation pixels and provenance at the Canvas evidence boundary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from PySide6.QtGui import QImage
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationStatus,
)


def _plain_json(value):
    if isinstance(value, Mapping):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_json(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class CanvasPresentationCapture:
    """Owned pixels and provenance for a pane-local visual evidence crop."""

    image: QImage
    pane_id: str
    presentation_id: str
    presentation_kind: str
    material_kind: str
    pixel_format: str
    material_revision: int
    applied_pipeline_revision: int
    execution_recipe_hash: str
    execution_recipe: Mapping
    presentation_descriptor: Mapping
    display_mode: str

    def cv_metadata(self) -> dict:
        if self.presentation_kind == CanvasPresentationKind.SOURCE.value:
            return {}
        recipe = _plain_json(self.execution_recipe)
        descriptor = _plain_json(self.presentation_descriptor)
        return {
            "run_kind": "canvas_presentation_initial_view",
            "source_kind": "canvas_presentation",
            "presentation_id": self.presentation_id,
            "pane_id": self.pane_id,
            "presentation_kind": self.presentation_kind,
            "material_kind": self.material_kind,
            "pixel_format": self.pixel_format,
            "material_revision": self.material_revision,
            "applied_pipeline_revision": self.applied_pipeline_revision,
            "execution_recipe_hash": self.execution_recipe_hash,
            "execution_recipe": recipe,
            "presentation_descriptor": descriptor,
            "display_mode": self.display_mode,
            "primary_output_kind": self.material_kind,
            "presentation_capture": {
                "schema_version": "canvas-presentation-capture.v1",
                "presentation_id": self.presentation_id,
                "pane_id": self.pane_id,
                "display_mode": self.display_mode,
            },
        }


def _owned_image(image, frame) -> QImage | None:
    if not isinstance(image, QImage) or image.isNull():
        return None
    if (image.width(), image.height()) != tuple(frame.geometry):
        return None
    return image.convertToFormat(QImage.Format.Format_RGBA8888).copy()


def capture_pane(pane, spec, frame) -> CanvasPresentationCapture | None:
    if (
        pane is None
        or spec is None
        or frame is None
        or frame.status is not CanvasPresentationStatus.READY
    ):
        return None

    view = getattr(pane, "canvas_view", None)
    display_mode = str(getattr(pane, "presentation_display_mode", "result") or "result")
    image = None
    if spec.kind is CanvasPresentationKind.SOURCE:
        image = frame.material_display_payload or frame.display_payload
    else:
        pixmap = getattr(view, "display_pixmap", None)
        view_presentation_id = str(getattr(view, "presentation_id", "") or "")
        if (
            view_presentation_id == spec.presentation_id
            and pixmap is not None
            and not pixmap.isNull()
        ):
            image = pixmap.toImage()
        elif display_mode == "result":
            image = frame.material_display_payload
    owned = _owned_image(image, frame)
    if owned is None:
        return None
    return CanvasPresentationCapture(
        image=owned,
        pane_id=str(pane.pane_id),
        presentation_id=spec.presentation_id,
        presentation_kind=spec.kind.value,
        material_kind=str(frame.material_kind or ""),
        pixel_format=str(frame.pixel_format or ""),
        material_revision=int(frame.material_revision or 0),
        applied_pipeline_revision=int(frame.applied_pipeline_revision or 0),
        execution_recipe_hash=str(frame.execution_recipe_hash or ""),
        execution_recipe=frame.execution_recipe,
        presentation_descriptor=spec.to_dict(),
        display_mode=display_mode,
    )


def capture_source(spec, frame, *, pane_id: str) -> CanvasPresentationCapture | None:
    if frame.status is not CanvasPresentationStatus.READY:
        return None
    image = frame.material_display_payload or frame.display_payload
    owned = _owned_image(image, frame)
    if owned is None:
        return None
    return CanvasPresentationCapture(
        image=owned,
        pane_id=pane_id,
        presentation_id=spec.presentation_id,
        presentation_kind=CanvasPresentationKind.SOURCE.value,
        material_kind=str(frame.material_kind or "image"),
        pixel_format=str(frame.pixel_format or "rgba8"),
        material_revision=int(frame.material_revision or 0),
        applied_pipeline_revision=0,
        execution_recipe_hash="",
        execution_recipe={},
        presentation_descriptor=spec.to_dict(),
        display_mode="result",
    )
