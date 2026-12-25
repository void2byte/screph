from __future__ import annotations

import os
from dataclasses import fields
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.canvas.projection.overlay_registry import (CanvasOverlayDefinition, CanvasOverlayRegistry)
from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasOverlayDescriptor,
)
from screen_selector.selector.domain.canvas_render_snapshot import (
    CanvasRenderSnapshot,
)
from screen_selector.selector.domain.canvas_projection_state import (
    CanvasViewProjectionState,
)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)


class _View:
    def __init__(self, frame=None) -> None:
        self.presentation_frame = frame
        self._projection_source_revision = -1
        self._projection_context_revision = -1
        self.overlays: dict[str, object] = {}

    def set_projection_identity(self, _pane_id, *, read_only) -> None:
        self.pane_id = str(_pane_id)
        self.projection_read_only = bool(read_only)

    def set_projection_hub(self, hub) -> None:
        self.projection_hub = hub

    def apply_source_projection(
        self,
        _source,
        _context,
        *,
        source_revision,
        context_revision,
    ) -> bool:
        self._projection_source_revision = int(source_revision)
        self._projection_context_revision = int(context_revision)
        return True

    def projection_state(self) -> CanvasViewProjectionState:
        return CanvasViewProjectionState(
            pane_id=getattr(self, "pane_id", ""),
            read_only=bool(getattr(self, "projection_read_only", False)),
            source_revision=self._projection_source_revision,
            context_revision=self._projection_context_revision,
            render_revision=-1,
        )

    def apply_shared_overlay(self, name, payload) -> None:
        self.overlays[str(name)] = payload


def _descriptor(name: str = "component_evidence") -> CanvasOverlayDescriptor:
    return CanvasOverlayDescriptor(
        name=name,
        scope="canonical",
        source_revision=1,
        context_revision=2,
    )


def test_registry_validates_payload_contract_and_freezes_retained_payload() -> None:
    registry = CanvasOverlayRegistry()

    with pytest.raises(TypeError, match="mapping"):
        registry.publish(_descriptor(), ["not-a-mapping"])

    payload = {"regions": [{"evidence_id": "e1"}]}
    envelope = registry.publish(_descriptor(), payload)
    payload["regions"].append({"evidence_id": "mutated-after-publish"})

    assert envelope.payload_schema_version == 1
    assert envelope.payload == {"regions": [{"evidence_id": "e1"}]}
    with pytest.raises(TypeError, match="immutable"):
        envelope.payload["other"] = True


def test_registered_custom_overlay_dispatches_without_editing_view_switch() -> None:
    app = QApplication.instance() or QApplication([])
    view = CanvasWidgetView()
    received = []
    view.register_shared_overlay_handler("heatmap_legend", received.append)

    view.apply_shared_overlay("heatmap_legend", {"range": [0, 255]})

    assert received == [{"range": [0, 255]}]
    view.deleteLater()
    app.processEvents()


def test_hub_registers_and_publishes_custom_overlay_type() -> None:
    def validate_mapping(payload) -> None:
        if not isinstance(payload, dict):
            raise TypeError("mapping required")

    hub = CanvasProjectionHub()
    hub.register_overlay_type(
        CanvasOverlayDefinition(
            overlay_id="heatmap_legend",
            payload_schema_version=1,
            clear_payload=lambda _payload: {},
            validate_payload=validate_mapping,
            z_order=200,
        )
    )
    hub.publish_source(object(), object(), source_revision=1, context_revision=2)
    view = _View()
    hub.register_pane("primary", view)

    assert hub.publish_named_overlay(
        "heatmap_legend",
        {"range": [0, 255]},
        scope="canonical",
        source_revision=1,
        context_revision=2,
    )
    assert view.overlays["heatmap_legend"] == {"range": [0, 255]}


def test_presentation_overlay_is_retained_until_matching_frame_is_mounted() -> None:
    hub = CanvasProjectionHub()
    hub.publish_source(object(), object(), source_revision=1, context_revision=2)
    payload = {"regions": [{"evidence_id": "late"}]}
    view = _View(
        SimpleNamespace(
            presentation_id="source",
            material_revision=1,
            provenance={},
        )
    )
    hub.register_pane("view_b", view)

    assert hub.publish_named_overlay(
        "component_evidence",
        payload,
        scope="presentation",
        source_revision=1,
        context_revision=2,
        presentation_id="components",
        material_revision=7,
    )
    assert "component_evidence" not in view.overlays

    view.presentation_frame = SimpleNamespace(
        presentation_id="components",
        material_revision=7,
        provenance={},
    )
    assert hub.replay_overlays_for_view(view)

    assert view.overlays["component_evidence"] == payload


def test_source_advance_retains_canonical_clear_for_late_panes() -> None:
    hub = CanvasProjectionHub()
    hub.publish_source(object(), object(), source_revision=1, context_revision=1)
    first = _View()
    hub.register_pane("primary", first)
    hub.publish_named_overlay(
        "component_evidence",
        {"regions": [{"evidence_id": "old-source"}]},
        scope="canonical",
        source_revision=1,
        context_revision=1,
    )

    hub.publish_source(object(), object(), source_revision=2, context_revision=1)
    late = _View()
    hub.register_pane("late", late)

    assert first.overlays["component_evidence"] == {}
    assert late.overlays["component_evidence"] == {}


def test_render_snapshot_does_not_retain_overlay_state() -> None:
    assert "shared_overlays" not in {item.name for item in fields(CanvasRenderSnapshot)}
