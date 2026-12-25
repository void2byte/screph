"""A failed OmniParser run leads the user to the page that fixes it."""

from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.methods.omniparser import method
from screen_selector.cv.methods.omniparser.runner import run_omniparser_method
from screen_selector.cv.panel import apply_handler
from vision.cv_algorithms import omniparser


@pytest.fixture
def opened(monkeypatch):
    pages = []
    monkeypatch.setattr(method, "_open_omniparser_models_tab", lambda panel: pages.append("models"))
    monkeypatch.setattr(
        method, "open_runtime_dependency_settings_from_panel",
        lambda panel, component_id: pages.append(component_id),
    )
    return pages


@pytest.mark.parametrize("missing", ["icon_detect", "icon_caption"])
def test_missing_model_error_opens_the_models_page(monkeypatch, tmp_path, opened, missing):
    class Manager:
        def __init__(self, *, models_dir):
            pass

        def get_model_path(self, key):
            return None if key.startswith(missing) else str(tmp_path / key)

    monkeypatch.setattr("vision.omniparser.model_manager.OmniParserModelManager", Manager)
    detector = SimpleNamespace(predict=lambda *args, **kwargs: [SimpleNamespace(boxes=[])])
    monkeypatch.setattr(omniparser, "_load_icon_detect_model", lambda *args, **kwargs: detector)
    values = {"omniparser.models_dir": str(tmp_path), "omniparser.gpu_enabled": False}
    settings = SimpleNamespace(get_setting=lambda key, default=None, **kwargs: values.get(key, default))
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings))

    _, _, metrics = run_omniparser_method(np.zeros((4, 4, 3), dtype=np.uint8), {}, panel=panel)
    label, callback = method.omniparser_error_action(panel, metrics["error"])

    assert label
    callback()
    assert opened == ["models"]


def test_missing_library_opens_dependencies_but_exhausted_memory_does_not(opened):
    label, callback = method.omniparser_error_action(None, "No module named 'transformers'")
    assert label
    callback()
    assert opened == ["ml.runtime"]
    assert method.omniparser_error_action(
        None, "CUDA out of memory. 1.20 GiB is allocated by PyTorch",
    ) == (None, None)


def test_apply_warning_carries_the_omniparser_action(monkeypatch, opened):
    for name in (
        "_set_last_frame_outputs", "_clear_preview_safely", "_refresh_outputs_bar_safely",
        "clear_overlay", "_set_metrics_label_safely", "_emit_result_ready",
    ):
        monkeypatch.setattr(apply_handler, name, lambda *args, **kwargs: None)
    warnings = []
    monkeypatch.setattr(
        apply_handler, "_show_apply_warning_dialog",
        lambda panel, **kwargs: warnings.append(kwargs),
    )
    frame = CVFrame(metrics={"error": "Модель icon_detect не найдена.", "count": 0})

    apply_handler.finalize_apply(SimpleNamespace(), frame, "OmniParser", show_warning_dialogs=True)

    assert len(warnings) == 1 and warnings[0]["action_label"]
    warnings[0]["action_callback"]()
    assert opened == ["models"]


def test_models_page_reports_readiness_of_the_recommended_models():
    from gui.cv_settings_tabs.omniparser_models_tab import OmniParserModelsTab

    present = {"icon_detect_v2", "icon_caption_v2"}
    page = SimpleNamespace(_model_manager=SimpleNamespace(check_model_exists=present.__contains__))
    assert OmniParserModelsTab.are_models_ready(page)
    present.remove("icon_caption_v2")
    assert not OmniParserModelsTab.are_models_ready(page)
