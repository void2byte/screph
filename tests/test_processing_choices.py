"""Real presentation gestures over the main processing owner, with modal answers."""
from types import SimpleNamespace
import pytest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from application_test_lab.demo_choices import choose_combo
from application_test_lab.dialog_guard import LiveDialogGuard
from application_test_lab.processing_choices import add_method, choose_method, choose_view
from application_test_lab.processing_decisions import confirm_replacement
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, get_current_algo_ui_mode
from screen_selector.cv.pipeline.models import serialize_pipeline_spec
from test_cv_method_selection import panel
from test_demo_choice_recovery import _Cursor, _run


@pytest.fixture
def presentation(panel, tmp_path):
    cursor = _Cursor(panel)
    timing = SimpleNamespace(before_click=.001, click_hold=.001, feedback=.001,
                             pointer_move=.001, key_hold=.001, key_feedback=.001)
    guard = LiveDialogGuard(tmp_path, parent=panel)
    guard.start()
    presenter = SimpleNamespace(host=panel, cursor=cursor, timing=timing,
                                parameters={}, done=False, cancel_requested=False,
                                context=SimpleNamespace(dialog_guard=guard))
    presenter._settle = lambda _seconds: None

    def set_host(host):
        presenter.host = host
        cursor.set_host(host)

    def move(_target):
        yield None

    presenter.set_host = set_host
    yield presenter, move
    guard.close()
    assert not guard.records


def test_presentation_adds_from_one_open_catalog_and_switches_the_same_scheme(panel, qtbot, presentation):
    presenter, move = presentation
    _run(qtbot, choose_method(presenter, panel, "Edges", move=move))
    assert get_current_algo_ui_mode(panel) == "single_method"
    _run(qtbot, add_method(presenter, panel, "Color", move=move, keep_open=True))
    popup = panel.single_method_box.view().window()
    assert popup.isVisible()
    _run(qtbot, add_method(presenter, panel, "Edges", move=move, keep_open=True))
    assert panel.single_method_box.view().window() is popup and popup.isVisible()
    assert [step.type for step in panel.pipeline_editor.get_spec().steps] == ["canny", "hsv_mask", "canny"]
    panel.single_method_box.hidePopup()
    before = serialize_pipeline_spec(panel.pipeline_editor.get_spec())
    _run(qtbot, choose_view(presenter, panel, "pipeline_graph", move=move))
    assert panel.processing_view_tabs.currentIndex() == 1
    _run(qtbot, choose_view(presenter, panel, "pipeline_linear", move=move))
    assert serialize_pipeline_spec(panel.pipeline_editor.get_spec()) == before
    assert panel.mode_box.isHidden()


def test_presentation_replacement_answers_native_confirmation_without_manual_clicks(panel, qtbot, presentation):
    presenter, move = presentation
    _run(qtbot, choose_method(presenter, panel, "Edges", move=move))
    _run(qtbot, add_method(presenter, panel, "Color", move=move))
    editor = panel.pipeline_editor.linear_editor
    step_id = editor.get_spec().steps[1].id
    card = editor.step_presentation_widget(step_id)
    qtbot.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    with confirm_replacement(presenter):
        _run(qtbot, choose_combo(presenter, panel.single_method_box, "AdaptiveThreshold",
            move=move, role=MODE_KEY_ROLE,
            accepted=lambda: editor.get_spec().steps[1].type == "adaptive_threshold"))
    assert editor.get_spec().steps[1].id == step_id
    assert presenter.host is panel and presenter.cursor.parentWidget() is panel
    assert QApplication.activeModalWidget() is None


def test_presentation_returns_from_graph_to_single_method_using_actual_owner_mode(panel, qtbot, presentation):
    presenter, move = presentation
    _run(qtbot, choose_method(presenter, panel, "Edges", move=move))
    _run(qtbot, add_method(presenter, panel, "Color", move=move))
    _run(qtbot, choose_view(presenter, panel, "pipeline_graph", move=move))
    original = serialize_pipeline_spec(panel.pipeline_editor.get_spec())
    _run(qtbot, choose_method(presenter, panel, "Edges", move=move))
    assert get_current_algo_ui_mode(panel) == "single_method"
    assert panel.single_method_box.currentData(MODE_KEY_ROLE) == "Edges"
    assert serialize_pipeline_spec(panel.pipeline_editor.get_spec()) == original


def test_processing_story_uses_operation_gestures_and_paired_scene_speech():
    from application_test_lab.guided_tour.processing_panel_story import document
    from application_test_lab.guided_tour.scenario import validate
    story = document()
    validate(story)
    scene = next(item for item in story["steps"] if item["id"] == "GT-902")
    assert scene["duration_s"] == scene["website_s"]
    assert scene["narration"] == scene["website_narration"]
    assert "Больше не спрашивать" in scene["narration"]
    assert any(path.endswith("method_selection.py") for path in scene["sources"])
