from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.methods.core.schema import ParamDef, StepDefinition
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec
from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
from screen_selector.cv.pipeline.ui.step_settings_dialog import StepSettingsDialog
from screen_selector.shared.widgets.json_param_editor import JsonParamEditor, MAX_JSON_BYTES


def _type_json(qtbot, widget, text):
    widget.editor.setFocus()
    qtbot.keyClick(widget.editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClicks(widget.editor, text)


def test_invalid_json_draft_does_not_emit_or_replace_last_value(qtbot):
    initial = {"version": 1, "regions": []}
    widget = JsonParamEditor(initial)
    qtbot.addWidget(widget)
    widget.show()
    received = []
    widget.valueCommitted.connect(received.append)
    _type_json(qtbot, widget, '{"version":')
    qtbot.keyClick(widget.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert not widget.is_valid()
    assert not widget.error_label.isHidden()
    assert not widget.apply_button.isEnabled()
    assert widget.text() == '{"version":'
    assert widget.value() == initial
    assert received == []

    updated = {"version": 1, "regions": [{"name": "sample", "enabled": True}]}
    _type_json(qtbot, widget, '{"version":1,"regions":[{"name":"sample","enabled":true}]}')
    assert received == []
    qtbot.keyClick(widget.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert received == [updated]
    assert widget.value() == updated
    received[0]["regions"][0]["enabled"] = False
    assert widget.value() == updated  # Consumer edits cannot mutate widget authority.
    qtbot.mouseClick(widget.apply_button, Qt.MouseButton.LeftButton)
    assert len(received) == 1


@pytest.mark.parametrize("value", [{"v": False}, [1, "text", None], "text", 0, False, None])
def test_json_widget_preserves_native_saved_types(qtbot, value):
    widget = JsonParamEditor(value)
    qtbot.addWidget(widget)
    assert widget.value() == value and type(widget.value()) is type(value)
    assert widget.is_valid()


@pytest.mark.parametrize("draft", ['{"same":1,"same":2}', '{"v":NaN}', '{"v":1e400}',
                                 "[" * 18 + "0" + "]" * 18, '"' + "x" * MAX_JSON_BYTES + '"'],
                         ids=["duplicate", "nonfinite", "overflow", "depth", "bytes"])
def test_json_editor_rejects_nonfinite_duplicate_or_unbounded_input(qtbot, draft):
    widget = JsonParamEditor({"saved": True})
    qtbot.addWidget(widget)
    widget.set_draft_text(draft)
    widget.commit()
    assert not widget.is_valid()
    assert widget.value() == {"saved": True}
    assert widget.text() == draft


class _Panel(QWidget):
    def __init__(self):
        super().__init__()
        self._method_params_by_mode = {}
        self._params_dirty = False
        self.mw = SimpleNamespace(settings_manager=SimpleNamespace(
            get_setting=lambda key, default=None, **_kwargs: "general" if key == "cv.app_mode" else default,
            set_setting=lambda *_args: True))

    def _mark_params_dirty(self):
        self._params_dirty = True


def test_method_json_commit_persists_native_rules_and_preserves_invalid_draft_on_refresh(qtbot, monkeypatch):
    language = {"name": "Rules"}
    defaults = {"rules": {"version": 1, "regions": []}, "active": True}
    method = SimpleNamespace(step_type="json_test",
                             get_params_schema=lambda _panel: (
                                 ParamDef("rules", language["name"], "json", deepcopy(defaults["rules"])),
                                 ParamDef("active", "Active", "bool", True)),
                             get_default_params=lambda _panel: deepcopy(defaults))
    monkeypatch.setattr("screen_selector.cv.methods.core.params_editor.get_method", lambda *_args, **_kwargs: method)
    panel = _Panel()
    qtbot.addWidget(panel)
    panel._method_params_by_mode["general:JSON"] = {"rules": {"version": 1, "regions": [{"name": "stored"}]}}
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    QVBoxLayout(panel).addWidget(editor)
    editor.set_mode("JSON")
    panel.show()
    received = []
    editor.params_changed.connect(lambda mode, params: received.append((mode, params)))
    widget = editor._widgets["rules"]
    assert widget.value()["regions"] == [{"name": "stored"}]
    assert editor.parameter_widget("rules").objectName() == "cvParam_rules_input"
    _type_json(qtbot, widget, '{"version":')
    qtbot.keyClick(widget.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert received == []
    language["name"] = "Translated rules"
    editor.retranslate_ui()
    widget = editor._widgets["rules"]
    assert widget.text() == '{"version":' and not widget.is_valid()
    assert editor._form.labelForField(widget).text() == "Translated rules"
    assert editor.get_params()["rules"]["regions"] == [{"name": "stored"}]
    editor.update_params({"active": False})
    widget = editor._widgets["rules"]
    assert widget.text() == '{"version":' and not widget.is_valid()
    before = len(received)
    _type_json(qtbot, widget, '{"version":1,"regions":[{"name":"new"}]}')
    qtbot.keyClick(widget.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert len(received) == before + 1
    assert editor.get_params()["rules"]["regions"] == [{"name": "new"}]
    assert panel._method_params_by_mode["general:JSON"]["rules"] == editor.get_params()["rules"]
    assert panel._params_dirty


def test_step_json_editor_commits_through_owner_and_collects_last_valid_value(qtbot, monkeypatch):
    import screen_selector.cv.pipeline.registry as registry
    import screen_selector.cv.pipeline.ui.step_settings_dialog as dialogs

    default = {"version": 1, "regions": []}
    definition = StepDefinition(type="json_test", title="JSON", params=(ParamDef("rules", "Rules", "json", default),),
                                default_params={"rules": default})
    definitions = lambda **_kwargs: {"json_test": definition}
    monkeypatch.setattr(registry, "get_step_definitions_from_registry", definitions)
    monkeypatch.setattr(dialogs, "get_step_definitions_from_registry", definitions)
    monkeypatch.setattr(dialogs, "get_step_descriptors_from_registry", lambda **_kwargs: {})
    monkeypatch.setattr(dialogs, "get_step_title", lambda *_args, **_kwargs: "JSON")
    monkeypatch.setattr(dialogs, "analyze_pipeline_spec", lambda *_args: {})
    editor = QWidget()
    qtbot.addWidget(editor)
    editor._panel = _Panel()
    qtbot.addWidget(editor._panel)
    step = StepSpec(id="json-step", type="json_test", enabled=True, params={"rules": {"version": 1, "regions": [{"name": "saved"}]}})
    editor._get_step_by_id = lambda identity: step if identity == step.id else None
    editor.get_spec = lambda: PipelineSpec(steps=[step])
    commits = []

    def commit(identity, name, value):
        commits.append((identity, name, deepcopy(value)))
        step.params[name] = value

    editor._on_step_param_changed = commit
    dialog = StepSettingsDialog(editor, step)
    qtbot.addWidget(dialog)
    dialog.show()
    widget = dialog._widgets["rules"]
    before = deepcopy(step.params)
    _type_json(qtbot, widget, "{")
    qtbot.keyClick(widget.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert commits == [] and step.params == before
    assert dialog._collect_widget_params() == before
    dialog.retranslate_ui()
    assert widget.text() == "{" and not widget.is_valid()
    _type_json(qtbot, widget, '{"version":1,"regions":[{"name":"selected"}]}')
    qtbot.keyClick(widget.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert commits == [("json-step", "rules", {"version": 1, "regions": [{"name": "selected"}]})]
    assert dialog._collect_widget_params() == step.params


def test_runtime_language_change_retranslates_error_without_replacing_draft(qtbot, monkeypatch):
    widget = JsonParamEditor(["saved"])
    qtbot.addWidget(widget)
    widget.set_draft_text("[")
    monkeypatch.setattr(JsonParamEditor, "tr", lambda self, text: "translated:" + text)
    QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.error_label.text().startswith("translated:")
    assert widget.apply_button.text().startswith("translated:")
    assert widget.text() == "[" and widget.value() == ["saved"]


def test_graph_json_settings_roundtrip_and_invalid_draft_reject_save_without_mutation(qtbot, monkeypatch):
    import screen_selector.cv.pipeline.registry as registry
    import screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog as dialogs

    default = {"version": 1, "regions": []}
    definition = StepDefinition(type="json_test", title="JSON", params=(ParamDef("rules", "Rules", "json", default),),
                                default_params={"rules": default})
    definitions = lambda **_kwargs: {"json_test": definition}
    monkeypatch.setattr(registry, "get_step_definitions_from_registry", definitions)
    monkeypatch.setattr(dialogs, "get_step_definitions_from_registry", definitions)
    node = GraphNodeSpec(id="json-node", node_type="json_test", title="JSON",
                         params={"rules": {"version": 1, "regions": [{"name": "saved"}]}})
    dialog = AdvancedMethodNodeSettingsDialog(node)
    qtbot.addWidget(dialog)
    dialog.show()
    widget = dialog._param_widgets["rules"]
    original = deepcopy(node.params)
    assert dialog.get_result()[2] == original
    _type_json(qtbot, widget, '{"version":')
    with pytest.raises(ValueError, match="JSON"):
        dialog.get_result()
    assert node.params == original
    dialog.retranslate_ui()
    assert widget.text() == '{"version":' and not widget.is_valid()
    _type_json(qtbot, widget, '{"version":1,"regions":[{"name":"new","enabled":false}]}')
    expected = {"rules": {"version": 1, "regions": [{"name": "new", "enabled": False}]}}
    assert dialog.get_result()[2] == expected
    assert node.params == original  # The graph owns applying the dialog result.
    dialog._reset_to_defaults()
    assert widget.is_valid() and dialog.get_result()[2] == {"rules": default}


def test_method_json_scalar_boolean_is_not_discarded_as_equal_integer(qtbot, monkeypatch):
    method = SimpleNamespace(step_type="json_test",
                             get_params_schema=lambda _panel: (ParamDef("value", "Value", "json", 0),),
                             get_default_params=lambda _panel: {"value": 0})
    monkeypatch.setattr("screen_selector.cv.methods.core.params_editor.get_method", lambda *_args, **_kwargs: method)
    panel = _Panel()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    QVBoxLayout(panel).addWidget(editor)
    editor.set_mode("JSON scalar")
    panel.show()
    widget = editor._widgets["value"]
    _type_json(qtbot, widget, "false")
    qtbot.keyClick(widget.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert editor.get_params()["value"] is False
    assert panel._method_params_by_mode["general:JSON scalar"]["value"] is False
