"""Recent projects follow the saves of a window; the recovery copy is known by its place."""

import ctypes
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from screen_selector.selector.application.recording_control import RecordingState
from screen_selector.selector.application import project_save_flow_service as save_flow
from screen_selector.selector.persistence.result_project_adapter import SOURCE_PROJECT_DIR_NAME
from screen_selector.selector.project_io import service
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.metadata_store import ProjectMetadataStore
from screen_selector.selector.project_io.models import PROJECT_KIND_AUTOSAVE, PROJECT_KIND_CANONICAL
from tests.test_canvas_object_display_mode import canvas  # noqa: F401
from tests.test_save_over_existing_project import _saved, names, questions, real_save  # noqa: F401
from tests.test_selector_project_io import _project_payload, _write_json
from tests.test_selector_save_profile import prepared_python_environment  # noqa: F401


@pytest.fixture(autouse=True)
def _own_recent_projects(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))


def _recent() -> list[tuple[str, Path]]:
    return [(row["name"], Path(row["path"])) for row in ProjectHistoryStore().entries()]


def _handler(projects: Path, recovery: Path, opened: Path | str = "", name: str = "any"):
    """A window that keeps its recovery copy in ``recovery`` and has ``opened`` open."""
    window = SimpleNamespace(
        has_unsaved_project_changes=lambda: False,
        settings_manager=SimpleNamespace(get_setting=lambda *_args: ""),
        selection_manager=SimpleNamespace(get_all_elements_flat=lambda: ["element"]),
        canvas_controller=SimpleNamespace(
            current_project_file_path=str(opened), current_project_name=name, features_map={},
            data_manager=SimpleNamespace(
                auto_save_base_dir=str(Path(recovery).parent),
                get_auto_save_filepath=lambda: str(recovery))))
    return SimpleNamespace(main_window_ref=window, default_save_dir=str(projects))


# The recovery copy.


@pytest.mark.parametrize("folder", ["projects/autosave_session", "copies/autosave", "autosave/mine"])
def test_a_project_named_like_the_recovery_copy_is_saved_in_place(tmp_path, folder):
    entry = _saved(tmp_path, "autosave_session", folder=folder)
    recovery = tmp_path / "projects" / "autosave" / "autosave_session.json"
    handler = _handler(tmp_path, recovery, entry, "autosave_session")

    assert save_flow.current_project_destination(handler) == (
        str(entry.parent), "autosave_session", str(entry))
    assert not save_flow.has_unsaved_work(handler)


def _short_name(path: Path) -> str:
    buffer = ctypes.create_unicode_buffer(600)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 600)
    return buffer.value


@pytest.mark.skipif(os.name != "nt", reason="Windows spellings of a path")
@pytest.mark.parametrize("spelling", [lambda path: str(path).upper(), _short_name], ids=["case", "short"])
def test_the_recovery_copy_is_known_in_any_spelling_of_its_folder(tmp_path, spelling):
    copy = _write_json(tmp_path / "a folder with a long name" / "autosave_session.json", _project_payload("x"))
    setting = spelling(copy.parent)
    if setting == str(copy.parent):
        pytest.skip("this volume keeps no short names")

    handler = _handler(tmp_path, Path(setting) / copy.name, copy)

    assert save_flow.current_project_destination(handler) is None


def _projects_around_the_recovery_copy(root: Path) -> tuple[Path, list[Path]]:
    recovery = _write_json(root / "autosave" / "autosave_session.json", _project_payload("AutoSave Session"))
    projects = [
        _write_json(root / folder / f"{name}.json", _project_payload(name))
        for folder, name in (
            ("autosave_session", "autosave_session"),
            ("team/autosave_session", "autosave_session"),
            ("autosave/by_hand/robot", "robot"),
        )
    ]
    return recovery, projects


def test_lists_mark_only_the_recovery_copy_of_the_window(tmp_path):
    root = tmp_path / "projects"
    recovery, projects = _projects_around_the_recovery_copy(root)
    library = service.project_library(_handler(root, recovery))

    kinds = {Path(row["path"]): row["kind"] for row in library.list_projects()["entries"]}

    assert kinds == {recovery: PROJECT_KIND_AUTOSAVE, **dict.fromkeys(projects, PROJECT_KIND_CANONICAL)}
    assert library.inspect_project(path=str(projects[0]))["kind"] == PROJECT_KIND_CANONICAL


def test_the_project_window_never_saves_over_the_recovery_copy(qtbot, monkeypatch, tmp_path):
    root = tmp_path / "projects"
    recovery, projects = _projects_around_the_recovery_copy(root)
    dialog = ProjectManagerDialog(
        default_project_dir=str(root), library=service.project_library(_handler(root, recovery)),
        history_store=ProjectHistoryStore(), metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"))
    qtbot.addWidget(dialog)
    saved = []
    dialog.set_operation_handlers(open_project=lambda _path: False, save_project=lambda path: saved.append(path))
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)

    for path in (recovery, *projects):
        dialog._current_entry = dialog._new_scanner().entry_from_path(path)
        dialog._save_current_here()

    assert saved == [str(path) for path in projects]


# The recent projects.


@pytest.fixture
def saving(real_save, names, questions, monkeypatch):  # noqa: F811
    """The production save flow whose window tells the real project state."""
    from screen_selector.selector.application.project_state import ProjectStateService
    from screen_selector.selector.project_io.history_store import remember_saved_projects

    window = real_save.handler.main_window_ref
    window.action_handler = real_save.handler
    window.unsaved_changes = False
    window.frame_service = SimpleNamespace(startup_pending=False)
    window.recording_state = lambda: RecordingState.IDLE
    # The window of these tests has no frame panel; the frames are tested with a real one.
    monkeypatch.setattr(ProjectStateService, "_frames", lambda _service: ("timeline", 1))
    window.project_state = ProjectStateService(window, parent=window)
    window.refresh_project_identity = window.project_state.refresh
    remember_saved_projects(window.project_state)
    return real_save


def test_every_save_puts_the_project_on_top_once(saving, names):
    names.typed = ["Заказы смены", "second"]
    first, second = (
        (name, saving.projects / name / f"{name}.json") for name in ("Заказы смены", "second"))
    saving.start_new()
    assert saving.save()
    assert _recent() == [first]
    assert saving.save()
    assert _recent() == [first]

    saving.start_new()
    assert saving.save()
    assert _recent() == [second, first]


def test_a_project_on_disk_is_recent_even_when_its_result_was_not_built(saving, names, monkeypatch):
    names.typed = ["shot"]
    saving.start_new()
    with monkeypatch.context() as broken:
        broken.setattr(save_flow, "_validate_saved_automation_project", lambda *_args, **_kwargs: False)
        assert not saving.save()
    source = saving.projects / "shot" / SOURCE_PROJECT_DIR_NAME / "shot.json"
    assert json.loads(source.read_text(encoding="utf-8"))["project_info"]["name"] == "shot"
    assert _recent() == [("shot", source)]

    assert saving.save()
    assert _recent() == [("shot", saving.projects / "shot" / "shot.json")]


def test_one_project_is_one_entry_by_its_result_and_source_file(tmp_path):
    entry = _saved(tmp_path, "robot")
    source = entry.parent / SOURCE_PROJECT_DIR_NAME / entry.name
    store = ProjectHistoryStore()
    for path in (source, entry, source):
        store.record_project(path, "robot")
        assert _recent() == [("robot", path)]

    store.remove_project(entry)
    assert _recent() == []


def test_the_opened_recovery_copy_is_not_a_recent_project(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_update_after_open", lambda *_args: None)
    recovery, (named, *_others) = _projects_around_the_recovery_copy(tmp_path)
    handler = _handler(tmp_path, recovery)
    handler.main_window_ref.canvas_controller.load_project = Mock(return_value=True)

    assert service.open_project_path(handler, str(recovery))
    assert _recent() == []
    assert service.open_project_path(handler, str(named))
    assert _recent() == [("any", named)]
