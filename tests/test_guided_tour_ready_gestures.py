"""Current tool state must not add redundant input before the narrated action."""
from types import SimpleNamespace as NS

import pytest

from application_test_lab.guided_tour.steps_canvas import CanvasSteps
from application_test_lab.guided_tour.steps_cv import CVSteps


@pytest.mark.parametrize('rectangle_active', [True, False])
def test_region_uses_picker_activated_rectangle_without_repeating_its_click(rectangle_active):
    calls = []
    rectangle = NS(isChecked=lambda: rectangle_active)
    intent = object()
    bounds = (10, 20, 50, 60)
    subject = NS(id='feature')
    canvas = NS(features_map={}, elements_map={})
    scene = NS(canvas=canvas, subject=lambda *_: subject, bounds=lambda _: bounds)

    def choose(widget, value):
        assert widget is intent and value == 'feature_region'
        calls.append('intent')
        yield from ()

    def click(widget):
        assert widget is rectangle
        calls.append('rectangle')
        yield from ()

    def drag(start, end):
        assert (*start, *end) == bounds
        calls.append('outline')
        canvas.features_map[subject.id] = subject
        yield from ()

    ex = NS(_required=lambda _kind, name: intent if name.endswith('IntentCombo') else rectangle,
            _choose_widget=choose, _click_widget=click, _drag=drag, scene=scene,
            subjects={}, _add_evidence=lambda **_: None)
    list(CanvasSteps._create_region(ex, 'feature', 'feature', bounds))
    assert calls == (['intent', 'outline'] if rectangle_active else ['intent', 'rectangle', 'outline'])
    assert ex.subjects['feature'] is subject


def test_selected_cv_input_does_not_repeat_canvas_pointer_and_click():
    subject = NS(id='search')
    calls = []
    page = object()
    selector = NS(cv_panel_scroll=page, capture_tabs=NS(setCurrentWidget=lambda _: None))
    scene = NS(canvas=NS(selection_subject=subject), tool=lambda _: None)
    ex = NS(selector=selector, set_host=lambda _: None, scene=scene, subjects={'search': subject},
            _point_canvas=lambda *_: calls.append('point'), cursor=NS(click_pulse=lambda: calls.append('click')))
    list(CVSteps._select_case(ex, 'search'))
    assert calls == []


def test_canny_numeric_enter_commits_without_moving_to_another_field(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget
    from screen_selector.cv.methods.core.params_editor import MethodParamsEditor

    panel = QWidget()
    panel._method_params_by_mode = {}
    panel._mark_params_dirty = lambda: None
    panel.mw = NS(settings_manager=NS(
        get_setting=lambda key, default=None, expected_type=None:
        'general' if key == 'cv.app_mode' else default,
        set_setting=lambda *_: True))
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode('Edges')
    for key, value in [('threshold1', 45), ('threshold2', 135)]:
        spin = editor.parameter_widget(key)
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin.lineEdit(), str(value))
        QTest.keyClick(spin, Qt.Key.Key_Return)
        assert editor.get_params()[key] == value
    assert editor.get_params()['threshold1'] == 45
