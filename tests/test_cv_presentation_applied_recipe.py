from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.async_ops.processing import (
    CVApplyRequest,
    CVApplyWorkerResult,
    readonly_image_snapshot,
)
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
from screen_selector.selector.application.presentation_processing_controller import (
    PresentationProcessingController,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.display_transform import DisplayTransform


class _Canonical(QObject):
    source_image_changed = Signal(object)

    def __init__(self):
        super().__init__()
        image = QImage(10, 8, QImage.Format.Format_RGBA8888)
        image.fill(QColor(30, 60, 90))
        self.image_source = CanvasImageSource.from_qimage(image, source_ref="recipe-fixture")
        self.source_revision = 5
        self.context_revision = 7


class _Pane(QObject):
    presentation_selected = Signal(str)

    def __init__(self, pane_id):
        super().__init__()
        self.pane_id = pane_id
        self.canvas_view = SimpleNamespace(apply_presentation_frame=lambda frame: None)

    def set_presentation_status(self, _status):
        pass

    def set_presentation_choices(self, _choices, _current):
        pass

    def set_current_presentation(self, _current):
        pass

    def set_status_badges(self, _badges, _issues):
        pass


class _Workspace(QObject):
    pane_added = Signal(object)
    pane_removed = Signal(str)
    PRIMARY_PANE_ID = "primary"

    def __init__(self):
        super().__init__()
        self._pane = _Pane("primary")

    def panes(self):
        return (self._pane,)

    def pane(self, pane_id):
        return self._pane if pane_id == "primary" else None

    def active_pane(self):
        return self._pane

    def set_single_layout(self):
        pass


def _fixture():
    canonical = _Canonical()
    workspace = _Workspace()
    presentations = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    processing = PresentationProcessingController(
        canvas_controller=canonical,
        presentation_controller=presentations,
    )
    working = processing.create_working_copy(pane_id="primary")
    return presentations, processing, working.presentation_id


def _worker_result(processing, presentation_id, *, recipe_id="presentation:apply:1"):
    snapshot = processing.input_snapshot(presentation_id)
    recipe = DefaultCVPanelRecipePort().capture(
        panel=SimpleNamespace(execution_context=SimpleNamespace(method_catalog_mode="general")),
        input_snapshot=snapshot,
        mode="Edges",
        ui_mode="single_method",
        params={"threshold1": 31, "threshold2": 87},
        pipeline_json="",
        method_flow_json="",
        settings_snapshot={},
        recipe_id=recipe_id,
        presentation=True,
    )
    request = CVApplyRequest(
        image=readonly_image_snapshot(snapshot.image),
        mode="Edges",
        ui_mode="single_method",
        pipeline_runtime="",
        params_json=json.dumps({"threshold1": 31, "threshold2": 87}),
        settings_json="{}",
        owner_id=f"presentation:{presentation_id}",
        execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash,
        roi_rect=snapshot.rect,
        is_full_image=True,
        context_revision="working-context",
    )
    return CVApplyWorkerResult(
        request=request,
        frame=CVFrame(mask=np.full((8, 10), 255, dtype=np.uint8)),
        duration_ms=4.5,
    )


def test_display_transform_preserves_processed_input_for_next_working_copy():
    presentations, processing, presentation_id = _fixture()

    display_result = presentations.set_display_transform_for_pane(
        "primary",
        DisplayTransform(channel="gray"),
    )
    assert display_result.ok
    display_id = display_result.value

    assert presentations.spec(display_id).upstream_presentation_ids == (
        presentation_id,
    )
    assert processing.working_input_presentation_id(display_id) == presentation_id
    assert processing.can_create_working_copy(display_id) is True


def test_accepted_material_exposes_same_full_recipe_as_processing_state():
    presentations, processing, presentation_id = _fixture()
    result = _worker_result(processing, presentation_id)
    observed = []

    def capture_atomic(_presentation_id, frame):
        if _presentation_id != presentation_id or frame.execution_recipe_hash != result.execution_recipe_hash:
            return
        state = processing.processing_state(presentation_id)
        observed.append(
            (
                frame.material_revision,
                frame.applied_pipeline_revision,
                frame.execution_recipe_hash,
                state.result_material_revision,
                state.applied_pipeline_revision,
                state.applied_recipe_hash,
                state.last_applied_recipe,
            )
        )

    presentations.frame_changed.connect(capture_atomic)
    assert processing.accept_worker_result(presentation_id, result)

    state = processing.processing_state(presentation_id)
    frame = presentations.frame(presentation_id)
    material = presentations.artifact_material(state.result_artifact_ref)
    assert observed
    assert observed[-1][:3] == observed[-1][3:6]
    assert observed[-1][6]["recipe_hash"] == observed[-1][2]
    assert state.last_applied_recipe["nodes"][-1]["steps"][0]["params"] == {
        "threshold1": 31,
        "threshold2": 87,
    }
    assert material.execution_recipe_hash == frame.execution_recipe_hash
    assert material.execution_recipe["recipe_hash"] == state.applied_recipe_hash
    assert frame.material_kind == "mask"


def test_replayed_result_cannot_overwrite_material_or_applied_recipe():
    presentations, processing, presentation_id = _fixture()
    result = _worker_result(processing, presentation_id)
    assert processing.accept_worker_result(presentation_id, result)
    before = processing.processing_state(presentation_id)
    before_frame = presentations.frame(presentation_id)

    assert processing.accept_worker_result(presentation_id, result) is False
    assert processing.processing_state(presentation_id) == before
    assert presentations.frame(presentation_id) is before_frame


def test_exported_descriptor_contains_reproducible_params_but_no_runtime_pixels():
    presentations, processing, presentation_id = _fixture()
    assert processing.accept_worker_result(
        presentation_id,
        _worker_result(processing, presentation_id),
    )

    exported = next(
        item
        for item in presentations.export_safe_descriptors()
        if item["presentation_id"] == presentation_id
    )
    encoded = json.dumps(exported, ensure_ascii=False, sort_keys=True)
    applied = exported["processing"]["last_applied_recipe"]
    assert applied["nodes"][-1]["steps"][0]["params"] == {
        "threshold1": 31,
        "threshold2": 87,
    }
    assert applied["recipe_hash"] == exported["processing"]["applied_recipe_hash"]
    assert all(
        forbidden not in encoded.lower()
        for forbidden in ('"pixels"', '"material_payload"', '"raw_array"')
    )
