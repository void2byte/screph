from __future__ import annotations

from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRunnable, QThreadPool
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from runtime.qt_jobs import _ACTIVE_JOBS
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_STATUS_VALID,
    MediaSourceSpec,
    MediaSourceValidation,
    MediaSourceValidationCancelled,
    validate_media_source_spec,
)
from screen_selector.capture.domain.media_source_history import MediaSourceHistoryStore
from screen_selector.capture.ui import media_source_picker as panel


@pytest.fixture
def picker_factory(monkeypatch, tmp_path, qtbot):
    dialogs = []
    monkeypatch.setattr(panel._MediaSourcePickerDialog, "_queue_thumbnail_loading", lambda *args: None)

    def create(**kwargs):
        dialog = panel._MediaSourcePickerDialog(
            "", history_store=MediaSourceHistoryStore(tmp_path / "history.json"), **kwargs
        )
        dialogs.append(dialog)
        return dialog

    yield create
    import shiboken6

    for dialog in dialogs:
        if shiboken6.isValid(dialog):
            dialog.close()
            qtbot.waitUntil(lambda: not dialog._validation_jobs.is_running)
            dialog.deleteLater()


@pytest.mark.parametrize("source_start", [0, 3])
def test_picker_preserves_distinct_placements_of_same_source(
    monkeypatch, qtbot, picker_factory, source_start,
):
    from screen_selector.capture.domain.temporal_identity import new_timeline_clip_id

    monkeypatch.setattr(
        panel, "validate_media_source_spec",
        lambda spec, **kwargs: MediaSourceValidation(
            spec=spec, status=SOURCE_STATUS_VALID, message="OK", frame_count=6,
        ),
    )
    first = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="frames", segment_frame_count=2)
    second = replace(first, clip_id=new_timeline_clip_id(), source_start_frame=source_start)
    dialog = picker_factory(initial_sources=[first, second])
    qtbot.waitUntil(lambda: not dialog._validation_jobs.is_running)
    assert dialog.source_list.count() == 2
    assert dialog.selected_sources() == [first, second]
    dialog._add_specs([first], validate=True)
    assert dialog.source_list.count() == 2
    assert dialog.selected_sources() == [first, second]


def test_removing_first_picker_row_removes_source_and_validation(
    monkeypatch, qtbot, picker_factory,
):
    from PySide6.QtCore import Qt

    monkeypatch.setattr(
        panel, "validate_media_source_spec",
        lambda spec, **kwargs: MediaSourceValidation(
            spec=spec, status=SOURCE_STATUS_VALID, message="OK", frame_count=1,
        ),
    )
    first = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="first")
    second = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="second")
    dialog = picker_factory(initial_sources=[first, second])
    qtbot.waitUntil(lambda: not dialog._validation_jobs.is_running)
    assert dialog.source_list.item(0).data(Qt.ItemDataRole.UserRole + 1) == SOURCE_STATUS_VALID
    dialog.source_list.setCurrentRow(0)
    dialog._remove_selected()
    assert dialog.source_list.count() == 1
    assert dialog.selected_sources() == [second]
    assert list(dialog._sources.values()) == [second]
    assert len(dialog._validations) == 1


@pytest.mark.parametrize("outcome", ["accept", "reject", "error"])
def test_source_panel_releases_modal_picker_after_every_outcome(
    tmp_path, monkeypatch, qtbot, outcome,
):
    from screph_capture import win32_targets
    from PySide6.QtWidgets import QDialog
    from shiboken6 import isValid
    from screen_selector.capture.ui import capture_source_panel, scope_picker

    dialogs = []
    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="frames")

    class Picker(QDialog):
        def __init__(self, *args, **kwargs):
            super().__init__(kwargs["parent"])
            dialogs.append(self)

        def exec(self):
            if outcome == "error":
                raise RuntimeError("simulated picker failure")
            return self.DialogCode.Accepted if outcome == "accept" else self.DialogCode.Rejected

        def selected_sources(self):
            return [spec]

    monkeypatch.setattr(panel, "_MediaSourcePickerDialog", Picker)
    monkeypatch.setattr(
        capture_source_panel, "MediaSourceHistoryStore",
        lambda: MediaSourceHistoryStore(tmp_path / "history.json"),
    )
    monkeypatch.setattr(scope_picker, "enumerate_monitors", lambda: [])
    monkeypatch.setattr(win32_targets, "enumerate_top_level_windows", lambda **kwargs: [])
    widget = capture_source_panel.CaptureSourcePanel()
    qtbot.addWidget(widget)
    widget.set_source_type("media_files")
    committed = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="committed")
    widget.set_source_path([committed])
    opened = []
    widget.open_source_requested.connect(lambda kind, sources: opened.append((kind, sources)))
    if outcome == "error":
        with pytest.raises(RuntimeError, match="simulated"):
            widget.open_source_manager_dialog()
    else:
        assert widget.open_source_manager_dialog() is (outcome == "accept")
    if outcome == "accept":
        assert opened == [("media_files", [spec.to_dict()])]
    else:
        assert opened == []
    # Accepting the picker starts an import; only successful controller feedback
    # may replace the active selection shown by the panel.
    assert widget._selected_source_specs == [committed]
    assert len(dialogs) == 1
    qtbot.waitUntil(lambda: not isValid(dialogs[0]))
    assert widget.findChildren(Picker) == []


def test_picker_shows_selected_error_and_disables_empty_actions(qtbot, picker_factory):
    from PySide6.QtCore import Qt
    from screen_selector.capture.domain.external_sources import SOURCE_STATUS_ERROR

    dialog = picker_factory()
    dialog.show()
    assert not dialog.remove_btn.isEnabled()
    assert not dialog.clear_btn.isEnabled()
    assert not dialog.revalidate_btn.isEnabled()
    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="missing")
    dialog._add_specs([spec], validate=False)
    row_id = dialog.source_list.item(0).data(Qt.ItemDataRole.UserRole)
    dialog.source_list.setCurrentRow(0)
    dialog._on_validation_result(row_id, MediaSourceValidation(
        spec=spec, status=SOURCE_STATUS_ERROR, message="Cannot read <frame>.png",
    ))
    assert dialog.selection_details.isVisible()
    assert "Cannot read <frame>.png" in dialog.selection_details.text()
    assert dialog.selection_details.isReadOnly()
    assert "&lt;frame&gt;" in dialog.selection_details.toolTip()
    assert dialog.remove_btn.isEnabled()
    dialog.source_list.setFocus()
    qtbot.waitUntil(dialog.source_list.hasFocus)
    qtbot.keyClick(dialog.source_list, Qt.Key.Key_Delete)
    assert dialog.source_list.count() == 0
    assert not dialog.selection_details.isVisible()
    assert not dialog.clear_btn.isEnabled()


@pytest.mark.parametrize("frozen", [False, True])
def test_recursive_edit_preserves_clip_identity_and_cannot_rescan_loaded_frames(
    monkeypatch, qtbot, picker_factory, frozen,
):
    monkeypatch.setattr(
        panel, "validate_media_source_spec",
        lambda spec, **kwargs: MediaSourceValidation(
            spec=spec, status=SOURCE_STATUS_VALID, message="OK", frame_count=6,
        ),
    )
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER, path="frames",
        resolved_frame_paths=("frames/a.png", "frames/b.png") if frozen else (),
        source_start_frame=1 if frozen else 0,
        segment_frame_count=1 if frozen else 0,
    )
    dialog = picker_factory(initial_sources=[spec])
    qtbot.waitUntil(lambda: not dialog._validation_jobs.is_running)
    dialog.source_list.setCurrentRow(0)
    assert dialog.recursive_chk.isEnabled() is not frozen
    dialog._on_recursive_toggled(True)
    qtbot.waitUntil(lambda: not dialog._validation_jobs.is_running)
    assert dialog.selected_sources() == ([spec] if frozen else [replace(spec, recursive=True)])


@pytest.mark.parametrize("change", ["replace", "revalidate"])
def test_changed_selection_discards_late_validation_results(monkeypatch, qtbot, picker_factory, change):
    entered, release = Event(), Event()
    calls = []

    def validate(spec, **kwargs):
        calls.append((spec, kwargs["strict_folder_contents"]))
        if len(calls) == 1:
            entered.set()
            assert release.wait(3)
        return MediaSourceValidation(spec=spec, status=SOURCE_STATUS_VALID, message="OK", frame_count=len(calls))

    monkeypatch.setattr(panel, "validate_media_source_spec", validate)
    first = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="first")
    dialog = picker_factory(initial_sources=[first])
    try:
        qtbot.waitUntil(entered.is_set)
        if change == "replace":
            expected = replace(first, path="second")
            dialog._replace_sources([expected], validate=True)
        else:
            expected = first
            dialog.ignore_unsupported_chk.setChecked(False)
            dialog._validate_rows()
        assert dialog.selected_sources() == []
        dialog.accept()
        assert not dialog._closed.is_set()
        assert len(calls) == 1  # A new scan waits for the previous worker to exit.
        release.set()
        qtbot.waitUntil(lambda: not dialog._validation_jobs.is_running)
        assert dialog.selected_sources() == [expected]
        assert len(calls) == 2
        assert list(dialog._validations.values())[0].frame_count == 2
        if change == "revalidate":
            assert calls[1][1] is True
        dialog.accept()
        assert dialog._closed.is_set()
        assert dialog.result() == dialog.DialogCode.Accepted
    finally:
        release.set()


@pytest.mark.parametrize("close_kind", ["close", "reject", "destroy_parent"])
def test_picker_close_does_not_destroy_running_thread(monkeypatch, qtbot, picker_factory, close_kind):
    entered, release, completed = Event(), Event(), Event()
    parent = QWidget()

    def validate(spec, **kwargs):
        entered.set()
        assert release.wait(3)
        completed.set()
        return MediaSourceValidation(spec=spec, status=SOURCE_STATUS_VALID, message="OK", frame_count=1)

    monkeypatch.setattr(panel, "validate_media_source_spec", validate)
    dialog = picker_factory(
        initial_sources=[MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="folder")],
        parent=parent,
    )
    try:
        qtbot.waitUntil(entered.is_set)
        owned_threads = {dialog._validation_jobs._thread}
        if close_kind == "destroy_parent":
            parent.deleteLater()
            qtbot.waitUntil(dialog._closed.is_set)
        else:
            getattr(dialog, close_kind)()
            assert dialog._closed.is_set()
        assert not completed.is_set()
        release.set()
        qtbot.waitUntil(completed.is_set)
        qtbot.waitUntil(lambda: not owned_threads.intersection(_ACTIVE_JOBS))
    finally:
        release.set()
        if close_kind != "destroy_parent":
            parent.deleteLater()


def test_clearing_picker_preserves_other_queued_pool_work(monkeypatch, qtbot, picker_factory):
    entered, release, other_completed = Event(), Event(), Event()
    pool = QThreadPool()
    pool.setMaxThreadCount(1)

    class Blocker(QRunnable):
        def run(self):
            entered.set()
            release.wait(3)

    class OtherTask(QRunnable):
        def run(self):
            other_completed.set()

    monkeypatch.setattr(panel, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    pool.start(Blocker())
    qtbot.waitUntil(entered.is_set)
    pool.start(OtherTask())
    try:
        dialog = picker_factory()
        dialog._clear_sources()
        dialog.close()
        release.set()
        qtbot.waitUntil(other_completed.is_set)
    finally:
        release.set()
        assert pool.waitForDone(3000)


def test_thumbnail_cannot_be_assigned_to_changed_folder_mode(picker_factory):
    first = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path="folder")
    dialog = picker_factory()
    dialog._add_specs([first], validate=False)
    row_id = next(iter(dialog._sources))
    old_key = dialog._icon_provider.cache_key_for_spec(first)
    current = replace(first, recursive=True)
    dialog._sources[row_id] = current
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(0xFF336699)
    dialog._on_thumbnail_ready(row_id, old_key, image)
    current_key = dialog._icon_provider.cache_key_for_spec(current)
    assert dialog._icon_provider.get_cached_image(current_key) is None
    dialog._on_thumbnail_ready(row_id, current_key, image)
    assert dialog._icon_provider.get_cached_image(current_key) == image


def test_folder_validation_can_cancel_among_unsupported_files(tmp_path):
    for index in range(5):
        (tmp_path / f"{index}.txt").write_text("text", encoding="utf-8")
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks >= 3

    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path))
    with pytest.raises(MediaSourceValidationCancelled):
        validate_media_source_spec(spec, cancelled=cancelled)
    assert checks == 3
