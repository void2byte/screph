"""Canvas test isolation must not start speech or leak its temporary setting."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from application_test_lab.canvas.scene import CanvasScene
from ui_common.combobox import set_combo_item_flags
from screen_selector.voice_annotation_settings import VOICE_ANNOTATION_AUTOSTART_SETTING_KEY


def test_canvas_choice_selects_requested_row_across_disabled_group_headers(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox
    from application_test_lab.canvas.creation import choose_combo

    combo = QComboBox()
    qtbot.addWidget(combo)
    for label, value in (("Objects", None), ("Element", "element"),
                         ("Features", None), ("Region", "feature_region")):
        combo.addItem(label, value)
        if value is None:
            set_combo_item_flags(combo, combo.count() - 1, Qt.ItemFlag.NoItemFlags)
    combo.show()
    activated = []
    combo.activated.connect(activated.append)
    choose_combo(combo, "feature_region")
    assert combo.currentData() == "feature_region"
    choose_combo(combo, "element")
    assert combo.currentData() == "element"
    assert activated == [3, 1]
    assert not combo.view().isVisible()


def test_canvas_scene_leaves_universal_through_select_before_shape(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QVBoxLayout, QWidget
    from application_test_lab.window_input import test_input
    from screen_selector.selector.ui.tools.panel import ToolsPanel

    class Settings:
        def get_setting(self, _key, default=None, expected_type=None):
            return default

    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    panel = ToolsPanel(host, settings_manager=Settings())
    layout.addWidget(panel)
    canvas = SimpleNamespace(mode=SimpleNamespace(value=""))
    panel.mode_changed.connect(
        lambda mode: setattr(canvas, "mode", SimpleNamespace(value=mode))
    )
    host.show()
    qtbot.waitExposed(host)
    universal = host.findChild(QAbstractButton, "ToolsPanelModeButton_universal")
    QTest.mouseClick(universal, Qt.MouseButton.LeftButton)
    assert canvas.mode.value == "universal"

    scene = CanvasScene.__new__(CanvasScene)
    scene.selector = host
    scene.canvas = canvas
    scene.view = host
    scene.input = test_input()
    scene._tool_panel_expansion = None
    scene.tool("create")

    assert canvas.mode.value == "create"
    assert host.findChild(QAbstractButton, "ToolsPanelShapeButton_rect").isChecked()
    assert not universal.isChecked()


@pytest.mark.parametrize("initial", [False, True])
@pytest.mark.parametrize("restore_fails", [False, True, "metrics"])
def test_canvas_fixture_restores_voice_preference_even_when_scene_cleanup_fails(
    qapp, monkeypatch, initial, restore_fails,
):
    values = {VOICE_ANNOTATION_AUTOSTART_SETTING_KEY: initial}

    def write(key, value):
        values[key] = value
        return True

    settings = SimpleNamespace(
        get_setting=lambda key, default, **kwargs: values.get(key, default), set_setting=write,
    )
    canvas = Mock(
        image_source=None, frame_action_state={}, elements_map={}, features_map={}, edges_map={},
        hidden_element_ids=set(), hidden_feature_ids=set(), hidden_edge_ids=set(),
        render_metrics=SimpleNamespace(samples=()), _render_revision=0,
    )
    view = Mock(scale_factor=1.0, _active_context_menus=[])
    view.width.return_value, view.height.return_value = 800, 600
    selector = SimpleNamespace(canvas_controller=canvas, active_canvas_view=view,
                               project_undo_service=Mock(), settings_manager=settings,
                               cv_panel_widget=SimpleNamespace(_history_manager=make_history()))
    monkeypatch.setattr("application_test_lab.canvas.scene.capture_canvas_project_state", lambda _: {})
    restore = Mock(side_effect=RuntimeError("Restore failed") if restore_fails is True else None)
    monkeypatch.setattr("application_test_lab.canvas.scene.restore_canvas_project_state", restore)
    scene = CanvasScene(selector, SimpleNamespace())
    scene.prepare()
    assert values[VOICE_ANNOTATION_AUTOSTART_SETTING_KEY] is False
    if restore_fails == "metrics":
        canvas.render_metrics.samples = [SimpleNamespace(render_revision=1, stage="broken", duration_ms=float('nan'), accepted=True)]
    if restore_fails:
        with pytest.raises(ValueError if restore_fails == "metrics" else RuntimeError,
                           match="finite" if restore_fails == "metrics" else "Restore failed"):
            scene.close()
    else:
        scene.close()
    assert values[VOICE_ANNOTATION_AUTOSTART_SETTING_KEY] is initial
    restore.assert_called_once()
    assert selector.cv_panel_widget._history_manager.size == 1
    scene.close()  # Repeated cleanup must preserve the original preference too.
    assert values[VOICE_ANNOTATION_AUTOSTART_SETTING_KEY] is initial


def make_history():
    from screen_selector.cv.history.manager import HistoryManager, HistoryState
    manager = HistoryManager()
    manager.push(HistoryState(selection_element_id="1", mode="original"))
    return manager


def test_canvas_fixture_resets_real_current_authoring_owners(qtbot):
    from test_selector_canvas_selection_area_multi_selection import _make_controller

    canvas, view, _frame, _feature = _make_controller()
    qtbot.addWidget(view)
    canvas.set_mode("create")
    scene = CanvasScene.__new__(CanvasScene)
    scene.canvas = canvas
    original_ids = set(canvas.elements_map)
    scene.reset_transient_interaction()
    assert canvas.mode.value == "select"
    assert set(canvas.elements_map) == original_ids
    assert canvas.program_mode_transition_blocker() is None


def test_temporary_cv_history_cannot_cross_scenarios_with_reused_frame_ids(qapp):
    from screen_selector.cv.history.manager import HistoryState
    from application_test_lab.canvas.cv_history_fixture import CVHistoryFixture
    manager = make_history()
    original, index, context = manager._history[0], manager.current_index, manager._active_context
    fixture = CVHistoryFixture(manager)
    fixture.prepare()
    assert manager.restore_latest_for_selection("1") is None
    manager.push(HistoryState(selection_element_id="1", mode="Edges"))
    fixture.restore()
    assert manager._history == [original]
    assert manager._history[0] is original
    assert (manager.current_index, manager._active_context) == (index, context)
    fixture = CVHistoryFixture(manager)
    fixture.prepare()
    assert manager.restore_latest_for_selection("1") is None
    fixture.restore()
