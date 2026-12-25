from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QRectF

from screen_selector.cv.widgets.overlay import clear_overlay, update_overlay
from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationKind,
)
from screen_selector.selector.domain.canvas_projection_state import (
    CanvasViewProjectionState,
)


class _View:
    def __init__(self, frame) -> None:
        self.presentation_frame = frame
        self.pane_id = ""
        self.projection_read_only = False
        self._projection_source_revision = -1
        self._projection_context_revision = -1
        self.cv_payload = None
        self.named_overlays = {}

    def set_projection_identity(self, pane_id, *, read_only):
        self.pane_id = str(pane_id)
        self.projection_read_only = bool(read_only)

    def apply_source_projection(
        self,
        _source,
        _context,
        *,
        source_revision,
        context_revision,
    ):
        self._projection_source_revision = source_revision
        self._projection_context_revision = context_revision
        return True

    def projection_state(self) -> CanvasViewProjectionState:
        return CanvasViewProjectionState(
            pane_id=self.pane_id,
            read_only=self.projection_read_only,
            source_revision=self._projection_source_revision,
            context_revision=self._projection_context_revision,
            render_revision=-1,
        )

    def apply_shared_overlay(self, name, payload):
        if name == "cv":
            self.cv_payload = payload
        else:
            self.named_overlays[name] = payload


class _Value:
    def __init__(self, value) -> None:
        self._value = value

    def value(self):
        return self._value


class _Check:
    def __init__(self, checked) -> None:
        self._checked = checked

    def isChecked(self):
        return self._checked


def _frame(presentation_id, material_revision, kind):
    return CanvasPresentationFrame(
        presentation_id=presentation_id,
        kind=kind,
        source_revision=3,
        context_revision=5,
        content_revision=1,
        material_revision=material_revision,
    )


def _token(presentation_id, material_revision, kind):
    return {
        "canonical_source_ref": "source",
        "source_revision": 3,
        "context_revision": 5,
        "pane_id": "view_b",
        "presentation_id": presentation_id,
        "presentation_kind": kind.value,
        "material_revision": material_revision,
        "applied_pipeline_revision": 2 if kind is CanvasPresentationKind.PROCESSED_RASTER else 0,
        "execution_recipe_hash": "hash" if kind is CanvasPresentationKind.PROCESSED_RASTER else "",
        "material_kind": "image",
        "pixel_format": "rgba8",
        "geometry": [8, 6],
        "material_space": "canvas_image",
        "mapping_ref": "identity",
    }


def _fixture():
    hub = CanvasProjectionHub()
    hub.publish_source(object(), object(), source_revision=3, context_revision=5)
    views = {
        "primary": _View(_frame("source", 3, CanvasPresentationKind.SOURCE)),
        "view_b": _View(
            _frame("working-a", 8, CanvasPresentationKind.PROCESSED_RASTER)
        ),
        "view_c": _View(
            _frame("working-other", 8, CanvasPresentationKind.PROCESSED_RASTER)
        ),
        "view_d": _View(
            _frame("working-a", 8, CanvasPresentationKind.PROCESSED_RASTER)
        ),
    }
    for pane_id, view in views.items():
        hub.register_pane(pane_id, view)
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                projection_hub=hub,
                source_revision=3,
                context_revision=5,
            )
        ),
        _last_roi_input_token=_token(
            "working-a", 8, CanvasPresentationKind.PROCESSED_RASTER
        ),
        last_mask=np.full((2, 3), 255, dtype=np.uint8),
        last_contours=None,
        last_roi_rect=QRectF(1, 2, 3, 2),
        alpha_slider=_Value(90),
        stroke_width=_Value(2),
        fill_overlay_chk=_Check(True),
        color_b=_Value(0),
        color_g=_Value(255),
        color_r=_Value(0),
    )
    return hub, views, panel


def test_preview_overlay_is_published_only_to_exact_presentation_material():
    _hub, views, panel = _fixture()

    update_overlay(panel)

    assert views["view_b"].cv_payload[0] is not None
    assert views["view_d"].cv_payload[0] is not None
    assert views["primary"].cv_payload is None
    assert views["view_c"].cv_payload is None


def test_scoped_clear_does_not_clear_or_publish_to_foreign_presentation():
    _hub, views, panel = _fixture()
    views["view_c"].cv_payload = ("foreign", 1, 1, True)
    update_overlay(panel)

    clear_overlay(panel)

    assert views["view_b"].cv_payload[0] is None
    assert views["view_d"].cv_payload[0] is None
    assert views["view_c"].cv_payload == ("foreign", 1, 1, True)
    assert views["primary"].cv_payload is None


def test_source_preview_overlay_targets_source_presentation_not_processed_views():
    _hub, views, panel = _fixture()
    panel._last_roi_input_token = _token(
        "source", 3, CanvasPresentationKind.SOURCE
    )

    update_overlay(panel)

    assert views["primary"].cv_payload[0] is not None
    assert views["view_b"].cv_payload is None
    assert views["view_c"].cv_payload is None
    assert views["view_d"].cv_payload is None


def test_named_overlay_clear_uses_scoped_apply_contract():
    hub, views, _panel = _fixture()
    scope = {
        "scope": "presentation",
        "source_revision": 3,
        "context_revision": 5,
        "presentation_id": "working-a",
        "material_revision": 8,
    }
    assert hub.publish_named_overlay(
        "component_evidence", {"regions": [{"evidence_id": "cc_label_1"}]},
        **scope,
    )
    assert hub.clear_named_overlay("component_evidence", **scope)
    assert views["view_b"].named_overlays["component_evidence"] == {}
    assert views["view_d"].named_overlays["component_evidence"] == {}
    assert "component_evidence" not in views["view_c"].named_overlays


def test_canonical_named_overlay_clear_is_replayed_as_clear_to_every_pane():
    hub, views, _panel = _fixture()
    scope = {
        "scope": "canonical",
        "source_revision": 3,
        "context_revision": 5,
    }
    overlay = {"regions": [{"evidence_id": "canonical"}]}

    assert hub.publish_named_overlay("component_evidence", overlay, **scope)
    assert all(
        view.named_overlays["component_evidence"] == overlay
        for view in views.values()
    )
    assert hub.clear_named_overlay("component_evidence", **scope)
    assert all(
        view.named_overlays["component_evidence"] == {}
        for view in views.values()
    )

    late_view = _View(_frame("late", 1, CanvasPresentationKind.SOURCE))
    hub.register_pane("late", late_view)
    assert late_view.named_overlays["component_evidence"] == {}
