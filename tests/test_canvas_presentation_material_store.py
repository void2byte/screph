import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application.canvas.presentations.material_store import (CanvasMaterialRestoreBehavior, CanvasMaterialRetention, CanvasPresentationMaterialStore, presentation_persistence_policy)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)


def _material(*, recipe_hash="", provenance=None):
    image = QImage(3, 2, QImage.Format.Format_RGBA8888)
    image.fill(QColor(10, 20, 30))
    recipe = {}
    if recipe_hash:
        # Recipe validation belongs to CanvasArtifactMaterial; an empty recipe
        # hash is enough for retention tests that do not need reproducibility.
        recipe_hash = ""
    return CanvasArtifactMaterial(
        image,
        "image",
        "rgba8",
        (3, 2),
        "canvas_image",
        material_revision=2,
        source_revision=1,
        context_revision=1,
        provenance=provenance or {},
        execution_recipe=recipe,
        execution_recipe_hash=recipe_hash,
    )


@pytest.mark.parametrize(
    ("kind", "retention", "restore_behavior"),
    (
        (
            CanvasPresentationKind.SOURCE,
            CanvasMaterialRetention.PROJECT_ARTIFACT,
            CanvasMaterialRestoreBehavior.LOAD_PROJECT_ARTIFACT,
        ),
        (
            CanvasPresentationKind.DISPLAY_TRANSFORM,
            CanvasMaterialRetention.REPRODUCIBLE,
            CanvasMaterialRestoreBehavior.REBIND_SOURCE,
        ),
        (
            CanvasPresentationKind.PAIR_COMPOSITE,
            CanvasMaterialRetention.REPRODUCIBLE,
            CanvasMaterialRestoreBehavior.REBIND_SOURCE,
        ),
        (
            CanvasPresentationKind.PROCESSED_RASTER,
            CanvasMaterialRetention.REPRODUCIBLE,
            CanvasMaterialRestoreBehavior.RECOMPUTE,
        ),
        (
            CanvasPresentationKind.RASTER_ARTIFACT,
            CanvasMaterialRetention.SESSION,
            CanvasMaterialRestoreBehavior.MATERIAL_EXPIRED,
        ),
        (
            CanvasPresentationKind.MASK_OVERLAY,
            CanvasMaterialRetention.SESSION,
            CanvasMaterialRestoreBehavior.MATERIAL_EXPIRED,
        ),
    ),
)
def test_every_presentation_kind_has_explicit_persistence_policy(
    kind,
    retention,
    restore_behavior,
):
    spec = CanvasPresentationSpec("p", kind, "P")

    policy = presentation_persistence_policy(spec)

    assert policy.retention is retention
    assert policy.restore_behavior is restore_behavior
    assert policy.owner
    assert policy.storage


def test_durable_material_provenance_is_classified_as_project_artifact():
    store = CanvasPresentationMaterialStore()
    record = store.register(
        "artifact",
        _material(
            provenance={
                "storage_class": "project_artifact",
                "durable_artifact_ref": "artifacts/cv/result.png",
            }
        ),
    )
    spec = CanvasPresentationSpec(
        "artifact",
        CanvasPresentationKind.RASTER_ARTIFACT,
        "Artifact",
        artifact_ref="artifact",
    )

    policy = presentation_persistence_policy(spec, material_record=record)

    assert record.retention is CanvasMaterialRetention.PROJECT_ARTIFACT
    assert policy.restore_behavior is CanvasMaterialRestoreBehavior.LOAD_PROJECT_ARTIFACT


def test_material_store_rejects_untyped_payloads():
    store = CanvasPresentationMaterialStore()

    with pytest.raises(TypeError, match="CanvasArtifactMaterial"):
        store.register("bad", object())
