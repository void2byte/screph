from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np

from screen_selector.cv.panel.context_adapters import (
    DefaultCVPanelRecipePort,
    MainPanelInputPort,
    build_presentation_panel_ports,
)
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVPanelExecutionContext,
)


def _context():
    token = CVExecutionContextToken(
        "presentation:p1", 1, 2, 0, presentation_id="p1", material_revision=3
    )
    return CVPanelExecutionContext.presentation_full_image(
        owner_id=token.owner_id,
        context_token=token,
        settings_snapshot={"runtime": {"backend": "cpu"}},
    )


def _snapshot():
    return CVPanelInputSnapshot(
        image=np.zeros((10, 12, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 12.0, 10.0),
        canonical_source_ref="source",
        source_revision=1,
        context_revision=2,
        presentation_id="source",
        material_revision=3,
        applied_pipeline_revision=4,
    )


def test_context_ports_are_qt_free_and_local_settings_do_not_touch_runtime_snapshot():
    source = Path("screen_selector/cv/panel/context_ports.py").read_text(encoding="utf-8")
    assert "PySide6" not in source
    context = _context()
    ports = build_presentation_panel_ports(
        context=context,
        input_provider=_snapshot,
    )
    ports.settings.parameter_store.set_setting("cv_panel.method_params", {"Edges": {"threshold1": 7}})

    assert ports.settings.worker_snapshot() == {"runtime": {"backend": "cpu"}}
    assert "cv_panel" not in ports.settings.worker_snapshot()
    assert ports.input.capture_full_image(None).presentation_id == "source"


def test_recipe_port_rejects_forbidden_presentation_method():
    port = DefaultCVPanelRecipePort()
    try:
        port.capture(
            panel=SimpleNamespace(execution_context=_context()),
            input_snapshot=_snapshot(),
            mode="Template-Match",
            ui_mode="single_method",
            params={},
            pipeline_json="",
            method_flow_json="",
            settings_snapshot={},
            recipe_id="presentation:p1:1",
            presentation=True,
        )
    except ValueError as exc:
        assert "method_not_allowed_for_presentation" in str(exc)
    else:
        raise AssertionError("forbidden presentation method was accepted")


def test_main_input_adapter_uses_selector_source_and_geometry_revisions(monkeypatch):
    token = CVExecutionContextToken("main-roi", 0, 0, 0)
    context = CVPanelExecutionContext.main_roi(
        owner_id="main-roi", context_token=token
    )
    image = np.zeros((5, 7, 3), dtype=np.uint8)
    monkeypatch.setattr(
        "screen_selector.cv.utils.get_selected_roi",
        lambda _panel: (image, None),
    )
    selection = SelectionContextToken(
        element_id="roi",
        geometry_revision=8,
        source_revision=6,
        source_ref="source:real",
    )
    panel = SimpleNamespace(current_selection_context_token=lambda: selection)
    port = MainPanelInputPort(SimpleNamespace(canvas_controller=None), context)

    snapshot = port.capture_selected_roi(panel)

    assert snapshot.canonical_source_ref == "source:real"
    assert snapshot.source_revision == 6
    assert snapshot.context_revision == 8
