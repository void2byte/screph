"""The CV job owners remember every run, not only the last accepted result."""

import json
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from runtime.qt_jobs import JobRequest
from screen_selector.cv.async_ops import integration, run_journal, scheduler
from screen_selector.cv.async_ops.processing import CVApplyPublication, readonly_image_snapshot
from screen_selector.cv.async_ops.run_journal import CVRunJournal
from screen_selector.cv.async_ops.work_request import CVPanelWorkRequest
from screen_selector.cv.panel.apply_handler import _handle_apply_job_result
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

from tests.test_cv_apply_jobs import _context_and_ports, _request
from tests.test_cv_apply_recipe_transport import _capture_graph_request
from tests.test_cv_automatic_compute import AutoPanel


@pytest.fixture(scope="module", autouse=True)
def application():
    yield QApplication.instance() or QApplication([])


def _wait(condition, seconds=600):
    """The processor may be busy with other work: the limit only stops a hang."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "The CV job did not finish"
        QApplication.processEvents()
        time.sleep(0.005)


def _window(project="project-a", generation=0):
    return SimpleNamespace(
        canvas_controller=SimpleNamespace(
            data_manager=SimpleNamespace(current_project_id=project), _project_generation=generation),
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: SimpleNamespace(uuid_val=f"uuid-{element_id}")))


class _Panel(QWidget):
    def __init__(self):
        super().__init__()
        self.revision, self.element_id = "selection-r1", "7"
        self.mw = _window()
        self.apply_btn = self.apply_now_btn = QPushButton(self)
        self.execution_context, _ = _context_and_ports(np.zeros((4, 4, 3), dtype=np.uint8))

    def current_selection_context_token(self):
        return SimpleNamespace(stable_key=self.revision, element_id=self.element_id)


class _Owner:
    """One of the two CV job owners with a worker that waits for the test."""

    def __init__(self, monkeypatch, kind):
        self.panel = _Panel()
        self.results, self.release, self.execute = [], threading.Event(), None
        self.module = scheduler if kind == "scheduler" else integration
        if kind == "scheduler":
            self.shared = scheduler.CVExecutionScheduler(self.panel)
            self.jobs = scheduler.CVPanelScheduledJobPort(self.shared, owner_id="main-roi")
            self.jobs.bind_panel(self.panel)
        else:
            self.jobs = integration.CVApplyJobCoordinator(self.panel)
        self.monkeypatch = monkeypatch

    def block(self):
        def execute(_job, token, _request):
            self.release.wait(timeout=10)
            token.checkpoint()
            return None
        self.monkeypatch.setattr(self.module, "execute_cv_apply_request", execute)

    def submit(self, request, publication=CVApplyPublication(True, "published")):
        return self.jobs.submit(request, lambda result: self.results.append(result) or publication)

    def wait_idle(self):
        self.release.set()
        _wait(lambda: not self.jobs.is_running)

    def rows(self):
        return self.jobs.runs.recent(self.panel.mw)

    def outcomes(self):
        return {row["run_id"]: row["outcome"] for row in self.rows()}


@pytest.fixture(params=["coordinator", "scheduler"])
def owner(request, monkeypatch):
    value = _Owner(monkeypatch, request.param)
    yield value
    value.jobs.cancel("Test cleanup")
    value.wait_idle()
    value.panel.deleteLater()


def _square_request(**changes):
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    image[8:24, 8:24] = 255
    return replace(_request(), image=readonly_image_snapshot(image), **changes)


def test_accepted_run_is_recorded_under_the_job_number_without_pixels(owner):
    request = _square_request(initiator="agent")
    assert owner.submit(request)
    assert [(row["outcome"], row["run_id"]) for row in owner.rows()] == [("running", request.run_id)]
    owner.wait_idle()

    assert owner.results[0].request.job_id == request.run_id
    row = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    assert (row["outcome"], row["published"], row["started"], row["error"]) == ("success", True, True, None)
    assert (row["initiator"], row["kind"], row["mode"]) == ("agent", "apply", "Edges")
    assert row["started_at"] <= row["finished_at"] and row["duration_ms"] > 0
    assert row["source"]["element_id"] == "7" and row["source"]["element_uuid"] == "uuid-7"
    assert row["source"]["input_size"] == [32, 32] and row["source"]["scope"] == "selected_roi"
    assert row["outputs"]["mask_pixels"] > 0
    assert row["recipe"]["recipe_hash"] == request.execution_recipe_hash
    text = json.dumps(row)
    assert len(text) < 8192 and "test-source" not in text
    assert owner.jobs.runs.recent(owner.panel.mw, element_id="uuid-7", limit=1)[0]["run_id"] == request.run_id
    assert owner.jobs.runs.recent(owner.panel.mw, element_id="8") == []


@pytest.mark.parametrize("graph", [False, True], ids=["chain", "graph"])
def test_empty_result_names_the_step_that_lost_the_data(owner, graph):
    spec = PipelineSpec(steps=[
        StepSpec(id="gamma", type="preprocess_gamma", params={"gamma": 0.5}),
        StepSpec(id="edges", type="canny", params={}),
        StepSpec(id="outline", type="contours_detect", params={})])
    request = _capture_graph_request(pipeline_spec_to_graph_spec(spec) if graph else None, pipeline_spec=spec)
    owner.panel.revision = request.context_revision
    assert owner.submit(request)
    owner.wait_idle()

    row = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    assert (row["outcome"], row["problem_step"]["id"]) == ("empty", "edges")
    steps = {step["id"]: step for step in row["steps"]}
    assert (steps["gamma"]["empty"], steps["edges"]["empty"], steps["outline"]["empty"]) == (None, True, True)
    assert steps["edges"]["ms"] >= 0
    operations = row["recipe"]["nodes" if graph else "steps"]
    assert next(item for item in operations if item["id"] == "gamma")["params"]["gamma"] == 0.5
    assert owner.jobs.runs.recent(owner.panel.mw, node_id="edges", limit=1)[0]["run_id"] == request.run_id
    assert owner.jobs.runs.recent(owner.panel.mw, node_id="other") == []


def test_a_small_object_on_a_large_frame_is_not_lost_before_the_step_that_removes_it(owner):
    image = np.zeros((1024, 1024, 3), dtype=np.uint8)
    image[500:504, 500:504] = 255
    spec = PipelineSpec(steps=[
        StepSpec(id="white", type="hsv_mask", params={"h_min": 0, "h_max": 179, "s_min": 0, "s_max": 255,
                                                      "v_min": 200, "v_max": 255}),
        StepSpec(id="grow", type="morph", params={"open_k": 0, "close_k": 0, "erode_k": 0, "dilate_k": 3}),
        StepSpec(id="clean", type="morph", params={"open_k": 41, "close_k": 0, "erode_k": 0, "dilate_k": 0})])
    request = replace(_capture_graph_request(None, pipeline_spec=spec), image=readonly_image_snapshot(image))
    owner.panel.revision = request.context_revision
    assert owner.submit(request)
    owner.wait_idle()
    row = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    assert [step["empty"] for step in row["steps"]] == [False, False, True]
    assert (row["outcome"], row["problem_step"]["id"]) == ("empty", "clean")


def test_picture_without_typed_outputs_is_not_an_empty_result(owner):
    spec = PipelineSpec(steps=[StepSpec(id="gamma", type="preprocess_gamma", params={"gamma": 0.5})])
    request = _capture_graph_request(None, pipeline_spec=spec)
    owner.panel.revision = request.context_revision
    assert owner.submit(request)
    owner.wait_idle()
    row = owner.rows()[0]
    assert (row["outcome"], row["problem_step"], row["step_count"]) == ("success", None, 1)


def test_failed_run_keeps_its_reason_but_no_location_or_secret(owner):
    def execute(*_args):
        raise RuntimeError(r"No model at C:\Users\person\My models\key.onnx, api_key=abc123, "
                           "see https://person:word@host.example/help?token=xyz or /home/person/model.bin")
    owner.monkeypatch.setattr(owner.module, "execute_cv_apply_request", execute)
    request = _request()
    assert owner.submit(request, CVApplyPublication(False, "worker_failed"))
    owner.wait_idle()

    row = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    assert (row["outcome"], row["reason"], row["error"]["kind"]) == ("error", "worker_failed", "execution_failed")
    assert row["error"]["exception_type"] == "RuntimeError" and "No model at" in row["error"]["message"]
    for private in ("person", "abc123", "xyz", "word", "models"):
        assert private not in json.dumps(row)


def test_failure_while_the_result_is_shown_is_an_error(owner, monkeypatch):
    def publish(_result):
        raise OSError("disk is full")
    request = _square_request()
    monkeypatch.setattr(sys, "excepthook", lambda *_args: None)  # The slot re-raises for the program log.
    assert owner.jobs.submit(request, publish)
    owner.wait_idle()
    row = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    assert (row["outcome"], row["published"], row["error"]["kind"]) == ("error", False, "finalize_failed")
    assert row["error"]["message"] == "disk is full" and row["outputs"]["mask_pixels"] > 0


def test_a_result_that_the_panel_could_not_show_keeps_the_reason(owner, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("disk is full")
    monkeypatch.setattr("screen_selector.cv.panel.apply_handler.finalize_apply", broken)
    monkeypatch.setattr("screen_selector.cv.panel.result_observation.input_matches_current", lambda *_args: True)
    shown = []
    monkeypatch.setattr("screen_selector.cv.panel.apply_handler._surface_apply_exception_fallback",
                        lambda *_args, **kwargs: shown.append(kwargs["exc"]))
    request = _square_request()
    assert owner.jobs.submit(request, lambda result: _handle_apply_job_result(owner.panel, result, request))
    owner.wait_idle()
    row = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    assert len(shown) == 1 and (row["outcome"], row["reason"]) == ("error", "finalize_failed")
    assert row["error"] == {"kind": "finalize_failed", "message": "OSError: disk is full"}


def test_replaced_runs_are_superseded(owner):
    owner.block()
    first, second, third = _request(live_preview=True), _request(live_preview=True), _request()
    late = _request(live_preview=True)
    for request in (first, second, third, late):
        assert owner.submit(request)
    owner.wait_idle()
    outcomes = owner.outcomes()
    assert [outcomes[item.run_id] for item in (first, second, late)] == ["superseded"] * 3
    assert outcomes[third.run_id] == "error"  # The blocked worker returns no result.
    assert [owner.jobs.runs.read(owner.panel.mw, item.run_id)["started"] for item in (first, second)] == [True, False]


def test_replaced_automatic_save_is_superseded(owner, monkeypatch):
    monkeypatch.setattr(owner.module, "replaces_automatic_commit", lambda *_args: True)
    owner.block()
    first, second, third = (replace(_request(), automatic=True) for _index in range(3))
    for request in (first, second, third):
        assert owner.submit(request)
    owner.wait_idle()
    outcomes = owner.outcomes()
    assert [outcomes[item.run_id] for item in (first, second)] == ["superseded"] * 2


def test_cancelled_stale_and_refused_runs_differ(owner):
    owner.block()
    cancelled, refused, stale = _request(), _request(), _request()
    assert owner.submit(cancelled)
    assert not owner.submit(refused)
    owner.jobs.cancel("Stop")
    owner.wait_idle()
    owner.release.clear()
    assert owner.submit(stale, CVApplyPublication(False, "source_changed"))
    owner.panel.revision = "selection-r2"
    owner.wait_idle()

    outcomes = owner.outcomes()
    assert (outcomes[cancelled.run_id], outcomes[stale.run_id]) == ("cancelled", "stale")
    row = owner.jobs.runs.read(owner.panel.mw, refused.run_id)
    assert (row["outcome"], row["error"]["kind"], row["started"]) == ("error", "job_overlap", False)


def test_run_that_could_not_start_is_an_error(owner, monkeypatch):
    lane = owner.jobs if owner.module is integration else next(iter(owner.shared._lanes.values()))
    jobs = lane._jobs if owner.module is integration else lane.jobs
    request = _request()
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "start", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("no thread")))
        with pytest.raises(RuntimeError, match="no thread"):
            owner.submit(request)
    row = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    assert (row["outcome"], row["error"]["kind"], row["started"]) == ("error", "launch_failed", False)
    assert not owner.jobs.is_running
    assert owner.submit(_square_request())
    owner.wait_idle()
    assert owner.rows()[0]["outcome"] == "success"


def test_closing_the_panel_leaves_no_running_record(owner):
    owner.block()
    active, queued = _request(live_preview=True), _request()
    assert owner.submit(active) and owner.submit(queued)
    owner.jobs.shutdown()
    assert set(owner.outcomes().values()) <= {"cancelled", "superseded"}
    owner.release.set()
    controller = owner.jobs._jobs if owner.module is integration else next(iter(owner.shared._lanes.values())).jobs
    _wait(lambda: not controller.is_running)
    assert set(owner.outcomes().values()) <= {"cancelled", "superseded"}


def test_records_of_another_project_are_not_shown(owner):
    request = _square_request()
    assert owner.submit(request)
    owner.wait_idle()
    for window in (_window("project-b"), _window(generation=1)):
        assert owner.jobs.runs.recent(window) == [] and owner.jobs.runs.read(window, request.run_id) is None
    with pytest.raises(ValueError):
        owner.jobs.runs.recent(SimpleNamespace())


def test_saving_without_processing_is_not_a_run_and_output_check_is(owner):
    save = CVPanelWorkRequest("main-roi", "selection-r1", lambda _token: "saved", lambda: "selection-r1")
    assert owner.submit(save)
    owner.wait_idle()
    assert owner.rows() == []
    request = _square_request()
    job = JobRequest(request.run_id, "graph_inspection", 0, request.context_revision, 0.0, None)
    check = CVPanelWorkRequest(
        "main-roi", "selection-r1",
        lambda token: owner.module.execute_cv_apply_request(job, token, request),
        lambda: "selection-r1", force_save=False, operation="graph_inspection", apply_request=request)
    assert owner.submit(check, None)
    owner.wait_idle()
    row = owner.rows()[0]
    assert (row["run_id"], row["kind"], row["outcome"], row["published"]) == (
        owner.results[-1].request.job_id, "graph_inspection", "success", False)


def test_authored_code_locations_and_keys_stay_out_of_the_recipe():
    panel = SimpleNamespace(mw=_window(), current_selection_context_token=lambda: SimpleNamespace(element_id="7"))
    from screen_selector.cv.pipeline.models import new_step
    from screen_selector.cv.programmable.contracts import default_params, publish_source
    params = publish_source(default_params("python_code"), "def process(inputs):\n    return {'secret': 1}\n")
    request = _capture_graph_request(None, pipeline_spec=PipelineSpec(steps=[new_step("python_code", params)]))
    journal = CVRunJournal()
    journal.begin(panel, request)
    row = journal.read(panel.mw, request.run_id)
    assert row["recipe"]["complete"] is False
    assert row["recipe"]["steps"][0]["params"]["source_digest"] == params["source_digest"]
    assert "def process" not in json.dumps(row)

    portable, complete = run_journal._params({"model": r"D:\models\a b\net.onnx", "api_key": "abc", "size": 3})
    assert portable["size"] == 3 and not complete
    assert "net.onnx" not in str(portable) and "abc" not in str(portable)
    assert run_journal._params({"language": "eng+rus", "pattern": "a/b", "ring": 0.8}) == (
        {"language": "eng+rus", "pattern": "a/b", "ring": 0.8}, True)


@pytest.mark.parametrize("text,expected", [
    (r"open \\nas\share\new model\a.onnx failed", "open <path> failed"),
    (str(FileNotFoundError(2, "No such file", r"C:\Users\Ivan Petrov\my client\the model.onnx")),
     "[Errno 2] No such file: '<path>'"),
    (str(FileNotFoundError(2, "No such file", r"\\nas\share\ivan\a b.png")), "[Errno 2] No such file: '<path>'"),
    (r"""Cannot copy: 'C:\\Users\\Ivan\\a.png' -> "D:\\O'Brien\\b.png\"""", "Cannot copy: '<path>' -> \"<path>\""),
    (r"cannot read \\?\C:\Users\Ivan\a.png now", "cannot read <path> now"),
    ("no '/home/ivan petrov/my model.bin' here", "no '<path>' here"),
    ("see file:///C:/a/b.png", "see <path>"), ("profile: a/b/c", "profile: a/b/c"),
    ("https://user:pw@host/a/b?key=1#token", "https://host/a/b"),
    ("key sk-abcdefgh12345 is wrong", "key <redacted> is wrong"),
    ("Authorization: Bearer abc.def, retry", "Authorization: <redacted>, retry")])
def test_error_text_keeps_its_meaning_without_locations(text, expected):
    assert run_journal._plain_text(text) == expected


def test_journal_is_bounded_and_drops_replaced_previews_first():
    panel = SimpleNamespace(mw=_window(), current_selection_context_token=lambda: SimpleNamespace(element_id="7"))
    journal = CVRunJournal()
    running, failed = _request(), _request()
    journal.begin(panel, running)
    journal.begin(panel, failed)
    journal.fail(failed, "launch_failed", "x")
    for _index in range(run_journal.MAX_RUNS + 10):
        preview = _request(live_preview=True)
        journal.begin(panel, preview)
        journal.supersede(preview)
    kept = {row["run_id"] for row in journal.recent(panel.mw, limit=1000)}
    assert len(kept) == run_journal.MAX_RUNS and {running.run_id, failed.run_id} <= kept
    for _index in range(run_journal.MAX_RUNS):
        done = _request()
        journal.begin(panel, done)
        journal.fail(done, "launch_failed", "x")
    kept = {row["run_id"] for row in journal.recent(panel.mw, limit=1000)}
    assert len(kept) == run_journal.MAX_RUNS and running.run_id in kept and failed.run_id not in kept


def test_launches_that_never_became_a_job_are_recorded_once(monkeypatch):
    panel = AutoPanel(None, monkeypatch, register=False)
    panel.mw = SimpleNamespace(**vars(_window()), settings_manager=panel.mw.settings_manager)
    jobs = panel.context_ports.jobs
    jobs.runs = CVRunJournal()
    monkeypatch.setattr("screen_selector.cv.panel.apply_handler.finalize_apply", lambda *_a, **_k: None)
    capture = panel.context_ports.input.capture_selected_roi
    panel.context_ports.input.capture_selected_roi = lambda _panel: None
    panel.apply(force_save=False)
    panel.apply(force_save=False)
    panel.apply(force_save=True, show_warning_dialogs=False, initiator="agent")

    def broken(_panel):
        raise RuntimeError(r"cannot read D:\shots\a.png")
    panel.context_ports.input.capture_selected_roi = broken
    panel.apply(force_save=True, show_warning_dialogs=False)

    rows = jobs.runs.recent(panel.mw)
    assert [(row["error"]["kind"], row["initiator"], row["outcome"], row["started"]) for row in rows] == [
        ("launch_failed", "user", "error", False), ("region_missing", "agent", "error", False),
        ("region_missing", "automatic", "error", False)]
    assert "a.png" not in str(rows[0]["error"]) and rows[0]["source"]["element_id"] == "one"

    panel.context_ports.input.capture_selected_roi = capture
    panel.apply_to_full_image_chk.setChecked(True)
    panel._full_image_mask, panel._full_image_mode, panel.mode = np.ones((4, 4), np.uint8), "Color", "Color"
    panel.metrics_label = QLabel(panel)
    panel.apply(force_save=False, explicit_run=True, initiator="agent")
    assert jobs.runs.recent(panel.mw, limit=1)[0]["reason"] == "waiting_for_click"
    monkeypatch.setattr("screen_selector.cv.variant_lab.editor_scope.dispatch_scoped_apply", lambda _panel: True)
    panel.apply(force_save=False, explicit_run=True, initiator="agent")
    panel.apply(force_save=True)  # A person previews the variant: no run is refused.
    assert [row["reason"] for row in jobs.runs.recent(panel.mw, limit=2)] == ["variant_open", "waiting_for_click"]


def test_a_run_refused_by_the_job_owner_is_not_recorded_twice(monkeypatch):
    panel = AutoPanel(None, monkeypatch, register=False)
    panel.mw = SimpleNamespace(**vars(_window()), settings_manager=panel.mw.settings_manager)
    jobs = panel.context_ports.jobs
    jobs.runs = CVRunJournal()
    monkeypatch.setattr("screen_selector.cv.panel.apply_handler.finalize_apply", lambda *_a, **_k: None)
    jobs.submit = lambda request, _callback: (_ for _ in ()).throw(RuntimeError("recorded by the job owner"))
    panel.apply(force_save=True, show_warning_dialogs=False)
    assert jobs.runs.recent(panel.mw) == []


@pytest.mark.parametrize("arguments,initiator", [
    ({"force_save": True}, "user"), ({"force_save": False, "explicit_run": True, "initiator": "agent"}, "agent"),
    ({"force_save": True, "automatic": True}, "automatic"), ({"force_save": False}, "automatic")])
def test_request_names_who_started_it(monkeypatch, arguments, initiator):
    panel = AutoPanel(None, monkeypatch, register=False)
    panel.apply(show_warning_dialogs=False, **arguments)
    assert [request.initiator for request in panel.submitted] == [initiator]
