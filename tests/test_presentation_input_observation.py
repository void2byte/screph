"""Personal CV checks its input owner; main ROI freshness remains independent."""
from types import SimpleNamespace
from dataclasses import replace

import numpy as np
import pytest

from screen_selector.cv.panel.context_adapters import FixedPresentationInputPort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.execution_context import CVPanelRole
from screen_selector.cv.panel.result_observation import input_matches_current


def snapshot():
    return CVPanelInputSnapshot(np.zeros((2, 3, 3), np.uint8), (0, 0, 3, 2), "source", 1, 1,
                               roi_input_token={"pixel_format": "rgba8", "color_space": "rgba",
                                                "material_space": "canvas_image", "mapping_ref": "identity"})


def panel(provider):
    return SimpleNamespace(execution_context=SimpleNamespace(role=CVPanelRole.PRESENTATION_FULL_IMAGE),
                           context_ports=SimpleNamespace(input=FixedPresentationInputPort(provider)))


def test_personal_input_does_not_require_a_main_roi_router():
    source = snapshot()
    assert input_matches_current(panel(lambda: source), source.roi_input_token_payload())


@pytest.mark.parametrize("key", ["pixel_format", "color_space", "material_space", "mapping_ref"])
def test_changed_personal_input_metadata_is_not_current(key):
    source = snapshot()
    changed = dict(source.roi_input_token_payload(), **{key: "changed"})
    assert not input_matches_current(panel(lambda: replace(source, roi_input_token=changed)),
                                     source.roi_input_token_payload())


@pytest.mark.parametrize("error", [KeyError, ValueError, RuntimeError, TypeError])
def test_unavailable_personal_source_is_rejected(error):
    def missing():
        raise error("input unavailable")
    assert not input_matches_current(panel(missing), snapshot().roi_input_token_payload())


def test_main_panel_still_uses_its_live_roi_identity():
    value = {"source_revision": 2, "material_revision": 7}
    descriptor = SimpleNamespace(available=True, token=SimpleNamespace(to_dict=lambda: value))
    main = SimpleNamespace(execution_context=SimpleNamespace(role=CVPanelRole.MAIN_ROI),
                           roi_source_router=SimpleNamespace(descriptor=descriptor))
    assert input_matches_current(main, value)
    assert not input_matches_current(main, dict(value, material_revision=6))
    descriptor.available = False
    assert not input_matches_current(main, value)
