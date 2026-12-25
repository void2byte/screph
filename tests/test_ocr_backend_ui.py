"""OCR model selection stays operation-local and repairs the selected runtime."""
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QWidget

from gui.ocr_runtime_info import OCRRuntimeInfo
from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
from screen_selector.cv.methods.text_ocr.method import TextOCRCVMethod, _ocr_result_from_payload
from screen_selector.cv.methods.core.types import CVResultStatus


BACKENDS = (
    "tesseract", "rapidocr_ppocrv6_tiny", "rapidocr_ppocrv6_small",
    "rapidocr_ppocrv5_cyrillic",
)


@pytest.mark.parametrize("backend", BACKENDS)
def test_backend_roundtrip_and_schema(backend):
    method = TextOCRCVMethod()
    params = TextOCRParams.from_dict({"backend": backend, "language": "eng+rus"})
    assert TextOCRParams.from_dict(json.loads(json.dumps(params.to_dict()))) == params
    single = {p.name: p for p in method.get_params_schema(None)}
    step = {p.name: p for p in method.get_step_definition().params}
    assert single["backend"] == step["backend"]
    assert tuple(c.value for c in single["backend"].choices) == BACKENDS
    assert method.get_default_params(None)["backend"] == "rapidocr_ppocrv6_small"
    assert method.get_step_definition().default_params["backend"] == "rapidocr_ppocrv6_small"
    assert method.get_default_params(None)["preprocess"] == "none"
    assert TextOCRParams().backend == TextOCRParams.from_dict({}).backend == "rapidocr_ppocrv6_small"
    assert TextOCRParams().preprocess == TextOCRParams.from_dict({}).preprocess == "none"
    from screen_selector.cv.pipeline.models import (
        PipelineSpec, new_step, serialize_pipeline_spec, deserialize_pipeline_spec,
    )
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        GraphSpec, serialize_graph_spec, deserialize_graph_spec,
    )
    authored = {"backend": backend}
    pipeline = PipelineSpec(steps=[new_step("text_ocr", authored)])
    assert deserialize_pipeline_spec(serialize_pipeline_spec(pipeline)).steps[0].params["backend"] == backend
    graph = GraphSpec(nodes=[build_graph_node("text_ocr", params=authored)], cv_mode="general")
    assert deserialize_graph_spec(serialize_graph_spec(graph)).nodes[0].params["backend"] == backend
    for name in ("psm", "oem", "dpi", "language"):
        assert "Tesseract" in single[name].help


def test_schema_editor_selects_and_serializes_backend(qtbot):
    from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
    from tests.settings_test_double import MutableSettingsTestDouble

    class Settings(MutableSettingsTestDouble):
        values = {}
        def get_setting(self, key, default=None, expected_type=None):
            return self.values.get(key, default)

    panel = QWidget()
    qtbot.addWidget(panel)
    panel.settings_manager = Settings()
    panel.mw = SimpleNamespace(settings_manager=panel.settings_manager)
    panel.execution_context = SimpleNamespace(method_catalog_mode="general")
    panel._method_params_by_mode = {}
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode("Text / OCR")
    combo = editor.findChild(QComboBox, "cvParam_backend")
    assert combo is not None
    assert combo.count() == 4
    assert combo.currentData() == "rapidocr_ppocrv6_small"
    assert editor.get_params()["preprocess"] == "none"
    for backend in BACKENDS:
        combo.setCurrentIndex(combo.findData(backend))
        assert editor.get_params()["backend"] == backend
    editor.retranslate_ui()
    assert editor.get_params()["backend"] == BACKENDS[-1]
    assert editor.parameter_widget("backend").currentData() == BACKENDS[-1]


def test_runtime_info_routes_to_managed_neural_component(qtbot):
    widget = OCRRuntimeInfo()
    qtbot.addWidget(widget)
    with qtbot.waitSignal(widget.dependency_requested) as signal:
        qtbot.mouseClick(widget.open_button, Qt.MouseButton.LeftButton)
    assert signal.args == ["ocr.neural.runtime"]
    widget.retranslate_ui()
    assert "CPU" in widget.description.text()
    assert "RU/EN" in widget.description.text()
    assert "Text / OCR" in widget.description.text()


@pytest.mark.parametrize("code", ["ocr_backend_unavailable", "ocr_backend_invalid"])
def test_backend_errors_are_actionable_user_configuration(code):
    metrics = {"error": "Selected OCR backend cannot run", "error_code": code,
               "ocr_dependency": "ocr.neural.runtime"}
    result = _ocr_result_from_payload(mask=None, contours=[], metrics=metrics, preview=None)
    assert result.status is CVResultStatus.USER_CONFIG_ERROR
    assert result.issues[0].code == code
    assert result.metrics["ocr_dependency"] == "ocr.neural.runtime"


def test_unavailable_dialog_repairs_selected_component(qtbot, monkeypatch):
    from screen_selector.cv.methods.text_ocr import method as module
    from ui_common import non_blocking_dialogs
    panel = QWidget()
    qtbot.addWidget(panel)
    dialogs = []
    actions = []
    monkeypatch.setattr(non_blocking_dialogs, "show_non_blocking_action_message",
                        lambda dialog, callbacks: dialogs.append((dialog, callbacks)))
    monkeypatch.setattr(module, "open_runtime_dependency_settings_from_panel",
                        lambda panel, component, **kwargs: actions.append(component))
    TextOCRCVMethod()._show_backend_error(panel, {
        "error": "Runtime missing", "error_code": "ocr_backend_unavailable",
        "ocr_dependency": "ocr.neural.runtime",
    })
    dialog, callbacks = dialogs[0]
    assert "ocr.neural.runtime" in dialog.informativeText()
    assert "Компоненты и среды" in dialog.informativeText()
    next(iter(callbacks.values()))()
    assert actions == ["ocr.neural.runtime"]
