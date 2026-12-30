"""Worker persistence, original-owner publication and navigation regressions."""

import json
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QWidget

from runtime.qt_jobs import JobStatus
from screen_selector.cv.async_ops.integration import init_async_processing
from screen_selector.cv.async_ops.original_target import capture_apply_persistence
from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler, CVPanelScheduledJobPort
from screen_selector.cv.panel import apply_handler
from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.cv.panel.execution_context import CVExecutionContextToken
from screen_selector.cv.results import cv_saver
from screen_selector.selector.application.change_author import PERSON
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.shared.selection_context import SelectionContextToken
from test_cv_background_persistence import completed_roi


class Editor(QObject):
    params_changed = Signal()

    def __init__(self, params, parent):
        super().__init__(parent)
        self.params = dict(params)

    def get_params(self):
        return dict(self.params)

    def set_mode(self, _mode):
        pass


@pytest.fixture(params=["coordinator", "scheduler"])
def manual_owner(request, completed_roi, qtbot, monkeypatch):
    frozen, original, result, _ = completed_roi
    panel = QWidget()
    qtbot.addWidget(panel)
    elements = {key: ScreenElement(8, 7, 24, 20, id=key) for key in ("A", "B")}
    elements["A"].geometry_revision = 3
    context = frozen.target.context
    canvas = SimpleNamespace(
        _project_generation=1, current_project_file_path="project-A",
        selection_subject=SimpleNamespace(id="A"),
        image_source=SimpleNamespace(image=frozen.canonical_image),
    )
    commits = []
    def update(element):
        assert threading.get_ident() == ui_thread
        commits.append(element.id)
        elements[element.id] = element
    canvas.update_element = update
    panel.mw = SimpleNamespace(
        canvas_controller=canvas, selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        screenshot_manager=SimpleNamespace(session_data_path=frozen.target.session_path),
    )
    panel.current_selection_context_token = lambda: replace(context, element_id=canvas.selection_subject.id)
    panel.method_params_editor = Editor(json.loads(original.params_json), panel)
    panel.mode_box, panel.single_method_box = QComboBox(panel), QComboBox(panel)
    for combo, value in ((panel.mode_box, "single_method"), (panel.single_method_box, "Edges")):
        combo.addItem(value)
        combo.setItemData(0, value, MODE_KEY_ROLE)
    panel.execution_context = SimpleNamespace(owner_id="main-roi", role=CVPanelRole.MAIN_ROI,
                                              context_token=CVExecutionContextToken("main-roi", 7, 2, 1))
    panel.apply_btn, panel.apply_now_btn, panel.save_btn = (QPushButton(panel) for _ in range(3))
    panel.roi_source_router = SimpleNamespace(descriptor=SimpleNamespace(
        available=True, token=SimpleNamespace(to_dict=original.roi_input_token)))
    panel._selection_context_status = "current"
    panel._auto_save_on_apply = True
    panel._params_dirty = True
    panel.pipeline_editor = None
    panel._last_execution_recipe_hash = "editor-B"
    panel._load_recent_sessions = lambda: None
    init_async_processing(panel)
    if request.param == "scheduler":
        scheduler = CVExecutionScheduler(panel)
        port = CVPanelScheduledJobPort(scheduler, owner_id="main-roi")
        port.bind_panel(panel)
        panel._cv_apply_jobs = port
        panel._progress_widget.cancel_requested.connect(port.cancel)
    else:
        scheduler, port = None, panel._cv_apply_jobs
    panel.context_ports = SimpleNamespace(jobs=port, result=SimpleNamespace(publish=lambda value: None))
    submitted = replace(original, owner_id="main-roi")
    ui_thread = threading.get_ident()
    # Rendering is independently covered by Apply widget tests; retain the real
    # admission, recipe identity, worker, writer, owner commit and completion.
    def render(panel, frame, mode, **kwargs):
        assert threading.get_ident() == ui_thread
        assert panel._auto_save_on_apply is False
        panel._last_result_frame = frame
        panel.last_mask = frame.mask
        panel._params_dirty = False
    monkeypatch.setattr(apply_handler, "finalize_apply", render)
    yield panel, elements, canvas, submitted, frozen.input_snapshot, commits, result
    port.shutdown()
    if scheduler is not None:
        scheduler.shutdown()
    qtbot.waitUntil(lambda: not port.is_running, timeout=5000)


def blocked_writer(monkeypatch, *, fail=False):
    entered, release = threading.Event(), threading.Event()
    threads = []
    real_writer = cv_saver._persist_cv_bundle
    def write(inputs, **kwargs):
        threads.append(threading.get_ident())
        entered.set()
        assert release.wait(5), "test worker was not released"
        if fail:
            raise OSError("disk unavailable")
        return real_writer(inputs, **kwargs)
    monkeypatch.setattr(cv_saver, "_persist_cv_bundle", write)
    return entered, release, threads


def submit_apply(panel, request, snapshot):
    request = capture_apply_persistence(panel, request, snapshot)
    results = []
    panel.context_ports.jobs.completed.connect(lambda *args: results.append(args))
    assert panel.context_ports.jobs.submit(
        request, lambda result: apply_handler._complete_apply_job(panel, result, request, PERSON))
    return request, results


@pytest.mark.parametrize("switch", [False, True])
def test_apply_writes_off_gui_and_commits_exact_source(manual_owner, monkeypatch, qtbot, switch):
    panel, elements, canvas, request, snapshot, commits, _ = manual_owner
    entered, release, threads = blocked_writer(monkeypatch)
    ticks = []
    timer = QTimer(panel)
    timer.setInterval(5)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    submitted, completed = submit_apply(panel, request, snapshot)
    try:
        qtbot.waitUntil(entered.is_set)
        assert panel._progress_widget._dialog.windowModality() is Qt.WindowModality.NonModal
        assert panel._progress_widget._dialog.labelText() == "Применение и сохранение обработки…"
        qtbot.waitUntil(lambda: len(ticks) >= 3)
        if switch:
            canvas.selection_subject.id = "B"
            panel.method_params_editor.params["threshold1"] = 199
            panel.method_params_editor.params_changed.emit()
        release.set()
        qtbot.waitUntil(lambda: bool(completed) and not panel.context_ports.jobs.is_running)
        assert threads and all(thread != threading.get_ident() for thread in threads)
        assert commits == ["A"]
        assert not elements["B"].image_series
        receipt = completed[0][2]
        assert receipt.accepted and receipt.execution_recipe_hash == submitted.execution_recipe_hash
        entry = elements["A"].image_series[-1]
        assert entry.cv_metadata["execution_recipe_hash"] == submitted.execution_recipe_hash
        assert entry.cv_metadata["spatial_provenance"]["selection_context"]["frame_ref"] == "frame-A"
        assert elements["A"].properties["cv_compute_result"]["run_id"] == entry.cv_run_id
        if switch:
            assert canvas.selection_subject.id == "B"
            assert panel._last_execution_recipe_hash == "editor-B" and panel._params_dirty
        else:
            assert panel._last_execution_recipe_hash == submitted.execution_recipe_hash
            assert not panel._params_dirty
    finally:
        release.set()
        timer.stop()


@pytest.mark.parametrize("change", ["edit_then_switch", "geometry", "source", "project", "deleted", "cancel", "closed", "error"])
def test_cancel_or_stale_write_never_mutates_canvas(manual_owner, monkeypatch, qtbot, change):
    panel, elements, canvas, request, snapshot, commits, _ = manual_owner
    entered, release, _ = blocked_writer(monkeypatch, fail=change == "error")
    submitted, completed = submit_apply(panel, request, snapshot)
    try:
        qtbot.waitUntil(entered.is_set)
        if change == "edit_then_switch":
            panel.method_params_editor.params["threshold1"] = 199
            panel.method_params_editor.params_changed.emit()
            canvas.selection_subject.id = "B"
        elif change == "geometry":
            elements["A"].geometry_revision += 1
        elif change == "source":
            elements["A"].properties["geometry_source_revision"] = "changed"
        elif change == "project":
            canvas._project_generation += 1
        elif change == "deleted":
            del elements["A"]
        elif change == "cancel":
            panel.context_ports.jobs.cancel("test cancellation")
        elif change == "closed":
            panel.context_ports.jobs.shutdown()
        release.set()
        qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running)
        assert not commits
        assert not elements["B"].image_series
        if change != "closed":
            assert completed and not completed[0][2].accepted
            assert panel._progress_widget._terminal_message
        assert not panel._cv_original_target_guards
    finally:
        release.set()


def test_archive_save_uses_same_owner_and_keeps_other_editor(manual_owner, monkeypatch, qtbot, tmp_path):
    panel, _, canvas, _, snapshot, _, result = manual_owner
    from screen_selector.cv.results import async_save
    from screen_selector.cv.results.persistence_inputs import CVBundlePersistenceInput, CVPersistenceRaster
    inputs = CVBundlePersistenceInput(
        str(tmp_path), "A", "", "cv_result", "cv_result", {"mode": "Edges"}, {},
        CVPersistenceRaster(snapshot.image, result.frame.mask, None, snapshot.roi_input_token_payload(), result.frame),
        canvas.image_source.image.copy(), (snapshot.canonical_source_ref,), "", "mask", None,
        result.frame.contours, {}, {}, (),
    )
    monkeypatch.setattr(cv_saver, "_capture_cv_bundle_for_panel", lambda *a, **k: inputs)
    monkeypatch.setattr(cv_saver, "_resolve_output_selection_state", lambda *a, **k: {"primary_output_kind": "mask"})
    monkeypatch.setattr(cv_saver, "_legacy_roi_info_from_panel", lambda _: {"x": 8, "y": 7, "w": 24, "h": 20})
    entered, release = threading.Event(), threading.Event()
    threads, reports = [], []
    def write(data, **kwargs):
        assert data is not inputs and not data.raster.mask.flags.writeable
        threads.append(threading.get_ident())
        entered.set()
        assert release.wait(5)
        return {"mode": "Edges"}
    def export(panel_value, sid, metadata, *, roi_info, report_sink):
        assert panel_value is None and roi_info["x"] == 8
        threads.append(threading.get_ident())
        report_sink["warning"] = "diagnostic"
        return "saved.json"
    monkeypatch.setattr(cv_saver, "_persist_cv_bundle", write)
    monkeypatch.setattr(cv_saver, "export_legacy_archive_from_cv_run", export)
    monkeypatch.setattr(cv_saver, "_update_recent_cv_sessions", lambda _: threads.append(threading.get_ident()))
    monkeypatch.setattr(cv_saver, "_store_legacy_export_report_on_panel", lambda *a, **k: reports.append(a))
    cv_completed, work_completed = [], []
    panel.context_ports.jobs.completed.connect(lambda *a: cv_completed.append(a))
    panel.context_ports.jobs.work_completed.connect(lambda *a: work_completed.append(a))
    try:
        assert async_save.save_archive_async(panel, "session-A")
        qtbot.waitUntil(entered.is_set)
        assert panel._progress_widget._dialog.labelText() == "Сохранение обработки…"
        canvas.selection_subject.id = "B"
        snapshot.image.flags.writeable = True
        snapshot.image[:] = 0
        release.set()
        qtbot.waitUntil(lambda: bool(work_completed) and not panel.context_ports.jobs.is_running)
        assert not cv_completed and work_completed[0][1].status is JobStatus.SUCCEEDED
        assert all(thread != threading.get_ident() for thread in threads)
        assert not reports
        assert panel._last_execution_recipe_hash == "editor-B"
    finally:
        release.set()


def test_problem_frame_is_an_error_without_persistence_or_other_editor_mutation(manual_owner, monkeypatch, qtbot):
    panel, elements, canvas, request, snapshot, commits, _ = manual_owner
    from screen_selector.cv.async_ops import processing
    from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
    entered, release = threading.Event(), threading.Event()
    def unsupported(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return CVFrame(status=CVResultStatus.USER_CONFIG_ERROR, metrics={"error": "unsupported image"})
    monkeypatch.setattr(processing, "run_explicit_mode_frame", unsupported)
    _, completed = submit_apply(panel, request, snapshot)
    try:
        qtbot.waitUntil(entered.is_set)
        canvas.selection_subject.id = "B"
        release.set()
        qtbot.waitUntil(lambda: bool(completed) and not panel.context_ports.jobs.is_running)
        assert completed[0][1].status is JobStatus.SUCCEEDED
        assert completed[0][2].reason == "execution_failed_frame"
        assert "unsupported image" in panel._progress_widget._terminal_message
        assert not commits and not elements["A"].image_series
        assert panel._last_execution_recipe_hash == "editor-B" and panel._params_dirty
    finally:
        release.set()


def test_queued_cancel_releases_original_target_without_writing(manual_owner, qtbot):
    panel, _, _, request, snapshot, commits, _ = manual_owner
    port = panel.context_ports.jobs
    if not isinstance(port, CVPanelScheduledJobPort):
        pytest.skip("queued resource lanes are owned by the shared scheduler")
    from screen_selector.cv.async_ops.work_request import CVPanelWorkRequest
    from screen_selector.cv.panel.execution_context import CVExecutionOwnerRequest
    from screen_selector.cv.panel.roles import CVExecutionResourceClass
    entered, release = threading.Event(), threading.Event()
    blocker = CVPanelWorkRequest("blocker", "blocker", lambda token: (entered.set(), release.wait(5), token.checkpoint()),
                                 lambda: "blocker")
    owner = CVExecutionOwnerRequest("blocker", "blocker", CVExecutionResourceClass.CPU,
                                    CVExecutionContextToken("blocker", 0, 0, 1), "blocker")
    assert port.scheduler.submit(owner, blocker, lambda result: None, current_revision=lambda: "blocker")
    try:
        qtbot.waitUntil(entered.is_set)
        _, completed = submit_apply(panel, request, snapshot)
        assert panel._cv_original_target_guards
        assert port.cancel("cancel queued apply")
        assert completed and completed[0][1].status is JobStatus.CANCELLED
        assert not panel._cv_original_target_guards and not commits
    finally:
        release.set()
        qtbot.waitUntil(lambda: not port.scheduler.owner_is_running("blocker"))
