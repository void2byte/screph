"""Version editing and graph interfaces through production Qt controls."""
import copy

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication

from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.composition_settings import GraphCompositionSettings
from screen_selector.cv.pipeline.method_graph_ui.composition_editor import GraphDefinitionEditor
from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
from screen_selector.cv.pipeline.method_graph_ui.models import graph_spec_semantic_digest


@pytest.mark.parametrize("kind", ["graph_input", "graph_subgraph", "roi_map", "graph_repeat"])
def test_composition_uses_typed_forms_and_retranslation_is_silent(qtbot, kind):
    node = build_graph_node(kind)
    dialog = AdvancedMethodNodeSettingsDialog(node)
    qtbot.addWidget(dialog)
    dialog.show()
    widget = dialog._control_widget
    assert isinstance(widget, GraphCompositionSettings) and dialog._generic_params_edit is None
    before = widget.get_params()
    signals = []
    widget.changed.connect(lambda: signals.append(True))
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.get_params() == before and signals == []
    assert dialog.width() <= 720
    assert all(control.accessibleName() for control in widget.widgets.values())
    if kind == "graph_repeat":
        assert not widget.stop_check.isEnabled()  # Default body does not pretend to provide values.


def test_exposed_gamma_override_changes_only_instance_and_copy_changes_identity(qtbot):
    node = build_graph_node("graph_subgraph")
    widget = GraphCompositionSettings(node.node_type, node.params)
    qtbot.addWidget(widget)
    widget.show()
    original = copy.deepcopy(node.params)
    widget.arguments["gamma"][0].set_value(1.7)
    assert widget.get_params()["arguments"]["gamma"] == 1.7
    assert widget.get_params()["definition"] == original["definition"]
    qtbot.mouseClick(widget.copy_btn, Qt.MouseButton.LeftButton)
    assert widget.get_params()["definition"]["id"] != original["definition"]["id"]
    assert widget.get_params()["arguments"]["gamma"] == 1.7
    assert node.params == original


def test_invalid_import_is_visible_and_never_silently_clamped(qtbot):
    params = build_graph_node("roi_map").params
    params["max_items"] = 9999
    widget = GraphCompositionSettings("roi_map", params)
    qtbot.addWidget(widget)
    widget.show()
    assert widget.error.isVisible()
    with pytest.raises(ValueError):
        widget.get_params()
    widget._edit_body()
    assert widget.error.isVisible()
    widget.reset()
    assert widget.get_params()["max_items"] == 100


def test_library_roundtrip_pins_exact_definition_and_keeps_existing_file(qtbot, tmp_path):
    node = build_graph_node("graph_subgraph")
    widget = GraphCompositionSettings(node.node_type, node.params)
    qtbot.addWidget(widget)
    record = widget.export_fragment(tmp_path)
    original = record.path.read_bytes()
    other = GraphCompositionSettings(node.node_type, build_graph_node(node.node_type).params)
    qtbot.addWidget(other)
    other.import_fragment(record.path)
    assert other.get_params()["binding"] == "reference"
    assert other.get_params()["definition"] == node.params["definition"]
    with pytest.raises(FileExistsError):
        widget.export_fragment(tmp_path)
    assert record.path.read_bytes() == original
    malformed = tmp_path / "not-an-object.json"
    malformed.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be an object"):
        other.import_fragment(malformed)


def test_body_editor_preserves_layout_version_and_publishes_parameter_change(qtbot, monkeypatch):
    from screen_selector.cv.pipeline import settings_access
    notices = []
    monkeypatch.setattr(settings_access, "_report_missing_backend_once", notices.append)
    definition = build_graph_node("graph_subgraph").params["definition"]
    dialog = GraphDefinitionEditor(definition)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not notices and dialog.host._panel is None
    dialog.host._favorite_node_types = {"preprocess_gamma"}
    dialog.host._persist_quick_add_preferences()
    local_store = dialog.host._settings_context.settings_manager
    assert local_store.get_setting("cv_panel.method_flow.favorite_node_types") == ["preprocess_gamma"]
    assert not notices
    graph = dialog.host.get_graph_spec()
    before = graph_spec_semantic_digest(graph)
    graph.nodes[0].position = (25, 45)
    dialog.host.set_graph_spec(graph)
    assert dialog.get_definition()["revision"] == definition["revision"]
    assert graph_spec_semantic_digest(graph) == before
    gamma = next(node for node in graph.nodes if node.id == "gamma")
    gamma.params["gamma"] = 1.5
    dialog.host.set_graph_spec(graph)
    revised = dialog.get_definition()
    assert revised["id"] == definition["id"] and revised["revision"] == 2
    assert revised["digest"] != definition["digest"]


def test_additional_actions_keep_chain_commands_hidden_in_nested_editor(qtbot):
    dialog = GraphDefinitionEditor(build_graph_node("graph_subgraph").params["definition"])
    qtbot.addWidget(dialog)
    dialog.show()
    host = dialog.host
    withheld = (host.resync_btn, host.apply_to_linear_btn, host.workspace_settings_btn, host.exportability_btn)
    for _ in range(2):
        qtbot.mouseClick(host._advanced_actions_btn, Qt.MouseButton.LeftButton)
        assert host.auto_layout_btn.isHidden() is not host._advanced_actions_btn.isChecked()
        assert all(button.isHidden() for button in withheld)


def test_interface_errors_remain_in_dialog_without_applying(qtbot):
    definition = build_graph_node("graph_subgraph").params["definition"]
    dialog = GraphDefinitionEditor(definition)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.tabs.setCurrentIndex(1)
    dialog.tables["outputs"].item(0, 0).setText("not a port")
    qtbot.mouseClick(dialog.buttons.button(dialog.buttons.StandardButton.Ok), Qt.MouseButton.LeftButton)
    assert dialog.isVisible() and dialog.error.text()
    assert dialog.result() != dialog.DialogCode.Accepted
    dialog.tables["outputs"].item(0, 0).setText("corrected_image")
    qtbot.mouseClick(dialog.buttons.button(dialog.buttons.StandardButton.Ok), Qt.MouseButton.LeftButton)
    assert dialog.result() == dialog.DialogCode.Accepted
    assert dialog.definition["outputs"][0]["key"] == "corrected_image"


def test_explicit_multi_output_ports_remain_separate_and_named(qtbot):
    from screen_selector.cv.pipeline.method_graph_ui.node_presentation import _build_display_port_entries
    from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import default_definition, definition_digest
    definition = default_definition("roi_map")
    definition["outputs"][0]["label"] = "Coverage reading"
    definition["digest"] = definition_digest(definition)
    node = build_graph_node("graph_subgraph", params={"definition": definition})
    entries = _build_display_port_entries(node, is_output=True)
    assert [entry["key"] for entry in entries] == ["values", "mask"]
    assert entries[0]["display_text"] == "Coverage reading"
    node = build_graph_node("python_code")
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphPortSpec
    node.outputs = (GraphPortSpec("image", "image"), GraphPortSpec("mask", "mask"))
    assert len(_build_display_port_entries(node, is_output=True)) == 2
