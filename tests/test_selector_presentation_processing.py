from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
from screen_selector.selector.application.presentation_processing_controller import (
    PresentationProcessingController,
)
from screen_selector.selector.ui.image_inspection.presentation_processing_stack import (
    PresentationProcessingStack,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationKind,
    CanvasPresentationSpec,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingState,
    PresentationProcessingStatus,
)


class _Canonical(QObject):
    source_image_changed = Signal(object)

    def __init__(self, source_ref="fixture", *, revision=2):
        super().__init__()
        image = QImage(8, 6, QImage.Format.Format_RGBA8888)
        image.fill(QColor(10, 20, 30))
        self.image_source = CanvasImageSource.from_qimage(image, source_ref=source_ref)
        self.source_revision = revision
        self.context_revision = 3


class _DeferredCanonical(QObject):
    source_image_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.image_source = None
        self.source_revision = 0
        self.context_revision = 0


class _Pane(QObject):
    presentation_selected = Signal(str)

    def __init__(self, pane_id):
        super().__init__()
        self.pane_id = pane_id
        self.canvas_view = SimpleNamespace(apply_presentation_frame=self._apply)

    def _apply(self, frame):
        self.frame = frame

    def set_presentation_status(self, status):
        self.presentation_status = status

    def set_presentation_choices(self, choices, current):
        self.choices = choices

    def set_current_presentation(self, current):
        self.current = current

    def set_status_badges(self, badges, issues):
        self.badges = badges


class _Workspace(QObject):
    pane_added = Signal(object)
    pane_removed = Signal(str)
    PRIMARY_PANE_ID = "primary"

    def __init__(self):
        super().__init__()
        self._panes = {
            name: _Pane(name)
            for name in ("primary", "view_b")
        }
        self._active = self._panes["primary"]
        self.layout_mode = "split_vertical"

    def panes(self):
        return tuple(self._panes.values())

    def pane(self, pane_id):
        return self._panes.get(pane_id)

    def active_pane(self):
        return self._active

    def activate_pane(self, pane_id):
        self._active = self._panes[pane_id]
        return True

    def set_single_layout(self):
        pass


def _controllers(source_ref="fixture"):
    canonical = _Canonical(source_ref)
    workspace = _Workspace()
    presentations = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    processing = PresentationProcessingController(
        canvas_controller=canonical,
        presentation_controller=presentations,
    )
    return canonical, workspace, presentations, processing


def test_identity_working_copy_reuses_source_buffer_and_publishes_full_recipe():
    canonical, _workspace, presentations, processing = _controllers()
    source_before = presentations.spec("source")

    spec = processing.create_working_copy(pane_id="primary", label="Working A")
    frame = presentations.frame(spec.presentation_id)
    state = processing.processing_state(spec.presentation_id)

    assert presentations.spec("source") == source_before
    assert frame.status is CanvasPresentationStatus.READY
    assert frame.material_payload is canonical.image_source.image
    assert state.status is PresentationProcessingStatus.READY
    assert state.last_applied_recipe["recipe_hash"] == state.applied_recipe_hash
    assert state.last_applied_recipe["nodes"][-1]["kind"] == "identity"
    assert frame.execution_recipe["recipe_hash"] == state.applied_recipe_hash
    assert frame.applied_pipeline_revision == state.applied_pipeline_revision == 1


def test_primary_source_presentation_explicitly_allows_cv_configuration():
    _canonical, _workspace, presentations, processing = _controllers()
    holder = SimpleNamespace(
        _presentations=presentations,
        _processing=processing,
    )

    assert PresentationProcessingStack.can_configure_pane(holder, "primary") is True
    assert processing.can_create_working_copy("source") is True


def test_draft_change_keeps_previous_material_and_applied_recipe_visible():
    _canonical, _workspace, presentations, processing = _controllers()
    spec = processing.create_working_copy(pane_id="primary")
    before_frame = presentations.frame(spec.presentation_id)
    before_state = processing.processing_state(spec.presentation_id)
    before_content_revision = presentations.spec(spec.presentation_id).content_revision

    dirty = processing.update_draft(
        spec.presentation_id,
        {"ui_mode": "single_method", "method_params": {"Edges": {"threshold1": 42}}},
    )

    after_frame = presentations.frame(spec.presentation_id)
    assert dirty.status is PresentationProcessingStatus.DIRTY
    assert dirty.last_applied_recipe == before_state.last_applied_recipe
    assert dirty.applied_recipe_hash == before_state.applied_recipe_hash
    assert after_frame is before_frame
    assert presentations.spec(spec.presentation_id).content_revision == before_content_revision


def test_downstream_working_copy_becomes_unavailable_when_upstream_is_removed():
    _canonical, _workspace, presentations, processing = _controllers()
    first = processing.create_working_copy(pane_id="primary", label="A")
    second = processing.create_working_copy(
        pane_id="view_b",
        input_presentation_id=first.presentation_id,
        label="B",
    )

    assert presentations.remove(first.presentation_id).ok
    assert presentations.frame(second.presentation_id).status is CanvasPresentationStatus.UNAVAILABLE
    assert presentations.spec(second.presentation_id).issues[0].code == "upstream_presentation_missing"


def test_pixel_free_restore_is_dirty_for_same_source_and_unavailable_for_mismatch():
    _canonical, _workspace, presentations, processing = _controllers()
    working = processing.create_working_copy(pane_id="primary")
    descriptor = presentations.spec(working.presentation_id).to_dict()

    same_canonical, same_workspace, same_presentations, _same_processing = _controllers()
    restored = same_presentations.restore_descriptor(
        type(presentations.spec(working.presentation_id)).from_dict(descriptor)
    )
    restored_state = PresentationProcessingState.from_dict(restored.processing)
    assert restored_state.status is PresentationProcessingStatus.DIRTY
    assert restored.artifact_ref == ""
    assert same_presentations.frame(restored.presentation_id).status is CanvasPresentationStatus.UNAVAILABLE

    _other, _other_workspace, mismatch_presentations, _other_processing = _controllers(
        "other-source"
    )
    mismatch = mismatch_presentations.restore_descriptor(
        type(presentations.spec(working.presentation_id)).from_dict(descriptor)
    )
    assert mismatch.status is CanvasPresentationStatus.UNAVAILABLE
    assert mismatch.issues[0].code == "presentation_source_mismatch"


def test_deferred_same_source_restore_becomes_dirty_when_startup_source_arrives():
    _canonical, _workspace, presentations, processing = _controllers()
    working = processing.create_working_copy(pane_id="primary")
    descriptor = presentations.spec(working.presentation_id).to_dict()

    deferred = _DeferredCanonical()
    deferred_workspace = _Workspace()
    deferred_presentations = CanvasPresentationController(
        canvas_controller=deferred,
        workspace=deferred_workspace,
    )
    deferred_processing = PresentationProcessingController(
        canvas_controller=deferred,
        presentation_controller=deferred_presentations,
    )
    restored = deferred_presentations.restore_descriptor(
        type(working).from_dict(descriptor)
    )
    assert restored.status is CanvasPresentationStatus.UNAVAILABLE

    image = QImage(8, 6, QImage.Format.Format_RGBA8888)
    image.fill(QColor(70, 80, 90))
    deferred.image_source = CanvasImageSource.from_qimage(
        image,
        source_ref="fixture",
    )
    deferred.source_revision = 2
    deferred.context_revision = 3
    deferred.source_image_changed.emit(deferred.image_source)

    rebound = deferred_presentations.spec(working.presentation_id)
    rebound_state = deferred_processing.processing_state(working.presentation_id)
    assert rebound.status is CanvasPresentationStatus.READY
    assert rebound_state.status is PresentationProcessingStatus.DIRTY
    assert rebound_state.input_source_revision == 2
    assert rebound_state.input_context_revision == 3
    assert rebound_state.issues[0].code == "presentation_not_rendered"
    assert deferred_processing.can_run(working.presentation_id) is True


def test_source_change_marks_working_chain_stale_without_auto_run():
    canonical, _workspace, presentations, processing = _controllers()
    working = processing.create_working_copy(pane_id="primary")
    before = processing.processing_state(working.presentation_id)
    replacement = QImage(8, 6, QImage.Format.Format_RGBA8888)
    replacement.fill(QColor(90, 80, 70))
    canonical.image_source = CanvasImageSource.from_qimage(
        replacement,
        source_ref="fixture",
    )
    canonical.source_revision += 1
    canonical.source_image_changed.emit(canonical.image_source)

    after = processing.processing_state(working.presentation_id)
    assert after.status is PresentationProcessingStatus.STALE
    assert after.applied_pipeline_revision == before.applied_pipeline_revision
    assert after.last_applied_recipe == before.last_applied_recipe
    assert presentations.frame(working.presentation_id).status is CanvasPresentationStatus.STALE
    assert processing.can_run(working.presentation_id) is False


def test_rgb_numpy_presentation_is_converted_to_bgr_for_cv_input():
    _canonical, _workspace, presentations, processing = _controllers()
    lineage_source = processing.create_working_copy(pane_id="primary")
    lineage_frame = presentations.frame(lineage_source.presentation_id)
    pixels = np.zeros((6, 8, 3), dtype=np.uint8)
    pixels[0, 0] = (240, 20, 10)
    presentations.register_artifact_material(
        "artifact:rgb",
        CanvasArtifactMaterial(
            payload=pixels,
            material_kind="image",
            pixel_format="rgb8",
            geometry=(8, 6),
            space="canvas_image",
            material_revision=1,
            artifact_revision=1,
            source_revision=2,
            context_revision=3,
            execution_recipe=lineage_frame.execution_recipe,
            execution_recipe_hash=lineage_frame.execution_recipe_hash,
            applied_pipeline_revision=1,
        ),
    )
    presentations.register(
        CanvasPresentationSpec(
            presentation_id="rgb-artifact",
            kind=CanvasPresentationKind.RASTER_ARTIFACT,
            label="RGB artifact",
            canonical_source_ref="fixture",
            source_revision=2,
            context_revision=3,
            artifact_ref="artifact:rgb",
            source_space="canvas_image",
            presentation_space="canvas_image",
            mapping_ref="identity",
        )
    )

    working = processing.create_working_copy(
        pane_id="primary", input_presentation_id="rgb-artifact"
    )
    snapshot = processing.input_snapshot(working.presentation_id)

    assert snapshot.image[0, 0].tolist() == [10, 20, 240]
