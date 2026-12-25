import ast
from pathlib import Path

import pytest

from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.application.legacy_canvas_display_adapter import (
    LegacyCanvasDisplayAdapter,
)
from screen_selector.selector.application.image_analysis_controller import (
    ImageAnalysisController,
)


ROOT = Path(__file__).resolve().parents[1]
SELECTOR_ROOT = ROOT / "screen_selector" / "selector"
LEGACY_ADAPTER = (
    SELECTOR_ROOT / "application" / "legacy_canvas_display_adapter.py"
)


def test_only_legacy_adapter_can_call_global_display_publication_boundary():
    violations = []
    for path in SELECTOR_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr == "publish_display_image":
                violations.append(str(path.relative_to(ROOT)))
            if (
                node.func.attr == "_publish_legacy_display_image"
                and path != LEGACY_ADAPTER
            ):
                violations.append(str(path.relative_to(ROOT)))
    assert violations == []


def test_projection_hub_rejects_competing_display_owners():
    hub = CanvasProjectionHub()
    presentation_owner = object()
    hub.claim_presentation_display_owner(presentation_owner)

    assert hub.display_channel == "presentation"
    with pytest.raises(RuntimeError, match="presentations already own"):
        LegacyCanvasDisplayAdapter(projection_hub=hub)


def test_projection_hub_rejects_presentation_owner_after_legacy_adapter():
    hub = CanvasProjectionHub()
    LegacyCanvasDisplayAdapter(projection_hub=hub)

    assert hub.display_channel == "legacy_global"
    with pytest.raises(RuntimeError, match="Legacy global display"):
        hub.claim_presentation_display_owner(object())


def test_presentation_owned_analysis_can_clear_an_unavailable_source():
    class _View:
        pane_id = "primary"

        def set_profile_line_mode(self, _enabled):
            pass

        def set_profile_line(self, _line):
            pass

        def set_measurements(self, _measurements, _selected_id):
            pass

    controller = ImageAnalysisController(
        canvas_view=_View(),
        presentation_controller=object(),
    )

    controller.set_source(None)


def test_canvas_pixel_consumers_use_the_shared_layer_resolver_contract():
    consumers = (
        SELECTOR_ROOT / "application" / "image_inspection_controller.py",
        SELECTOR_ROOT / "application" / "image_analysis_controller.py",
        SELECTOR_ROOT / "application" / "navigator_controller.py",
        SELECTOR_ROOT / "application/canvas/presentations/roi_source_router.py",
        ROOT / "screen_selector" / "cv" / "inspection" / "adapters.py",
    )
    missing = []
    for path in consumers:
        source = path.read_text(encoding="utf-8-sig")
        if "CanvasPixelSourceResolver" not in source:
            missing.append(str(path.relative_to(ROOT)))
    assert missing == []
