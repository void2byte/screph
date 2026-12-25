from __future__ import annotations

import hashlib

import cv2
import numpy as np
import pytest

from screen_selector.selector.application.canvas.presentations.project_artifact_material_loader import (ProjectCanvasArtifactMaterialLoader)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSpec,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    get_artifact_storage,
)


def _stored_image(tmp_path):
    project_file = tmp_path / "sample.json"
    project_file.write_text("{}", encoding="utf-8")
    _root_name, root_path = get_artifact_storage(str(project_file))
    store = ArtifactStore(root_path)
    bgr = np.zeros((3, 4, 3), dtype=np.uint8)
    bgr[:, :] = (15, 25, 35)
    ok, encoded = cv2.imencode(".png", bgr)
    assert ok
    payload = encoded.tobytes()
    artifact_ref = "canvas/evidence/result.png"
    store.write_bytes(artifact_ref, payload)
    return project_file, artifact_ref, payload


def _spec(artifact_ref: str, checksum: str):
    return CanvasPresentationSpec(
        "durable",
        CanvasPresentationKind.RASTER_ARTIFACT,
        "Durable",
        canonical_source_ref="fixture",
        source_revision=7,
        context_revision=9,
        artifact_ref="runtime-alias",
        provenance={
            "durable_artifact_ref": artifact_ref,
            "durable_artifact_sha256": checksum,
            "geometry": [4, 3],
            "material_revision": 5,
            "artifact_revision": 2,
        },
    )


def test_real_project_loader_reopens_verified_rgb_material(tmp_path) -> None:
    project_file, artifact_ref, payload = _stored_image(tmp_path)
    checksum = hashlib.sha256(payload).hexdigest()
    loader = ProjectCanvasArtifactMaterialLoader(lambda: project_file)

    material = loader.load_canvas_material(_spec(artifact_ref, checksum))

    assert material is not None
    assert material.pixel_format == "rgb8"
    assert material.geometry == (4, 3)
    assert material.material_revision == 5
    assert material.artifact_revision == 2
    assert material.source_revision == 7
    assert tuple(material.payload[0, 0]) == (35, 25, 15)
    assert material.provenance["durable_artifact_sha256"] == checksum


def test_real_project_loader_fails_closed_on_checksum_or_geometry(tmp_path) -> None:
    project_file, artifact_ref, payload = _stored_image(tmp_path)
    loader = ProjectCanvasArtifactMaterialLoader(lambda: project_file)

    with pytest.raises(ValueError, match="checksum mismatch"):
        loader.load_canvas_material(_spec(artifact_ref, "0" * 64))

    descriptor = _spec(artifact_ref, hashlib.sha256(payload).hexdigest())
    descriptor = CanvasPresentationSpec.from_dict(
        {
            **descriptor.to_dict(),
            "provenance": {
                **dict(descriptor.provenance),
                "geometry": [40, 30],
            },
        }
    )
    with pytest.raises(ValueError, match="geometry mismatch"):
        loader.load_canvas_material(descriptor)


def test_real_project_loader_returns_none_until_project_is_open() -> None:
    loader = ProjectCanvasArtifactMaterialLoader(lambda: None)
    assert loader.load_canvas_material(_spec("missing.png", "")) is None
