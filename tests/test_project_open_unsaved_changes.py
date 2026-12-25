"""Every interactive way to open a project asks about unsaved work first."""

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from screen_selector.selector.actions import MainWindowActionHandler
from screen_selector.selector.application import project_file_service
from screen_selector.selector.project_io import service
from screen_selector.tray import routes
from tests.test_selector_project_io import _project_payload, _write_json
from ui_common.agent_dialogs import install_agent_dialogs

SAVE = QMessageBox.StandardButton.Save
DISCARD = QMessageBox.StandardButton.Discard
CANCEL = QMessageBox.StandardButton.Cancel


@pytest.fixture
def selector(qtbot, monkeypatch, tmp_path):
    """A Selector window with real dialogs and a recorded Canvas loader."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    window = QWidget()
    qtbot.addWidget(window)
    window.unsaved = True
    window.state = "idle"
    window.has_unsaved_project_changes = lambda: window.unsaved
    window.recording_state = lambda: SimpleNamespace(value=window.state)
    window.screen_capture_widget = SimpleNamespace(is_media_import_pending=lambda: False)
    window.selection_manager = SimpleNamespace(get_all_elements_flat=lambda: ["element"])
    window.settings_manager = SimpleNamespace(get_setting=lambda _key, default=None, *_args: default)
    window.update_status_bar = lambda _text: None
    window.mark_clean = lambda: setattr(window, "unsaved", False)
    window.refresh_project_identity = lambda: None
    current = tmp_path / "projects" / "current" / "current.json"
    current.parent.mkdir(parents=True)
    current.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
    window.canvas_controller = SimpleNamespace(
        current_project_file_path=str(current), current_project_name="current",
        features_map={}, _project_generation=0, load_project=Mock(return_value=True),
        data_manager=SimpleNamespace(
            current_project_id="current-id",
            get_auto_save_filepath=lambda: str(tmp_path / "autosave" / "autosave_session.json")))

    def save():
        window.unsaved = False
        return True

    window.save_project_for_update = Mock(side_effect=save)
    handler = SimpleNamespace(main_window_ref=window, default_save_dir=str(tmp_path / "projects"))
    window.action_handler = handler
    window.frame_service = SimpleNamespace(startup_pending=False)
    window.show()
    notices = Mock()
    monkeypatch.setattr("ui_common.notifications.warning", notices)
    monkeypatch.setattr("ui_common.notifications.critical", notices)
    target = tmp_path / "projects" / "other" / "other.json"
    target.parent.mkdir()
    target.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
    return SimpleNamespace(window=window, handler=handler, target=str(target), notices=notices,
                           load=window.canvas_controller.load_project, manager=None, tray=None)


def _open_from_manager(state, _monkeypatch):
    state.manager = service.open_project_manager(
        state.handler, default_project_dir=state.handler.default_save_dir)
    state.manager._open_project_path(state.target)


def _open_from_recent_menu(state, _monkeypatch):
    MainWindowActionHandler.open_project_path(state.handler, state.target)


def _open_from_file_dialog(state, monkeypatch):
    monkeypatch.setattr(service.QFileDialog, "getOpenFileName", lambda *_args: (state.target, ""))
    MainWindowActionHandler.open_project_file(state.handler)


def _open_from_file_service(state, monkeypatch):
    monkeypatch.setattr(project_file_service.QFileDialog, "getOpenFileName",
                        lambda *_args: (state.target, ""))
    project_file_service.load_elements(state.handler, state.handler.default_save_dir)


def _open_from_tray(state, _monkeypatch):
    state.tray = SimpleNamespace(
        show_selector_window=lambda: state.window, selector_window=state.window,
        show_notification=state.notices, _cleanup_started=False, _shutdown_admitted=False)
    routes.open_recent_project(state.tray, state.target)


ROUTES = [_open_from_manager, _open_from_recent_menu, _open_from_file_dialog,
          _open_from_file_service, _open_from_tray]


@pytest.fixture(params=ROUTES, ids=lambda route: route.__name__.removeprefix("_open_from_"))
def request_open(request, selector, monkeypatch):
    return lambda: request.param(selector, monkeypatch)


def _question():
    boxes = [widget for widget in QApplication.topLevelWidgets()
             if isinstance(widget, QMessageBox) and widget.isVisible()
             and widget.objectName() == "projectOpenDecision"]
    assert len(boxes) == 1, [widget.objectName() for widget in QApplication.topLevelWidgets()]
    return boxes[0]


def _no_question():
    return not any(widget.isVisible() and widget.objectName() == "projectOpenDecision"
                   for widget in QApplication.topLevelWidgets())


def test_unsaved_changes_are_asked_about_before_anything_is_replaced(selector, request_open):
    request_open()  # Returns with the question on screen: no nested event loop.

    selector.load.assert_not_called()
    question = _question()
    assert question.defaultButton() is question.button(CANCEL)
    question.button(CANCEL).click()

    selector.load.assert_not_called()
    selector.window.save_project_for_update.assert_not_called()
    assert selector.window.unsaved
    if selector.manager is not None:
        assert selector.manager.isVisible()  # Another project can still be chosen.


def test_discard_opens_the_chosen_project(selector, request_open):
    request_open()
    _question().button(DISCARD).click()

    selector.load.assert_called_once_with(selector.target)
    selector.window.save_project_for_update.assert_not_called()
    if selector.manager is not None:
        assert not selector.manager.isVisible()


def test_save_writes_the_current_project_first(selector, request_open):
    order = []
    selector.window.save_project_for_update.side_effect = (
        lambda: order.append("save") or selector.window.mark_clean() or True)
    selector.load.side_effect = lambda _path: order.append("load") or True
    request_open()
    _question().button(SAVE).click()
    assert order == ["save", "load"]


def test_unsuccessful_save_keeps_the_current_project(selector, request_open):
    selector.window.save_project_for_update.side_effect = lambda: False
    request_open()
    _question().button(SAVE).click()
    selector.window.save_project_for_update.assert_called_once_with()
    selector.load.assert_not_called()


def test_clean_project_opens_without_a_question(selector, request_open):
    selector.window.unsaved = False
    request_open()
    selector.load.assert_called_once_with(selector.target)
    assert _no_question()
    if selector.manager is not None:
        assert not selector.manager.isVisible()


@pytest.mark.parametrize("answer", [SAVE, DISCARD])
@pytest.mark.parametrize("change", ["project", "generation", "canvas"])
def test_answer_about_a_replaced_project_is_void(selector, request_open, answer, change):
    request_open()
    question = _question()
    canvas = selector.window.canvas_controller
    if change == "project":
        canvas.data_manager.current_project_id = "newer-id"
    elif change == "generation":
        canvas._project_generation += 1
    else:
        selector.window.canvas_controller = SimpleNamespace(**vars(canvas))
    question.button(answer).click()
    selector.load.assert_not_called()
    selector.window.save_project_for_update.assert_not_called()


@pytest.mark.parametrize("moment", ["before", "during"])
def test_recording_blocks_the_replacement(selector, request_open, moment):
    if moment == "before":
        selector.window.state = "recording"
        request_open()
        assert _no_question()
    else:
        request_open()
        selector.window.state = "recording"
        _question().button(DISCARD).click()
    selector.load.assert_not_called()
    selector.notices.assert_called_once()


def test_second_request_keeps_the_first_question_and_target(selector, request_open):
    request_open()
    first = _question()
    MainWindowActionHandler.open_project_path(selector.handler, "another-target")
    assert _question() is first
    first.button(DISCARD).click()
    selector.load.assert_called_once_with(selector.target)


@pytest.fixture
def restored(selector, tmp_path):
    """Startup restores the autosave as a clean document without a project file."""
    autosave = tmp_path / "autosave" / "autosave_session.json"
    autosave.parent.mkdir()
    autosave.write_text("{}", encoding="utf-8")
    selector.window.canvas_controller.current_project_file_path = str(autosave)
    selector.window.canvas_controller.current_project_name = "autosave_session"
    selector.window.unsaved = False
    return selector


def test_restored_autosave_is_asked_about_although_it_is_clean(restored, request_open):
    request_open()
    restored.load.assert_not_called()
    _question().button(CANCEL).click()
    restored.load.assert_not_called()


def test_cancelled_name_prompt_keeps_the_restored_work(restored, request_open):
    # A cancelled Save leaves the restored document as clean as it was.
    restored.window.save_project_for_update.side_effect = lambda: True
    request_open()
    _question().button(SAVE).click()
    restored.window.save_project_for_update.assert_called_once_with()
    restored.load.assert_not_called()


def test_restored_autosave_opens_another_project_after_save(restored, request_open, tmp_path):
    def save():
        named = tmp_path / "projects" / "project_1" / "project_1.json"
        named.parent.mkdir()
        named.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
        restored.window.canvas_controller.current_project_file_path = str(named)
        restored.window.canvas_controller.current_project_name = "project_1"
        return True

    restored.window.save_project_for_update.side_effect = save
    request_open()
    _question().button(SAVE).click()
    restored.load.assert_called_once_with(restored.target)


def test_empty_restored_autosave_is_not_asked_about(restored, request_open):
    restored.window.selection_manager.get_all_elements_flat = lambda: []
    request_open()
    restored.load.assert_called_once_with(restored.target)


@pytest.mark.parametrize("locale", ["en_US", "zh_CN"])
@pytest.mark.parametrize("state", ["changed", "never_saved", "recording"])
def test_texts_are_translated(selector, qapp, monkeypatch, locale, state):
    canvas = selector.window.canvas_controller
    if state == "never_saved":
        selector.window.unsaved, canvas.current_project_file_path = False, None
    elif state == "recording":
        selector.window.state = "recording"
    translator = QTranslator()
    assert translator.load(str(Path(__file__).parents[1] / "i18n" / f"{locale}_auto.qm"))
    qapp.installTranslator(translator)
    try:
        _open_from_recent_menu(selector, monkeypatch)
    finally:
        qapp.removeTranslator(translator)
    if state == "recording":
        texts = selector.notices.call_args.args[1:]
    else:
        box = _question()
        texts = [box.windowTitle(), box.text(), *(button.text() for button in box.buttons())]
        assert len(texts) == 5
        box.button(CANCEL).click()
    assert not re.search("[а-яё]", " ".join(texts), re.IGNORECASE), texts


def test_agent_answers_the_question_through_the_dialog_registry(selector, qapp, qtbot):
    """An agent's click on "Open" returns; the question is one more dialog it can answer."""
    _write_json(Path(selector.target), _project_payload("other"))
    registry = install_agent_dialogs(qapp)
    selector.manager = service.open_project_manager(
        selector.handler, default_project_dir=selector.handler.default_save_dir)
    assert selector.manager._select_entry_path(selector.target)

    def respond(dialog, text):
        row = next(item for item in registry.list_dialogs()["dialogs"]
                   if item["dialog_id"] == registry._ids[dialog])
        action = next(item["action_id"] for item in row["actions"] if item["text"] == text)
        receipt = registry.respond(row["dialog_id"], row["revision"], action)
        qtbot.waitUntil(lambda: registry.operation_status(receipt["operation_id"])["state"]
                        not in {"scheduled", "dispatching"}, timeout=5000)
        return registry.operation_status(receipt["operation_id"])

    assert respond(selector.manager, selector.manager.open_btn.text())["state"] == "dispatched"
    selector.load.assert_not_called()
    question = _question()
    assert respond(question, question.button(DISCARD).text())["state"] == "dispatched"
    selector.load.assert_called_once_with(selector.target)
