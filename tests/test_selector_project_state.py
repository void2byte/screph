"""One answer about the open project for the row, the title and the Save button."""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from screen_selector.selector.application.project_state import (
    ProjectPhase,
    ProjectState,
    ProjectStateService,
    project_name,
    state_explanation,
    state_phrase,
    titled_name,
)
from screen_selector.selector.application.recording_control import RecordingState
from screen_selector.selector.persistence.result_project_adapter import (
    SOURCE_PROJECT_DIR_NAME,
)

TODAY = date(2026, 12, 24)
NOON = datetime(2026, 12, 24, 14, 32)
STORED = ProjectState(name="Заказы смены", path="C:/work/Заказы смены.json",
                      stored_at=NOON, today=TODAY)


@pytest.mark.parametrize(("state", "title", "phrase", "semantic"), [
    (ProjectState(), "Без имени", "Пустой проект", "muted"),
    (ProjectState(has_content=True), "● Без имени", "Ещё не сохранён", "warning"),
    (ProjectState(name="autosave_session", recovered=True, has_content=True),
     "● Восстановленная работа", "Ещё не сохранён", "warning"),
    (ProjectState(name="autosave_session", recovered=True), "Без имени", "Пустой проект", "muted"),
    (STORED, "Заказы смены", "Сохранён в 14:32", "success"),
    (ProjectState(name="p", path="p.json", stored_at=NOON, today=date(2026, 12, 25)),
     "p", "Сохранён 24.12", "success"),
    (ProjectState(name="p", path="p.json", stored_at=NOON, today=date(2027, 1, 2)),
     "p", "Сохранён 24.12.2026", "success"),
    (ProjectState(name="p", path="p.json", modified=True), "● p", "Есть изменения", "warning"),
    (ProjectState(name="p", path="p.json", modified=True, saving=True),
     "● p", "Сохраняется…", "muted"),
    (ProjectState(name="p", path="p.json", modified=True, failure="Диск заполнен"),
     "! p", "Ошибка сохранения", "danger"),
    (ProjectState(name="p", path="p.json", file_missing=True, has_content=True),
     "! p", "Файл не найден", "danger"),
    (ProjectState(name="p", path="p.json", recording=True), "p", "Идёт запись кадров", "muted"),
    (ProjectState(opening=True), "", "Открывается…", "muted"),
])
def test_every_state_has_one_name_one_phrase_and_one_mark(state, title, phrase, semantic):
    assert titled_name(state) == title
    assert state_phrase(state) == phrase
    assert state.semantic == semantic


def test_the_explanation_says_what_is_at_stake():
    unsaved = ProjectState(has_content=True, today=TODAY)
    assert state_explanation(unsaved) == "Есть только в этом окне."
    copied = ProjectState(has_content=True, today=TODAY, recovery_at=NOON + timedelta(minutes=9))
    assert state_explanation(copied) == (
        "Есть только в этом окне и в копии для восстановления от 14:41.")
    modified = ProjectState(name="p", path="p.json", modified=True, stored_at=NOON,
                            today=date(2026, 12, 25))
    assert state_explanation(modified) == "Изменения не записаны с 24.12, 14:32.\np.json"
    failed = ProjectState(name="p", path="p.json", failure="Диск заполнен")
    assert state_explanation(failed) == "Диск заполнен\nНа диске прежняя запись.\np.json"
    assert "На диске" not in state_explanation(ProjectState(failure="Диск заполнен"))
    recording = ProjectState(recording=True)
    assert state_explanation(recording) == "Остановите запись, чтобы сохранить проект."


class _Clock:
    def __init__(self, now=NOON):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def opened(qtbot, tmp_path):
    """A window's owners without the window: canvas, history, frames, recording."""
    recovery = tmp_path / "autosave" / "autosave_session.json"
    manager = SimpleNamespace(
        get_auto_save_filepath=lambda: str(recovery), last_autosave_at=None)
    canvas = SimpleNamespace(
        current_project_file_path=None, current_project_name=None, _project_generation=1,
        data_manager=manager, features_map={}, canvas_view=None)
    timeline = SimpleNamespace(source_session=("timeline", 1))
    capture = SimpleNamespace(
        importing=False,
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=timeline)))
    capture.is_media_import_pending = lambda: capture.importing
    window = SimpleNamespace(
        canvas_controller=canvas, unsaved_changes=False, screen_capture_widget=capture,
        project_undo_service=SimpleNamespace(is_clean=True),
        frame_service=SimpleNamespace(startup_pending=False),
        recording=RecordingState.IDLE,
        elements=[],
    )
    window.recording_state = lambda: window.recording
    window.selection_manager = SimpleNamespace(get_all_elements_flat=lambda: window.elements)
    window.action_handler = SimpleNamespace(main_window_ref=window)
    clock = _Clock()
    service = ProjectStateService(window, now=clock)
    seen = []
    service.changed.connect(seen.append)

    def store(name, folder=tmp_path):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.json"
        path.write_text("{}", encoding="utf-8")
        os.utime(path, (clock.now.timestamp(),) * 2)
        canvas.current_project_file_path = str(path)
        canvas.current_project_name = name
        return path

    yield SimpleNamespace(window=window, canvas=canvas, service=service, seen=seen,
                          clock=clock, store=store, recovery=recovery, root=tmp_path,
                          capture=capture, timeline=timeline)
    service.deleteLater()


def test_the_service_follows_one_project_from_its_first_object_to_its_file(opened):
    window, service = opened.window, opened.service
    assert service.refresh().phase is ProjectPhase.EMPTY
    window.elements.append("frame")
    assert service.refresh().phase is ProjectPhase.UNSAVED

    service.save_started()
    assert service.state.phase is ProjectPhase.SAVING
    opened.store("Заказы смены")
    service.save_finished()
    assert service.state.phase is ProjectPhase.SAVED
    assert state_phrase(service.state) == "Сохранён в 14:32"

    window.unsaved_changes = True
    assert service.refresh().phase is ProjectPhase.MODIFIED
    window.unsaved_changes = False
    window.project_undo_service.is_clean = False  # the history alone also counts
    assert service.refresh().phase is ProjectPhase.MODIFIED
    window.project_undo_service.is_clean = True

    window.recording = RecordingState.PAUSED
    assert service.refresh().phase is ProjectPhase.RECORDING
    window.recording = RecordingState.IDLE
    assert service.refresh().phase is ProjectPhase.SAVED

    told = len(opened.seen)
    service.refresh()
    assert len(opened.seen) == told  # surfaces hear only about a difference


def test_a_failed_save_stays_visible_until_the_project_is_written_or_replaced(opened):
    service = opened.service
    opened.store("first")
    opened.window.unsaved_changes = True
    service.refresh()
    service.save_started()
    service.save_failed("Диск заполнен")
    assert service.state.failure == "Диск заполнен"
    assert service.state.mark == "!"

    service.save_started()
    service.save_finished()
    assert service.state.failure == ""

    service.save_failed("")
    assert service.state.failure  # a failure without a reason is still a failure
    opened.store("second")
    assert service.refresh().failure == ""


def test_a_failed_save_does_not_follow_into_the_next_empty_project(opened):
    service = opened.service
    opened.window.elements.append("frame")
    service.save_started()
    service.save_failed("Диск заполнен")
    assert service.state.phase is ProjectPhase.SAVE_FAILED

    opened.window.elements.clear()  # "New project": neither document has a path.
    opened.canvas._project_generation += 1
    opened.window.elements.append("frame of the new project")
    assert service.refresh().phase is ProjectPhase.UNSAVED


def test_a_failed_save_is_forgotten_once_nothing_is_unwritten(opened):
    window, service = opened.window, opened.service
    opened.store("p")
    window.unsaved_changes = True
    service.save_failed("Диск заполнен")
    assert service.state.phase is ProjectPhase.SAVE_FAILED
    window.unsaved_changes = False  # Undone back to the stored project.
    assert service.refresh().phase is ProjectPhase.SAVED
    window.unsaved_changes = True
    assert service.refresh().phase is ProjectPhase.MODIFIED

    window.unsaved_changes = False
    service.save_failed("Среда не подходит")  # An unchanged project was refused.
    assert service.state.phase is ProjectPhase.SAVED


def test_a_project_opened_again_shows_the_time_of_its_new_record(opened):
    path = opened.store("p")
    assert state_phrase(opened.service.refresh()) == "Сохранён в 14:32"
    written = opened.clock.now + timedelta(hours=2)  # By another window or an agent.
    os.utime(path, (written.timestamp(),) * 2)
    opened.canvas._project_generation += 1
    assert state_phrase(opened.service.refresh()) == "Сохранён в 16:32"


def test_a_recovery_copy_that_did_not_open_leaves_an_empty_window(opened):
    def unread():
        raise RuntimeError("the timeline was not restored")

    opened.canvas.data_manager._get_project_timeline_state = unread
    assert opened.service.refresh().phase is ProjectPhase.EMPTY

    opened.window.recording = RecordingState.RECORDING  # The frames are here, only unreadable yet.
    assert opened.service.refresh().mark == "●"
    opened.window.recording = RecordingState.IDLE
    opened.store("autosave_session", opened.recovery.parent)  # It opened without its frames.
    assert opened.service.refresh().phase is ProjectPhase.UNSAVED


def test_new_frames_of_a_stored_project_are_unwritten_work(opened, qtbot):
    service, timeline = opened.service, opened.timeline
    opened.store("p")
    service.frames_restored()
    assert service.state.phase is ProjectPhase.SAVED
    timeline.source_session = ("timeline", 2)
    service.frames_changed()
    qtbot.waitUntil(lambda: service.state.phase is ProjectPhase.MODIFIED, timeout=5000)
    assert service.has_unwritten_frames()

    service.save_started()
    service.save_finished()
    assert service.state.phase is ProjectPhase.SAVED
    assert not service.has_unwritten_frames()


def test_reading_the_frames_of_the_opened_project_is_not_a_change(opened, qtbot):
    service, timeline, capture = opened.service, opened.timeline, opened.capture
    opened.store("p")
    capture.importing = True
    service.frames_restored()
    timeline.source_session = ("timeline", 2)  # The reading replaces the frames.
    service.import_state_changed({"state": "committing"})
    assert service.refresh().phase is ProjectPhase.SAVED
    capture.importing = False
    timeline.source_session = ("timeline", 3)
    service.import_state_changed({"state": "ready"})
    assert service.refresh().phase is ProjectPhase.SAVED

    timeline.source_session = ("timeline", 4)  # The user imports a video.
    service.import_state_changed({"state": "ready"})
    qtbot.waitUntil(lambda: service.state.phase is ProjectPhase.MODIFIED, timeout=5000)

    opened.canvas._project_generation += 1  # The next project has not named its frames yet.
    assert service.refresh().phase is ProjectPhase.SAVED


def test_the_recovery_copy_is_work_without_a_project(opened):
    opened.store("autosave_session", opened.recovery.parent)
    opened.window.elements.append("frame")
    state = opened.service.refresh()
    assert state.recovered and not state.path
    assert project_name(state) == "Восстановленная работа"
    assert state.phase is ProjectPhase.UNSAVED

    # The same file name in the user's own folder is an ordinary project.
    opened.store("autosave_session", opened.root / "mine")
    state = opened.service.refresh()
    assert not state.recovered
    assert project_name(state) == "autosave_session"
    assert state.phase is ProjectPhase.SAVED


def test_a_result_file_and_its_source_are_the_same_project(opened):
    service = opened.service
    source = opened.store("p", opened.root / SOURCE_PROJECT_DIR_NAME)
    service.save_started()
    service.save_finished()
    seconds = service.state.store_seconds
    assert seconds is not None
    opened.clock.now += timedelta(hours=1)
    entry = opened.store("p")  # the file made from the source is written later
    state = service.refresh()
    assert state.path == str(entry) != str(source)
    assert state.store_seconds == seconds
    assert state_phrase(state) == "Сохранён в 14:32"


def test_a_file_that_disappeared_is_found_out_in_the_background(opened, qtbot):
    path = opened.store("p")
    opened.window.elements.append("frame")
    service = opened.service
    assert service.refresh().phase is ProjectPhase.SAVED
    path.unlink()
    service.check_record()
    qtbot.waitUntil(lambda: service.state.phase is ProjectPhase.FILE_MISSING, timeout=5000)
    assert service.state.mark == "!"

    path.write_text("{}", encoding="utf-8")
    service.check_record()
    qtbot.waitUntil(lambda: service.state.phase is ProjectPhase.SAVED, timeout=5000)


def test_an_answer_about_the_previous_file_is_ignored(opened, qtbot):
    path = opened.store("first")
    service = opened.service
    service.refresh()
    path.unlink()
    service.check_record()
    opened.store("second")
    service.refresh()
    qtbot.waitUntil(lambda: not service._checking, timeout=5000)
    assert service.state.phase is ProjectPhase.SAVED


def test_a_burst_of_canvas_signals_is_read_once(opened, qtbot):
    service = opened.service
    service.refresh()
    reads = []
    original = service._read
    service._read = lambda: reads.append(1) or original()
    opened.window.elements.append("frame")
    for _signal in range(20):
        service.content_changed()
    qtbot.waitUntil(lambda: service.state.phase is ProjectPhase.UNSAVED, timeout=5000)
    assert len(reads) == 1

    opened.store("p")
    service.refresh()
    reads.clear()
    service.content_changed()  # a project with a file is not described by its content
    qtbot.wait(20)
    assert not reads


def test_nothing_is_claimed_before_the_window_has_finished_starting(opened):
    opened.window.frame_service.startup_pending = True
    opened.window.elements.append("frame")
    assert opened.service.refresh().phase is ProjectPhase.OPENING
    assert titled_name(opened.service.state) == ""
