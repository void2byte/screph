"""A new project never replaces another saved project without the user's word."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, QTranslator
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QWidget,
)

from screen_selector.selector.application import (
    project_name_prompt,
    project_save_flow_service as save_flow,
)
from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
from screen_selector.selector.application.save_profile_service import (
    SAVE_SCOPE_ASK,
    SAVE_SCOPE_CURRENT,
    SAVE_SCOPE_SUBPROJECT,
    get_default_save_profile,
    save_profile_to_dict,
)
from screen_selector.selector.persistence.result_project_adapter import (
    SOURCE_PROJECT_DIR_NAME,
    migrate_existing_project,
    paths_for_result_project,
)
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.metadata_store import ProjectMetadataStore
from tests.project_state_test_double import ProjectStateRecorder
from tests.test_canvas_object_display_mode import _source, canvas  # noqa: F401
from tests.test_selector_save_profile import prepared_python_environment  # noqa: F401

QUESTION = "projectNameOccupied"
SCOPES = [SAVE_SCOPE_CURRENT, SAVE_SCOPE_SUBPROJECT, SAVE_SCOPE_ASK]


def _saved(root: Path, name: str, *, folder: str = "") -> Path:
    """A finished project as Save leaves it: a source project behind its entry."""
    paths = paths_for_result_project(root / (folder or name), name)
    migrate_existing_project(paths, language_code="ru_RU")
    paths.source_project_path.write_text(
        json.dumps({"json_role": "canonical_project", "project_info": {"name": name}}),
        encoding="utf-8")
    paths.result_project_path.write_text(json.dumps({
        "json_role": "result_project", "schema_version": "1.0.0",
        "source_project_ref": f"{SOURCE_PROJECT_DIR_NAME}/{name}.json",
    }), encoding="utf-8")
    return paths.result_project_path


@pytest.fixture
def window(qtbot, tmp_path):
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.canvas_controller = SimpleNamespace(
        current_project_file_path=None, current_project_name=None,
        data_manager=SimpleNamespace(
            get_auto_save_filepath=lambda: str(tmp_path / "autosave" / "autosave_session.json")))
    return widget


@pytest.fixture
def names(monkeypatch):
    """Answers for the name prompt in order; an empty queue accepts the offer."""
    record = SimpleNamespace(offered=[], typed=[], labels=[])

    def get_text(_parent, _title, label, *, text=""):
        record.offered.append(text)
        record.labels.append(label)
        answer = record.typed.pop(0) if record.typed else text
        return (answer or "", answer is not None)

    monkeypatch.setattr(project_name_prompt, "QInputDialog", SimpleNamespace(getText=get_text))
    return record


@pytest.fixture
def questions(monkeypatch):
    """Press real buttons of the occupied-name question, one role per question."""
    record = SimpleNamespace(answers=[], texts=[])
    execute = QMessageBox.exec

    def answered(box):
        assert box.objectName() == QUESTION, box.text()
        record.texts.append("\n".join([box.windowTitle(), box.text(), box.informativeText(),
                                       *(button.text() for button in box.buttons())]))
        assert record.answers, "unexpected question: " + box.text()
        role = record.answers.pop(0)
        button = next(item for item in box.buttons() if box.buttonRole(item) == role)
        QTimer.singleShot(0, button.click)
        return execute(box)

    monkeypatch.setattr(QMessageBox, "exec", answered)
    return record


REPLACE = QMessageBox.ButtonRole.DestructiveRole
RENAME = QMessageBox.ButtonRole.AcceptRole
CANCEL = QMessageBox.ButtonRole.RejectRole


def _resolve(window, scope, root):
    return save_flow._resolve_save_location_for_profile(
        SimpleNamespace(main_window_ref=window),
        {**save_profile_to_dict(get_default_save_profile()), "save_scope": scope},
        default_project_dir=str(root), default_project_name="")


def _location(root, name):
    return str(root / name), name, str(root / name / f"{name}.json")


@pytest.mark.parametrize("scope", SCOPES)
def test_new_project_is_offered_a_free_name(window, names, questions, tmp_path, scope):
    _saved(tmp_path, "my_project")
    _saved(tmp_path, "project_1")

    assert _resolve(window, scope, tmp_path) == _location(tmp_path, "project_2")

    assert names.offered == ["project_2"]
    assert not questions.texts


@pytest.mark.parametrize("scope", SCOPES)
def test_typed_name_of_another_project_can_replace_it(window, names, questions, tmp_path, scope):
    _saved(tmp_path, "invoice")
    names.typed = ["invoice"]
    questions.answers = [REPLACE]

    assert _resolve(window, scope, tmp_path) == _location(tmp_path, "invoice")

    assert len(questions.texts) == 1 and "invoice" in questions.texts[0]


@pytest.mark.parametrize("scope", SCOPES)
def test_another_name_returns_to_the_prompt_until_the_name_is_free(
    window, names, questions, tmp_path, scope,
):
    _saved(tmp_path, "invoice")
    _saved(tmp_path, "report")
    names.typed = ["invoice", "report", "summary"]
    questions.answers = [RENAME, RENAME]

    assert _resolve(window, scope, tmp_path) == _location(tmp_path, "summary")

    # The rejected name comes back for editing instead of the first offer.
    assert names.offered == ["project_1", "invoice", "report"]
    assert not questions.answers


@pytest.mark.parametrize("scope", SCOPES)
def test_a_name_is_kept_as_typed(window, names, questions, tmp_path, scope):
    names.typed = [" Заказы смены (копия) "]
    assert _resolve(window, scope, tmp_path) == _location(tmp_path, "Заказы смены (копия)")


@pytest.mark.parametrize("scope", SCOPES)
def test_a_refused_name_comes_back_with_the_reason(window, names, questions, tmp_path, scope):
    names.typed = ["Итог 1/2", "Итог 1.", "", "Итог 1"]
    assert _resolve(window, scope, tmp_path) == _location(tmp_path, "Итог 1")

    assert names.offered == ["project_1", "Итог 1/2", "Итог 1.", ""]
    first, characters, ending, empty = names.labels
    assert characters != first and "/" in characters and characters.endswith(first)
    assert "точкой" in ending and "Введите имя" in empty


@pytest.mark.parametrize("scope", SCOPES)
def test_cancel_saves_nothing(window, names, questions, tmp_path, scope):
    existing = _saved(tmp_path, "invoice")
    before = existing.read_bytes()
    names.typed = ["invoice"]
    questions.answers = [CANCEL]

    assert _resolve(window, scope, tmp_path) is None

    assert existing.read_bytes() == before


@pytest.mark.parametrize("locale", ["en_US", "zh_CN"])
def test_question_is_translated(window, names, questions, tmp_path, qapp, locale):
    _saved(tmp_path, "invoice")
    names.typed = ["invoice"]
    questions.answers = [CANCEL]
    translator = QTranslator()
    assert translator.load(str(Path(__file__).parents[1] / "i18n" / f"{locale}_auto.qm"))
    qapp.installTranslator(translator)
    try:
        assert _resolve(window, SAVE_SCOPE_CURRENT, tmp_path) is None
    finally:
        qapp.removeTranslator(translator)
    text = questions.texts[0].replace(str(tmp_path), "")
    assert "invoice" in text and not re.search("[а-яё]", text, re.IGNORECASE), text


def test_cancelled_second_prompt_cancels_the_save(window, names, questions, tmp_path):
    _saved(tmp_path, "invoice")
    names.typed = ["invoice", None]
    questions.answers = [RENAME]
    assert _resolve(window, SAVE_SCOPE_CURRENT, tmp_path) is None


def test_restored_autosave_asks_before_replacing_the_project_it_came_from(
    window, names, questions, tmp_path,
):
    _saved(tmp_path, "invoice")
    autosave = tmp_path / "autosave" / "autosave_session.json"
    autosave.parent.mkdir()
    autosave.write_text("{}", encoding="utf-8")
    window.canvas_controller.current_project_file_path = str(autosave)
    window.canvas_controller.current_project_name = "autosave_session"
    names.typed = ["invoice"]
    questions.answers = [CANCEL]

    assert _resolve(window, SAVE_SCOPE_CURRENT, tmp_path) is None
    assert len(questions.texts) == 1


@pytest.mark.parametrize("entry", ["descriptor", "source"])
def test_own_project_is_saved_again_without_any_question(window, names, questions, tmp_path, entry):
    own = _saved(tmp_path, "invoice")
    window.canvas_controller.current_project_file_path = str(
        own if entry == "descriptor" else own.parent / SOURCE_PROJECT_DIR_NAME / own.name)
    window.canvas_controller.current_project_name = "invoice"

    assert _resolve(window, SAVE_SCOPE_CURRENT, tmp_path) == _location(tmp_path, "invoice")

    assert not names.offered and not questions.texts


def _fill_save_options(name, *, subproject, seen=None):
    """Drive the real "always ask" dialog of a named project."""
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, QDialog) and not isinstance(dialog, QMessageBox)
    edit, box = dialog.findChild(QLineEdit), dialog.findChild(QCheckBox)
    if seen is not None:
        seen.append((edit.text(), box.isChecked()))
    if name is not None:
        edit.setText(name)
        box.setChecked(subproject)
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()


def test_always_ask_recognises_the_own_project_and_a_foreign_subproject(
    window, names, questions, tmp_path,
):
    own = _saved(tmp_path, "invoice")
    _saved(own.parent, "details")
    window.canvas_controller.current_project_file_path = str(own)
    window.canvas_controller.current_project_name = "invoice"

    QTimer.singleShot(0, lambda: _fill_save_options(None, subproject=False))
    assert _resolve(window, SAVE_SCOPE_ASK, tmp_path) == _location(tmp_path, "invoice")
    assert not questions.texts

    seen = []
    questions.answers = [RENAME]
    execute = QMessageBox.exec

    def second_dialog_after_the_question(box):
        QTimer.singleShot(50, lambda: _fill_save_options("details_2", subproject=True, seen=seen))
        return execute(box)

    QMessageBox.exec = second_dialog_after_the_question
    try:
        QTimer.singleShot(0, lambda: _fill_save_options("details", subproject=True))
        assert _resolve(window, SAVE_SCOPE_ASK, tmp_path) == _location(own.parent, "details_2")
    finally:
        QMessageBox.exec = execute
    # The rejected name and the subproject choice are still there to correct.
    assert seen == [("details", True)]


def test_the_save_options_window_stays_open_with_the_reason(window, names, questions, tmp_path):
    own = _saved(tmp_path, "invoice")
    window.canvas_controller.current_project_file_path = str(own)
    window.canvas_controller.current_project_name = "invoice"
    reasons = []

    def correct_the_name():
        dialog = QApplication.activeModalWidget()
        reason = dialog.findChild(QLabel, "projectNameRefusal")
        assert reason.isHidden()
        _fill_save_options("Смена?", subproject=False)
        reasons.append((dialog.isVisible(), reason.isVisible(), reason.text()))
        _fill_save_options("Смена 2", subproject=False)

    QTimer.singleShot(0, correct_the_name)
    assert _resolve(window, SAVE_SCOPE_ASK, tmp_path) == _location(tmp_path, "Смена 2")
    assert reasons[0][:2] == (True, True) and "?" in reasons[0][2]


def test_subproject_scope_asks_about_an_existing_subproject(window, names, questions, tmp_path):
    own = _saved(tmp_path, "invoice")
    _saved(own.parent, "details")
    _saved(tmp_path, "other")
    window.canvas_controller.current_project_file_path = str(own)
    window.canvas_controller.current_project_name = "invoice"

    names.typed = ["other"]
    assert _resolve(window, SAVE_SCOPE_SUBPROJECT, tmp_path) == _location(own.parent, "other")
    assert not questions.texts  # Taken elsewhere, free inside this project.

    names.typed = ["details"]
    questions.answers = [CANCEL]
    assert _resolve(window, SAVE_SCOPE_SUBPROJECT, tmp_path) is None
    assert len(questions.texts) == 1


def test_folder_of_a_project_with_another_file_name_is_occupied(window, names, questions, tmp_path):
    # Renaming or copying a project folder by hand keeps the file names inside.
    _saved(tmp_path, "invoice", folder="backup")
    names.typed = ["backup"]
    questions.answers = [CANCEL]
    assert _resolve(window, SAVE_SCOPE_CURRENT, tmp_path) is None


def test_ordinary_folder_without_a_project_does_not_ask(window, names, questions, tmp_path):
    (tmp_path / "robot").mkdir()
    (tmp_path / "robot" / "main.py").write_text("print()", encoding="utf-8")
    names.typed = ["robot"]
    assert _resolve(window, SAVE_SCOPE_CURRENT, tmp_path) == _location(tmp_path, "robot")
    assert not questions.texts


def test_save_with_a_chosen_output_uses_the_same_check(
    window, names, questions, tmp_path, monkeypatch,
):
    _saved(tmp_path, "my_pyautogui_project")
    destinations = []
    monkeypatch.setattr(save_flow, "save_with_current_profile",
                        lambda _handler, **kwargs: destinations.append(kwargs["destination"]) or True)
    handler = SimpleNamespace(main_window_ref=window)

    assert save_flow.save_with_strategy(handler, None, default_project_dir=str(tmp_path),
                                        default_project_name="my_pyautogui_project")
    assert names.offered == ["project_1"]

    names.typed = ["my_pyautogui_project"]
    questions.answers = [CANCEL]
    assert not save_flow.save_with_strategy(handler, None, default_project_dir=str(tmp_path))
    assert destinations == [_location(tmp_path, "project_1")]


@pytest.fixture
def real_save(qtbot, canvas, monkeypatch, tmp_path, prepared_python_environment):  # noqa: F811
    """The production save flow and writer over a real Canvas."""
    controller = canvas.controller
    controller.canvas_layer_controller = CanvasLayerController(
        canvas_view=controller.view, canvas_controller=controller, parent=canvas.window)
    monkeypatch.setattr(save_flow, "_selected_ui_language", lambda _handler: "ru_RU")
    monkeypatch.setattr(save_flow, "get_save_strategy_for_profile", lambda *_a, **_k: SimpleNamespace(
        prepare_project=lambda *_args: True, get_success_message=lambda _context: "saved"))
    widget = canvas.window
    widget.canvas_controller = controller
    widget.settings_manager = canvas.owner.settings_manager
    widget.selection_manager = SimpleNamespace(get_all_elements_flat=lambda: [])
    widget.update_status_bar = lambda _text: None
    widget.mark_clean = widget.mark_dirty = widget.refresh_project_identity = lambda: None
    widget.project_state = ProjectStateRecorder()
    widget.info_panel_controller = SimpleNamespace(
        update_project_diagnostics=lambda *_args, **_kwargs: None)
    handler = SimpleNamespace(
        main_window_ref=widget, _validate_elements=lambda: True,
        _current_program_mode=lambda: "general")
    projects = tmp_path / "saved"

    def start_new():
        controller.data_manager.reset_for_new_project()
        controller.current_project_file_path = controller.current_project_name = None
        controller.set_image_source(_source())
        return controller.data_manager.current_project_id

    return SimpleNamespace(
        projects=projects, start_new=start_new, handler=handler,
        save=lambda: save_flow.save_with_current_profile(handler, default_project_dir=str(projects)),
        stored_id=lambda name: json.loads(
            (projects / name / SOURCE_PROJECT_DIR_NAME / f"{name}.json").read_text(encoding="utf-8")
        )["project_info"]["project_id"])


def test_second_new_project_does_not_overwrite_the_first(real_save, names, questions):
    first = real_save.start_new()
    assert real_save.save()
    assert real_save.save()  # The open project itself: no prompt and no question.
    second = real_save.start_new()
    assert real_save.save()

    assert first != second and len(names.offered) == 2
    assert names.offered[0] != names.offered[1]
    assert [real_save.stored_id(name) for name in names.offered] == [first, second]
    assert not questions.texts


def test_confirmed_replacement_really_saves_over_the_old_project(real_save, names, questions):
    names.typed = ["invoice", "invoice", "invoice"]
    first = real_save.start_new()
    assert real_save.save()

    second = real_save.start_new()
    questions.answers = [CANCEL]
    assert not real_save.save()
    assert real_save.stored_id("invoice") == first

    questions.answers = [REPLACE]
    assert real_save.save()
    assert real_save.stored_id("invoice") == second


def test_project_manager_offers_a_free_name_and_refuses_an_occupied_folder(
    qtbot, monkeypatch, tmp_path,
):
    from screen_selector.selector.project_io import dialog as manager

    root = tmp_path / "projects"
    _saved(root, "project_1")
    _saved(root, "invoice", folder="backup")
    dialog = ProjectManagerDialog(
        default_project_dir=str(root), history_store=ProjectHistoryStore(tmp_path / "history.json"),
        metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"))
    qtbot.addWidget(dialog)
    saved, refused, offered = [], [], []
    dialog.set_operation_handlers(open_project=lambda _path: False,
                                  save_project=lambda path: saved.append(path) and False)
    monkeypatch.setattr(manager.notifications, "critical", lambda *args: refused.append(args[1:]))
    answers = [None, "backup"]

    def get_text(*_args, text=""):
        offered.append(text)
        return answers.pop(0) or text, True

    monkeypatch.setattr(project_name_prompt, "QInputDialog", SimpleNamespace(getText=get_text))

    dialog._save_current_as_new()
    dialog._save_current_as_new()

    assert offered == ["project_2", "project_2"]
    assert saved == [str(root / "project_2" / "project_2.json")]
    assert len(refused) == 1
