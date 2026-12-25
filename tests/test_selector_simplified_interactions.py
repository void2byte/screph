"""Simplified Selector actions retain locks, undo and explicit voice input."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from screen_selector.selector.application import element_action_service
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.main_window import MainWindow
from test_canvas_context_menu import scene, _open_menu


class Settings:
    def __init__(self, simplified):
        self.simplified = simplified

    def get_setting(self, key, default=None, expected_type=None):
        return self.simplified if key == "general.simplified_mode" else default


@pytest.mark.parametrize("simplified", [False, True])
@pytest.mark.parametrize("kind", ["element", "feature"])
def test_explicit_menu_delete_is_undoable_with_optional_confirmation(
    scene, qtbot, monkeypatch, simplified, kind
):
    canvas, _view, element, feature, history = scene
    monkeypatch.setattr(QApplication.instance(), "_screph_settings_manager", Settings(simplified), raising=False)
    canvas.main_window_logic.settings_manager = Settings(simplified)
    questions = []
    def reject(*args, **kwargs):
        questions.append(args)
        return QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, "question", reject)
    item = element if kind == "element" else feature
    subject = getattr(SelectionSubject, kind)(item.id)
    menu = _open_menu(qtbot, canvas, (12, 38) if kind == "element" else (62, 78), subject)
    action = next(action for action in menu.actions() if action.text() == "Удалить")
    action.trigger()
    menu.close()
    items = canvas.elements_map if kind == "element" else canvas.features_map
    assert (item.id in items) is not simplified
    assert len(questions) == (0 if simplified else 1)
    assert history.stack.count() == (1 if simplified else 0)
    if simplified:
        assert history.undo().ok
        assert item.id in items


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_locked_menu_delete_stays_blocked_in_simplified_mode(scene, qtbot, monkeypatch, kind):
    canvas, _view, element, feature, history = scene
    monkeypatch.setattr(QApplication.instance(), "_screph_settings_manager", Settings(True), raising=False)
    canvas.main_window_logic.settings_manager = Settings(True)
    item = element if kind == "element" else feature
    subject = getattr(SelectionSubject, kind)(item.id)
    canvas.locked_canvas_objects.add((subject.kind, item.id))
    menu = _open_menu(qtbot, canvas, (12, 38) if kind == "element" else (62, 78), subject)
    action = next(action for action in menu.actions() if action.text() == "Удалить")
    assert not action.isEnabled()
    action.trigger()
    menu.close()
    items = canvas.elements_map if kind == "element" else canvas.features_map
    assert item.id in items
    assert history.stack.count() == 0


@pytest.mark.parametrize("simplified", [False, True])
def test_delete_shortcut_routes_undoable_set_without_redundant_question(scene, monkeypatch, simplified):
    canvas, _view, element, feature, history = scene
    settings = Settings(simplified)
    monkeypatch.setattr(QApplication.instance(), "_screph_settings_manager", settings, raising=False)
    canvas.set_selection_set(element_ids=[element.id], feature_ids=[feature.id], reason="test")
    questions = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: questions.append(args) or QMessageBox.StandardButton.No)
    window = SimpleNamespace(canvas_controller=canvas, settings_manager=settings,
        info_panel_controller=SimpleNamespace(refresh_element_tree=lambda: None), update_status_bar=lambda message: None)
    element_action_service.delete_selected_element(SimpleNamespace(main_window_ref=window))
    assert (element.id in canvas.elements_map) is not simplified
    assert (feature.id in canvas.features_map) is not simplified
    assert len(questions) == (0 if simplified else 1)
    if simplified:
        assert history.stack.count() == 1
        assert history.undo().ok
        assert element.id in canvas.elements_map
        assert feature.id in canvas.features_map


@pytest.mark.parametrize("simplified", [False, True])
def test_automatic_voice_prompt_respects_mode_but_manual_voice_remains(qtbot, simplified):
    calls = []
    host = SimpleNamespace(settings_manager=Settings(simplified),
        ui_manager=SimpleNamespace(start_voice_annotation=lambda **kwargs: calls.append(kwargs)))
    MainWindow.on_voice_annotation_requested_on_canvas(host, "target")
    if simplified:
        QApplication.processEvents()
        assert not calls
    else:
        qtbot.waitUntil(lambda: bool(calls))
        # The automatic prompt starts on the next Qt turn, after the gesture unwinds.
        assert calls == [{"preferred_element_id": "target", "defer_ms": 0}]
    calls.clear()
    MainWindow._start_voice_annotation_safe(host, preferred_element_id="target")
    assert calls == [{"preferred_element_id": "target"}]


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_closing_manual_delete_confirmation_preserves_objects(scene, qtbot, monkeypatch, kind):
    canvas, _view, element, feature, history = scene
    monkeypatch.setattr(QApplication.instance(), "_screph_settings_manager", Settings(True), raising=False)
    canvas.main_window_logic.settings_manager = Settings(False)
    questions = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: questions.append(args) or QMessageBox.StandardButton.NoButton)
    item = element if kind == "element" else feature
    subject = getattr(SelectionSubject, kind)(item.id)
    menu = _open_menu(qtbot, canvas, (12, 38) if kind == "element" else (62, 78), subject)
    next(action for action in menu.actions() if action.text() == "Удалить").trigger()
    menu.close()
    items = canvas.elements_map if kind == "element" else canvas.features_map
    assert item.id in items
    assert history.stack.count() == 0
    assert len(questions) == 1


def test_menu_uses_standalone_owner_simplified_preference(scene, qtbot, monkeypatch):
    canvas, _view, element, _feature, history = scene
    monkeypatch.setattr(QApplication.instance(), "_screph_settings_manager", Settings(False), raising=False)
    canvas.main_window_logic.settings_manager = Settings(True)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: pytest.fail("Owner mode must suppress the confirmation"))
    menu = _open_menu(qtbot, canvas, (12, 38), SelectionSubject.element(element.id))
    next(action for action in menu.actions() if action.text() == "Удалить").trigger()
    menu.close()
    assert element.id not in canvas.elements_map
    assert history.undo().ok
    assert element.id in canvas.elements_map
