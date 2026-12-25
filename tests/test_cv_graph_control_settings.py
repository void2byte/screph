import os
from pathlib import Path
import pytest

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node, get_graph_node_authoring_catalog
from screen_selector.cv.pipeline.method_graph_ui.control_settings import GraphControlSettings
from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import QuickAddNodeDialog


def test_value_form_preserves_false_null_zero_and_retranslates(qtbot):
    widget = GraphControlSettings("condition_value", {"operator": "eq", "expected": False})
    qtbot.addWidget(widget)
    assert widget.get_params()["expected"] is False
    combo = widget.widgets["expected_type"]
    combo.setCurrentIndex(combo.findData("null"))
    assert widget.get_params()["expected"] is None
    combo.setCurrentIndex(combo.findData("number"))
    widget.widgets["expected"].setText("0")
    assert widget.get_params()["expected"] == 0
    widget.widgets["path"].setText("/score")
    before = widget.get_params()
    QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.get_params() == before
    assert all(control.accessibleName() for control in widget.widgets.values())


def test_node_dialog_edits_condition_and_reset_without_raw_json(qtbot):
    dialog = AdvancedMethodNodeSettingsDialog(build_graph_node("condition_mask"))
    qtbot.addWidget(dialog)
    dialog.show()
    widget = dialog._control_widget
    assert dialog._generic_params_edit is None
    with qtbot.waitSignal(dialog.settings_changed):
        widget.widgets["threshold"].setValue(23.5)
    assert dialog.get_result()[2] == {"operator": "ge", "threshold": 23.5}
    with qtbot.waitSignal(dialog.settings_changed):
        dialog._reset_to_defaults()
    assert dialog.get_result()[2]["threshold"] == 1.0
    assert dialog.width() >= dialog.minimumSizeHint().width()
    for control in widget.widgets.values():
        assert control.isVisible()
        assert widget.rect().contains(control.geometry().center())
    destination = os.environ.get("CV_GRAPH_UI_EVIDENCE_DIR")
    if destination:
        path = Path(destination)
        path.mkdir(parents=True, exist_ok=True)
        assert dialog.grab().save(str(path / "mask-condition-settings.png"))


def test_conditions_are_discoverable_by_data_kind_and_task(qtbot):
    dialog = QuickAddNodeDialog(list(get_graph_node_authoring_catalog().items()))
    qtbot.addWidget(dialog)
    dialog.search_edit.setText("условие out:bool")
    kinds = {dialog.list_widget.item(index).data(256) for index in range(dialog.list_widget.count())}
    assert {"condition_mask", "condition_value", "condition_text", "condition_detections"} <= kinds


def test_existing_structural_nodes_explain_behavior_without_json(qtbot):
    for node_type in ("if_image", "merge_mask", "merge_image", "result_output", "const_bool"):
        dialog = AdvancedMethodNodeSettingsDialog(build_graph_node(node_type))
        qtbot.addWidget(dialog)
        assert dialog._control_widget is not None
        assert dialog._generic_params_edit is None
        assert dialog._control_widget.help_label.text()
        assert dialog.get_result()[2] == ({"value": False} if node_type == "const_bool" else {})


@pytest.mark.parametrize("threshold", ["bad", 10**400, float("nan")])
def test_invalid_imported_condition_remains_repairable(qtbot, threshold):
    widget = GraphControlSettings("condition_mask", {"threshold": threshold})
    qtbot.addWidget(widget)
    assert not widget.error_label.isHidden()
    with pytest.raises(ValueError):
        widget.get_params()
    widget.reset()
    assert widget.get_params() == {"operator": "ge", "threshold": 1.0}
    assert widget.error_label.isHidden()
