"""Port for restoring durable Canvas presentation materials from a project."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    get_artifact_storage,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationSpec,
)


class CanvasProjectArtifactMaterialLoader(Protocol):
    def load_canvas_material(
        self,
        spec: CanvasPresentationSpec,
    ) -> CanvasArtifactMaterial | None: ...


class ProjectCanvasArtifactMaterialLoader:
    """Load and verify image materials from the active project artifact root."""

    def __init__(
        self,
        project_file_provider: Callable[[], str | Path | None],
    ) -> None:
        if not callable(project_file_provider):
            raise TypeError("project_file_provider must be callable")
        self._project_file_provider = project_file_provider

    def load_canvas_material(
        self,
        spec: CanvasPresentationSpec,
    ) -> CanvasArtifactMaterial | None:
        project_file = self._project_file_provider()
        if not project_file:
            return None
        provenance = dict(spec.provenance or {})
        artifact_ref = str(
            provenance.get("durable_artifact_ref") or spec.artifact_ref or ""
        ).strip()
        if not artifact_ref:
            return None
        _root_name, root_path = get_artifact_storage(str(project_file))
        store = ArtifactStore(root_path)
        payload = store.read_bytes(artifact_ref)
        expected_hash = (
            str(
                provenance.get("durable_artifact_sha256")
                or provenance.get("content_hash")
                or ""
            )
            .strip()
            .lower()
        )
        actual_hash = hashlib.sha256(payload).hexdigest()
        if expected_hash and actual_hash != expected_hash:
            raise ValueError(
                "Canvas project artifact checksum mismatch: "
                f"expected {expected_hash}, got {actual_hash}."
            )
        from screen_selector.cv.image_artifacts.reader import image_reader

        image = image_reader.read(
            store.resolve_ref(artifact_ref), expected_sha256="sha256:" + actual_hash, verify=True,
        )
        if image is None or not image.size:
            raise ValueError(
                f"Canvas project artifact is not a readable image: {artifact_ref}"
            )
        if image.ndim == 2:
            pixels = np.ascontiguousarray(image)
            pixel_format = "gray8"
        elif image.ndim == 3 and image.shape[2] == 3:
            pixels = np.ascontiguousarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
            pixel_format = "rgb8"
        elif image.ndim == 3 and image.shape[2] == 4:
            pixels = np.ascontiguousarray(cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA))
            pixel_format = "rgba8"
        else:
            raise ValueError(
                "Canvas project artifact has unsupported image channels: "
                f"{tuple(image.shape)}"
            )
        geometry = (int(pixels.shape[1]), int(pixels.shape[0]))
        expected_geometry = tuple(provenance.get("geometry") or ())
        if expected_geometry and expected_geometry != geometry:
            raise ValueError(
                "Canvas project artifact geometry mismatch: "
                f"expected {expected_geometry}, got {geometry}."
            )
        return CanvasArtifactMaterial(
            payload=pixels,
            material_kind="image",
            pixel_format=pixel_format,
            geometry=geometry,
            space=str(provenance.get("material_space") or "canvas_image"),
            material_revision=int(provenance.get("material_revision") or 1),
            artifact_revision=int(provenance.get("artifact_revision") or 1),
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            provenance={
                **provenance,
                "storage_class": "project_artifact",
                "durable_artifact_ref": artifact_ref,
                "durable_artifact_sha256": actual_hash,
            },
        )


__all__ = [
    "CanvasProjectArtifactMaterialLoader",
    "ProjectCanvasArtifactMaterialLoader",
]
