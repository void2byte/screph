"""OCR last choice is owned by ordinary method params, separate from recipes."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QWidget

from screen_selector.cv.methods.text_ocr.gui import DEFAULT_OCR_BACKEND
from screen_selector.cv.methods.text_ocr.method import TextOCRCVMethod
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.methods.core.params_store import save_method_params
from screen_selector.cv.panel.settings_access import load_cv_panel_method_params_snapshot_for_panel
from screen_selector.cv.pipeline.models import PipelineSpec, new_step


class DiskSettings:
    """Explicit isolated backend; never attach the process-wide SettingsManager."""
    def __init__(self, path):
        self.path = path
        self.values = json.loads(path.read_text()) if path.exists() else {}
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        return deepcopy(self.values.get(key, default))

    def set_setting(self, key, value):
        self.values[key] = deepcopy(value)
        self.writes.append(key)
        self.path.write_text(json.dumps(self.values), encoding="utf-8")
        return True

    def update_settings(self, values):
        return all(self.set_setting(key, value) for key, value in values.items())


@pytest.fixture
def panel(qtbot, tmp_path):
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.mw = SimpleNamespace(settings_manager=DiskSettings(tmp_path / "settings.json"))
    widget.execution_context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    widget._method_params_by_mode = {}
    return widget


def _ordinary(panel, mode="general"):
    return load_cv_panel_method_params_snapshot_for_panel(panel).get(f"{mode}:Text / OCR", {})


def _seed(panel, backend="tesseract", **params):
    save_method_params(panel, "Text / OCR", {"backend": backend, **params}, cv_mode="general")


def test_last_choice_survives_mode_switch_recreation_and_restart(panel, qtbot):
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode("Text / OCR")
    assert editor.get_params()["backend"] == DEFAULT_OCR_BACKEND
    combo = editor.parameter_widget("backend")
    combo.setCurrentIndex(combo.findData("rapidocr_ppocrv5_cyrillic"))
    editor.set_mode("Edges")
    editor.set_mode("Text / OCR")
    assert editor.get_params()["backend"] == "rapidocr_ppocrv5_cyrillic"

    restarted = QWidget()
    qtbot.addWidget(restarted)
    restarted.mw = SimpleNamespace(settings_manager=DiskSettings(panel.mw.settings_manager.path))
    restarted.execution_context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    restarted._method_params_by_mode = {}
    recreated = MethodParamsEditor(restarted, include_auto_tune=False)
    recreated.set_mode("Text / OCR")
    assert recreated.parameter_widget("backend").currentData() == "rapidocr_ppocrv5_cyrillic"
    assert set(panel.mw.settings_manager.writes) == {"cv_panel.method_params"}


def test_new_defaults_read_ordinary_backend_but_preserve_explicit_recipes(panel):
    from screen_selector.cv.pipeline.registry import normalize_step_params
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    _seed(panel, "tesseract", conf_min=77, psm=11)
    method = TextOCRCVMethod()
    assert method.get_default_params(panel)["backend"] == "tesseract"
    assert method.get_authoring_defaults(panel, cv_mode="general")["backend"] == "tesseract"
    # Preferences seed only a new operation. Existing serialized params win.
    explicit = {"backend": "rapidocr_ppocrv6_tiny", "preprocess": "otsu"}
    assert normalize_step_params("text_ocr", explicit)["backend"] == explicit["backend"]
    assert build_graph_node("text_ocr", params=explicit).params["backend"] == explicit["backend"]
    assert method.get_authoring_defaults(panel, cv_mode="general")["conf_min"] == 40


def test_remember_backend_keeps_other_ordinary_params_and_mode_isolation(panel):
    _seed(panel, "tesseract", conf_min=77, psm=11, preprocess="otsu")
    method = TextOCRCVMethod()
    method.remember_authoring_params(panel, {"backend": "rapidocr_ppocrv6_tiny"}, cv_mode="general")
    assert _ordinary(panel) == {"backend": "rapidocr_ppocrv6_tiny", "conf_min": 77, "psm": 11, "preprocess": "otsu"}
    assert panel._method_params_by_mode["general:Text / OCR"] == _ordinary(panel)
    assert method.get_authoring_defaults(panel, cv_mode="gui_automation")["backend"] == DEFAULT_OCR_BACKEND
    before = deepcopy(panel.mw.settings_manager.values)
    method.remember_authoring_params(panel, {"conf_min": 4}, cv_mode="general")
    assert panel.mw.settings_manager.values == before


def test_unknown_preference_fails_explicitly_and_does_not_rewrite(panel):
    _seed(panel, "removed-backend")
    before = deepcopy(panel.mw.settings_manager.values)
    with pytest.raises(ValueError, match="removed-backend"):
        TextOCRCVMethod().get_authoring_defaults(panel, cv_mode="general")
    assert panel.mw.settings_manager.values == before


def test_trial_choice_is_isolated_from_ordinary_preference(panel):
    from screen_selector.cv.frame_trials.editor_scope import TrialEditorScope
    _seed(panel, "tesseract", conf_min=72)
    scope = TrialEditorScope(panel, lambda: None)
    scope._method_params = deepcopy(load_cv_panel_method_params_snapshot_for_panel(panel))
    scope.active = True
    panel.frame_trials = SimpleNamespace(editor_scope=scope)
    before = deepcopy(panel.mw.settings_manager.values)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode("Text / OCR")
    combo = editor.parameter_widget("backend")
    combo.setCurrentIndex(combo.findData("rapidocr_ppocrv6_tiny"))
    method = TextOCRCVMethod()
    method.remember_authoring_params(panel, {"backend": "rapidocr_ppocrv5_cyrillic"}, cv_mode="general")
    assert scope.load_method_params("general:Text / OCR")["backend"] == "rapidocr_ppocrv6_tiny"
    assert method.get_authoring_defaults(panel, cv_mode="general")["backend"] == "tesseract"
    assert panel.mw.settings_manager.values == before


def test_pipeline_add_uses_last_choice_and_committed_change_updates_slot(panel, qtbot, monkeypatch):
    from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
    from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import QuickAddNodeDialog
    _seed(panel, "tesseract", conf_min=72)
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    editor = PipelineEditor(panel)
    qtbot.addWidget(editor)
    def choose_ocr(dialog):
        dialog.search_edit.setText("type:text_ocr")
        assert dialog.list_widget.count(), dialog.details_label.text()
        assert dialog.add_button.isEnabled(), dialog.details_label.text()
        dialog.accept()
        return dialog.result()
    monkeypatch.setattr(QuickAddNodeDialog, "exec", choose_ocr)
    editor._on_add_step_clicked()
    step = editor.get_spec().steps[0]
    assert step.type == "text_ocr" and step.params["backend"] == "tesseract"
    editor._on_step_param_changed(step.id, "backend", "rapidocr_ppocrv6_tiny")
    assert _ordinary(panel) == {"backend": "rapidocr_ppocrv6_tiny", "conf_min": 72}
    # Hydrating an explicit old recipe does not become a new last choice.
    editor.hydrate_spec(PipelineSpec(steps=[new_step("text_ocr", {"backend": "tesseract"})]))
    assert _ordinary(panel)["backend"] == "rapidocr_ppocrv6_tiny"
    assert editor.get_spec().steps[0].params["backend"] == "tesseract"


def test_graph_add_and_accepted_settings_use_owner_preference(panel, qtbot):
    from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
    _seed(panel, "tesseract", conf_min=72)
    host = AdvancedCVMethodFlowHost(panel)
    qtbot.addWidget(host)
    host._add_node_type("text_ocr", position=(400, 200))
    node = next(node for node in host.get_graph_spec().nodes if node.node_type == "text_ocr")
    assert node.params["backend"] == "tesseract"
    dialog = host._create_node_settings_dialog(node.id)
    qtbot.addWidget(dialog)
    combo = dialog._param_widgets["backend"]
    assert isinstance(combo, QComboBox)
    combo.setCurrentIndex(combo.findData("rapidocr_ppocrv5_cyrillic"))
    assert _ordinary(panel)["backend"] == "tesseract", "Unaccepted settings cannot change the preference"
    assert dialog.commit_settings()
    assert _ordinary(panel) == {"backend": "rapidocr_ppocrv5_cyrillic", "conf_min": 72}
    assert host._find_node_by_id(node.id).params["backend"] == "rapidocr_ppocrv5_cyrillic"
    # Reapplying a dialog after only a title change must not overwrite a newer choice elsewhere.
    TextOCRCVMethod().remember_authoring_params(panel, {"backend": "rapidocr_ppocrv6_tiny"}, cv_mode="general")
    dialog._title_edit.setText("Renamed")
    assert dialog.commit_settings()
    assert _ordinary(panel)["backend"] == "rapidocr_ppocrv6_tiny"
