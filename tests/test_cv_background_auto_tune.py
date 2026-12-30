from dataclasses import replace
from threading import Event
from types import SimpleNamespace
import json
from uuid import uuid4

import numpy as np
import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget, QLabel, QPushButton

from screen_selector.cv.auto_tune.background import BackgroundAutoTuneController
from screen_selector.cv.auto_tune.background_contracts import BackgroundCVInput, BackgroundCVTarget, BackgroundCVReceipt, canonical_json
from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler
from screen_selector.cv.async_ops.processing import readonly_image_snapshot
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.app_mode import AppMode
from screen_selector.selector.application.authoring.cv_state import saved_state
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.application.background_cv_target import (
    element_source_identity, element_processing_identity, validate_background_target,
)
from screen_selector.shared.selection_context import SelectionContextToken
from tests.agents_stop_test_support import stop  # noqa: F401
from vision.auto_tune.config import AutoTuneConfig
from vision.auto_tune.base import HeuristicResult


class Canvas(QObject):
    elements_changed_signal = Signal()
    project_data_loaded = Signal()
    selection_subject_changed = Signal(object)
    element_geometry_edit_pending = Signal(object)
    source_image_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self._project_generation = 1
        self.current_project_file_path = "project.json"
        self.selection_subject = SimpleNamespace(id="A")


class Editor(QObject):
    params_changed = Signal()


class ControlledTuner:
    def __init__(self, threshold):
        self.started = Event()
        self.release = Event()
        self.threshold = threshold
        self.calls = 0

    def suggest_params(self, image, mode, *, cancel_requested=None, **kwargs):
        self.calls += 1
        self.started.set()
        while not self.release.wait(0.01):
            if cancel_requested and cancel_requested():
                raise RuntimeError("cancelled")
        return HeuristicResult(params={"threshold1": self.threshold, "threshold2": 130},
                               confidence=0.9, explanation=str(self.threshold))


@pytest.fixture
def owner(qtbot, tmp_path, monkeypatch):
    panel = QWidget()
    canvas = Canvas()
    elements = {key: ScreenElement(0, 0, 16, 16, id=key,
                   properties={"geometry_source_ref": "source.png", "geometry_source_revision": "rev1"})
                for key in ("A", "B", "C")}
    panel.mw = SimpleNamespace(canvas_controller=canvas,
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        cv_execution_scheduler=CVExecutionScheduler(panel))
    panel.method_params_editor = Editor(panel)
    panel.metrics_label = QLabel(panel)
    panel.context_ports = SimpleNamespace(jobs=None)
    panel._restoring_selection_analysis_state = False
    tuners, publications = {}, []
    method = get_method("Edges", cv_mode=AppMode.GENERAL)
    params = method.get_default_params(None)
    schema = tuple(method.get_params_schema(None))
    image = readonly_image_snapshot(np.zeros((16, 16, 3), np.uint8))
    canonical = QImage(16, 16, QImage.Format.Format_RGB888)
    canonical.fill(0)

    def capture(panel):
        key = canvas.selection_subject.id
        element = elements[key]
        token = SelectionContextToken(project_ref="project.json", element_id=key,
                                      source_ref="source.png", source_revision=1)
        target = BackgroundCVTarget(uuid4().hex, key, element.uuid_val, 1,
            "project.json", str(tmp_path), canonical_json(token.to_dict()),
            canonical_json(element.geometry_v1.to_payload()), element_source_identity(element),
            element_processing_identity(element), "original-editor")
        tuner = ControlledTuner({"A": 31, "B": 42, "C": 53}[key])
        tuners[target.request_id] = tuner
        snapshot = CVPanelInputSnapshot(image, (0, 0, 16, 16), "source.png", 1, 0)
        return BackgroundCVInput(target, snapshot, canonical, image, image,
            "Edges", canonical_json(params), "{}", "general", {"Edges": schema},
            canonical_json({"Edges": params}), tuner, AutoTuneConfig())

    def publish(mw, *, frozen, request, result, validate_target):
        element = validate_target()
        publications.append((element.id, frozen.target.session_path, json.loads(request.params_json), result))
        return BackgroundCVReceipt(frozen.target.request_id, element.id, element.uuid_val,
            True, "published", request.execution_recipe_hash, "run-" + element.id)

    # Projection has its own real-panel checks; this fixture isolates owner authority.
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_projection.restore_background_result", lambda *args: False)
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_saved.restore_element_saved_result", lambda *args: False)
    controller = BackgroundAutoTuneController(panel, capture=capture, publish=publish)
    panel.background_auto_tune = controller
    def before_close(_widget):
        controller.shutdown()
        for tuner in tuners.values():
            tuner.release.set()
        qtbot.waitUntil(lambda: not controller.is_running, timeout=10000)
    qtbot.addWidget(panel, before_close_func=before_close)
    yield SimpleNamespace(controller=controller, panel=panel, canvas=canvas,
                          elements=elements, tuners=tuners, publications=publications)
    controller.shutdown()
    for tuner in tuners.values():
        tuner.release.set()
    panel.mw.cv_execution_scheduler.shutdown()
    qtbot.waitUntil(lambda: not controller._jobs, timeout=5000)


def start(owner, key):
    owner.canvas.selection_subject.id = key
    request_id = owner.controller.capture_target()
    owner.controller.submit(request_id, delegate_algorithm=False)
    return request_id


def chat_target(owner):
    from screen_selector.cv.auto_tune.roi_chat import ROIChatTarget
    return ROIChatTarget(owner.panel,
        capture=lambda panel, **_options: owner.controller._capture(panel))


def test_roi_chat_publishes_to_original_region_without_second_model_call(owner, qtbot):
    target = chat_target(owner)
    first = target.begin_turn()
    assert target.describe(first)["operations"][0]["method"] == "Edges"
    preview, payload = target.prepare(first, "Edges", {"threshold1": 42})
    assert payload["params"]["threshold1"] == 42
    owner.canvas.selection_subject.id = "B"
    target.apply(preview)
    qtbot.waitUntil(lambda: target.status(first)["state"] == "completed", timeout=10000)
    assert owner.publications[0][0] == "A"
    assert target.status(first)["receipt"]["accepted"]
    assert all(tuner.calls == 0 for tuner in owner.tuners.values())
    # A follow-up while looking at B uses A's accepted settings and source.
    target.refresh()
    second = target.begin_turn()
    assert target.describe(second)["current_params"]["threshold1"] == 42
    preview, _ = target.prepare(second, "Edges", {"threshold1": 51})
    target.apply(preview)
    qtbot.waitUntil(lambda: target.status(second)["state"] == "completed", timeout=10000)
    assert [entry[0] for entry in owner.publications] == ["A", "A"]
    assert all(tuner.calls == 0 for tuner in owner.tuners.values())
    target.close()


def test_a_result_ordered_by_an_agent_is_not_published_after_the_stop(owner, qtbot, stop):  # noqa: F811
    target = chat_target(owner)
    accepted = target.begin_turn()
    target.apply(target.prepare(accepted, "Edges", {"threshold1": 42})[0])
    stop.stop()
    qtbot.waitUntil(lambda: target.status(accepted)["state"] == "cancelled", timeout=10000)
    assert owner.publications == []
    target.close()


def test_background_run_is_journaled_under_its_request_number(owner, qtbot):
    owner.canvas.data_manager = SimpleNamespace(current_project_id="project-a")
    runs, window = owner.panel.mw.cv_execution_scheduler.runs, owner.panel.mw
    target = chat_target(owner)
    accepted = target.begin_turn()
    target.apply(target.prepare(accepted, "Edges", {"threshold1": 42})[0])
    owner.canvas.selection_subject.id = "B"
    qtbot.waitUntil(lambda: target.status(accepted)["state"] == "completed", timeout=10000)
    row = runs.read(window, accepted)
    assert (row["outcome"], row["published"], row["initiator"]) == ("empty", True, "agent")
    assert row["source"]["element_id"] == "A" and row["recipe"]["params"]["threshold1"] == 42

    target.refresh()
    replaced = target.begin_turn()
    target.apply(target.prepare(replaced, "Edges", {"threshold1": 43})[0])
    owner.controller.cancel(replaced, "superseded")
    qtbot.waitUntil(lambda: not owner.controller.is_running, timeout=10000)
    assert runs.read(window, replaced)["outcome"] == "superseded"
    target.close()


def test_roi_chat_preview_rejects_changed_source_and_cross_chat_tokens(owner):
    a = chat_target(owner)
    lease = a.begin_turn()
    token, _ = a.prepare(lease, "Edges", {"threshold1": 42})
    owner.canvas.selection_subject.id = "B"
    b = chat_target(owner)
    with pytest.raises(ValueError, match="another chat"):
        b.apply(token)
    owner.elements["A"].properties["geometry_source_revision"] = "changed"
    with pytest.raises(ValueError, match="target_(source|geometry)_changed"):
        a.apply(token)
    assert not owner.publications
    a.close()
    b.close()


def test_roi_chat_empty_parameter_defaults_and_unknown_parameter_rejection(owner):
    target = chat_target(owner)
    lease = target.begin_turn()
    with pytest.raises(ValueError, match="Unknown CV parameters"):
        target.prepare(lease, "Edges", {"invented": 3})
    token, payload = target.prepare(lease, "Edges", {})
    assert payload["params"]["threshold1"] >= 0
    target.discard(token)
    with pytest.raises(ValueError, match="expired"):
        target.apply(token)
    target.cancel(lease)
    assert target.status(lease)["state"] == "cancelled"
    target.close()
    with pytest.raises(ValueError, match="closed"):
        target.begin_turn()


def test_roi_chat_image_budget_releases_when_window_closes(owner, monkeypatch):
    from screen_selector.cv.auto_tune.roi_chat import ROIChatTarget
    monkeypatch.setattr(ROIChatTarget, "_image_bytes", staticmethod(lambda frozen: 200 * 1024 * 1024))
    a = chat_target(owner)
    owner.canvas.selection_subject.id = "B"
    with pytest.raises(ValueError, match="Закройте один из них"):
        chat_target(owner)
    a.close()
    b = chat_target(owner)
    assert b.identity["element_id"] == "B"
    b.close()


def test_roi_chat_honors_explicit_output_instead_of_autotuner_preservation(owner):
    target = chat_target(owner)
    before = json.loads(target._frozen.params_json)
    before["output_mode"] = ["grayscale"]
    target._frozen = replace(target._frozen, params_json=canonical_json(before))
    lease = target.begin_turn()
    _, preview = target.prepare(lease, "Edges", {"output_mode": ["binary"]})
    assert preview["params"]["output_mode"] == ["binary"]
    target.close()


def test_responses_bind_original_rois_in_reverse_order(owner, qtbot):
    a, b = start(owner, "A"), start(owner, "B")
    owner.canvas.selection_subject.id = "C"
    owner.panel.metrics_label.setText("C editor")
    owner.tuners[b].release.set()
    qtbot.waitUntil(lambda: owner.controller.status(b).state == "completed", timeout=10000)
    owner.tuners[a].release.set()
    qtbot.waitUntil(lambda: owner.controller.status(a).state == "completed", timeout=10000)
    assert [item[0] for item in owner.publications] == ["B", "A"]
    assert [item[2]["threshold1"] for item in owner.publications] == [42, 31]
    assert owner.panel.metrics_label.text() == "C editor"
    assert owner.controller.state_for("A").receipt.accepted


@pytest.mark.parametrize("change", ["delete", "recreate", "geometry", "geometry_revision", "source", "project", "session", "binding"])
def test_invalid_target_never_publishes(owner, qtbot, change):
    request_id = start(owner, "A")
    owner.canvas.selection_subject.id = "B"
    if change == "delete":
        owner.elements.pop("A")
    elif change == "recreate":
        owner.elements["A"] = ScreenElement(0, 0, 16, 16, id="A")
    elif change == "geometry":
        owner.elements["A"].x2 += 1
    elif change == "geometry_revision":
        owner.elements["A"].geometry_revision += 1
    elif change == "source":
        owner.elements["A"].properties["geometry_source_revision"] = "rev2"
    elif change == "project":
        owner.canvas.current_project_file_path = "saved-as.json"
    elif change == "session":
        owner.panel.mw.screenshot_manager.session_data_path = "other-session"
    elif change == "binding":
        owner.elements["A"].properties["cv_compute_binding"] = {"manual": True}
    owner.controller._guard_all()
    owner.tuners[request_id].release.set()
    qtbot.waitUntil(lambda: request_id not in owner.controller._jobs)
    assert owner.controller.status(request_id).state == "stale"
    assert owner.publications == []


def test_delete_then_undo_does_not_restore_request_authority(owner):
    request_id = start(owner, "A")
    removed = owner.elements.pop("A")
    owner.canvas.elements_changed_signal.emit()
    owner.elements["A"] = removed
    owner.canvas.elements_changed_signal.emit()
    assert owner.controller.status(request_id).state == "stale"


def test_manual_editor_change_cancels_only_original_target(owner, monkeypatch):
    a = start(owner, "A")
    b = start(owner, "B")
    monkeypatch.setattr("screen_selector.cv.auto_tune.background.editor_identity", lambda panel: "edited")
    owner.panel.method_params_editor.params_changed.emit()
    assert owner.controller.status(a).state == "tuning"
    assert owner.controller.status(b).state == "stale"


def test_queue_rejects_stale_before_provider_dispatch_and_bounds_capture(owner, qtbot):
    owner.controller.max_parallel = 1
    owner.controller.max_pending = 2
    a, b = start(owner, "A"), start(owner, "B")
    assert owner.controller.status(b).state == "queued"
    owner.canvas.selection_subject.id = "C"
    with pytest.raises(ValueError, match="queue is full"):
        owner.controller.capture_target()
    owner.elements["B"].geometry_revision += 1
    owner.tuners[a].release.set()
    qtbot.waitUntil(lambda: owner.controller.status(b).state == "stale", timeout=10000)
    assert owner.tuners[b].calls == 0


def test_close_cancels_workers_and_prevents_late_publication(owner, qtbot):
    request_id = start(owner, "A")
    qtbot.waitUntil(owner.tuners[request_id].started.is_set)
    owner.controller.shutdown()
    owner.tuners[request_id].release.set()
    qtbot.waitUntil(lambda: not owner.controller._jobs)
    assert owner.publications == []
    assert owner.controller.status(request_id).state == "cancelled"


def test_project_reload_invalidates_even_same_path_and_uuid(owner):
    request_id = start(owner, "A")
    owner.canvas.project_data_loaded.emit()
    assert owner.controller.status(request_id).state == "stale"


def test_late_retired_callback_and_admission_error_do_not_touch_cv_metrics(owner):
    owner.panel.metrics_label.setText("Contours: 6")
    owner.controller.report_admission_error("A", "Configure an enabled CV model first")
    assert owner.controller.state_for("A").state == "failed"
    assert owner.controller.status_label.text()
    assert owner.panel.metrics_label.text() == "Contours: 6"
    owner.controller._states.clear()
    owner.controller._tuned("retired-id", None)
    owner.controller._processed("retired-id", None)


@pytest.mark.parametrize("require_vlm,agent_authoring", [(False, False), (True, False), (False, True)])
def test_capture_preserves_injected_provider_config_and_detaches_pixels(owner, monkeypatch, require_vlm, agent_authoring):
    from screen_selector.cv.auto_tune.background_capture import capture_background_input
    from vision.auto_tune.base import AutoTuner
    from PySide6.QtWidgets import QCheckBox
    panel = owner.panel
    original = owner.controller._capture(panel)
    live_pixels = np.array(original.analysis_image, copy=True)
    config = AutoTuneConfig()
    from vision.auto_tune.config import TuningMode
    config.mode = TuningMode.HEURISTIC
    config.analyze_colors = False
    provider = object()
    tuner = AutoTuner(config, provider=provider)
    panel.apply_to_full_image_chk = QCheckBox(panel)
    panel.current_selection_context_token = lambda: original.target.context
    panel.method_params_editor.get_params = lambda: json.loads(original.params_json)
    panel.mw.canvas_controller.image_source = SimpleNamespace(image=original.canonical_image)
    panel.context_ports = SimpleNamespace(
        prepare_saved_input=lambda panel: True,
        input=SimpleNamespace(capture_selected_roi=lambda panel: replace(original.input_snapshot, image=live_pixels)),
        settings=SimpleNamespace(parameter_store=None, worker_snapshot=lambda: {}), jobs=None,
    )
    def get_tuner(panel):
        assert not agent_authoring, "The ordinary Agent must not resolve a second CV model"
        return tuner
    monkeypatch.setattr("screen_selector.cv.auto_tune.ui.get_auto_tuner", get_tuner)
    monkeypatch.setattr("screen_selector.cv.auto_tune.ui.prepare_tuning_images", lambda panel: (live_pixels, live_pixels, None))
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_capture.get_current_algo_ui_mode", lambda panel: "single_method")
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_capture.get_current_algo_mode_key", lambda panel: "Edges")
    panel.execution_context = SimpleNamespace(method_catalog_mode=AppMode.GENERAL.value)
    monkeypatch.setattr("screen_selector.cv.variant_lab.editor_scope.active_scope", lambda panel: None)
    monkeypatch.setattr("screen_selector.program_mode_runtime.program_mode_projection_error", lambda panel: "")
    monkeypatch.setattr("screen_selector.selector.application.camera_calibration_source.calibration_binding_for_panel", lambda *args, **kwargs: None)
    frozen = capture_background_input(panel, require_vlm=require_vlm, agent_authoring=agent_authoring)
    live_pixels[:] = 255
    tuner.config.analyze_colors = True
    if agent_authoring:
        assert frozen.tuner._bound_provider is None
    else:
        assert frozen.tuner._bound_provider is provider
        assert frozen.config.analyze_colors is False
    from vision.auto_tune.config import TuningMode
    assert tuner.config.mode is TuningMode.HEURISTIC
    if require_vlm:
        assert frozen.config.mode is TuningMode.LLM_ONLY
        assert frozen.config.llm.enabled
    assert frozen.analysis_image.flags.writeable is False
    assert not np.any(frozen.input_snapshot.image)
    assert not np.any(frozen.request_image)


@pytest.mark.parametrize("mode, full_image, context, status, reason", [
    ("pipeline_linear", False, {}, "", "«Без обработки»"),
    ("no_processing", True, {}, "", "«Всё изображение»"),
    ("no_processing", False, {"element_id": ""}, "", "Выберите рамку"),
    ("no_processing", False, {"source_ref": ""}, "", "Сохраните проект"),
    ("no_processing", False, {}, "editing", "Завершите изменение рамки"),
    ("no_processing", False, {"element_id": "gone"}, "", "Выберите другую рамку"),
])
def test_capture_refusal_says_what_to_do(owner, monkeypatch, mode, full_image, context, status, reason):
    from screen_selector.cv.auto_tune.background_capture import capture_background_input
    panel = owner.panel
    token = replace(SelectionContextToken(
        project_ref="project.json", element_id="A", source_ref="source.png", source_revision=1), **context)
    panel.apply_to_full_image_chk = SimpleNamespace(isChecked=lambda: full_image)
    panel.current_selection_context_token = lambda: token
    panel.context_ports = SimpleNamespace(prepare_saved_input=None)
    panel._selection_context_status = status
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_capture.get_current_algo_ui_mode", lambda panel: mode)
    monkeypatch.setattr("screen_selector.cv.variant_lab.editor_scope.active_scope", lambda panel: None)
    monkeypatch.setattr("screen_selector.program_mode_runtime.program_mode_projection_error", lambda panel: "")
    with pytest.raises(ValueError, match=reason):
        capture_background_input(panel, allow_no_processing=True, agent_authoring=True)


@pytest.mark.parametrize("invalidate_after_write", [False, True])
def test_publication_commits_series_and_binding_once_to_original_roi(owner, monkeypatch, invalidate_after_write):
    from screen_selector.selector.application.background_cv_publication import publish_background_cv_result
    from screen_selector.cv.auto_tune.background_request import build_background_request
    from screen_selector.cv.results.persistence_inputs import PreparedBackgroundCVBundle
    from screen_selector.selector.domain.models import ImageAnnotationEntry
    from screen_selector.cv.deferred_binding import binding_from_request
    frozen = owner.controller._capture(owner.panel)
    request = build_background_request(frozen, SimpleNamespace(
        suggested_mode="Edges", params={"threshold1": 25, "threshold2": 100}))
    entry = ImageAnnotationEntry(image_path="saved.png", cv_run_id="run-A")
    prepared = PreparedBackgroundCVBundle({}, "result", "saved.png", "run-A", "artifact:A",
                                         request.execution_recipe_hash, entry)
    mutations = []
    def write(**kwargs):
        kwargs["validate_target"]()
        if invalidate_after_write:
            owner.elements["A"].geometry_revision += 1
        return prepared
    def update(element):
        mutations.append(element)
        owner.elements[element.id] = element
    monkeypatch.setattr("screen_selector.cv.results.cv_saver.persist_background_cv_bundle", write)
    owner.canvas.update_element = update
    owner.canvas.selection_subject.id = "B"
    validate = lambda: validate_background_target(owner.panel.mw, frozen.target)
    if invalidate_after_write:
        with pytest.raises(ValueError, match="geometry_revision"):
            publish_background_cv_result(owner.panel.mw, frozen=frozen, request=request,
                                         result=None, validate_target=validate)
        assert mutations == []
        assert owner.elements["A"].image_series == []
    else:
        receipt = publish_background_cv_result(owner.panel.mw, frozen=frozen, request=request,
                                              result=None, validate_target=validate)
        assert receipt.accepted and receipt.run_id == "run-A"
        assert len(mutations) == 1
        assert mutations[0].properties["cv_compute_binding"] == binding_from_request(request)
        assert saved_state(mutations[0]).state == "ready"
        assert mutations[0].image_series[-1] is entry
        assert owner.elements["B"].image_series == []
        assert owner.canvas.selection_subject.id == "B"
