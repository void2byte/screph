"""The authored teaching input supports the proposed native operation route.

These tests qualify input geometry and the independent checker, not model
authorship, plugin admission, live publication or the recorded film.
"""
import numpy as np
import pytest
from types import SimpleNamespace

from application_test_lab.plugin_authoring_film.fixtures import (
    EXPECTED_BASELINE_COUNT, EXPECTED_SELECTED_COUNT, HEIGHT, SIZE_MIN, SIZE_MAX, WIDTH,
    authoring_schema_preflight, digest, image, required_parameters,
    snapshot_sources, verify_result, write_input,
)
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec


def _frame():
    parameters = required_parameters()
    authoring_schema_preflight(parameters)
    steps = [StepSpec(step_type, step_type, params=params) for step_type, params in parameters.items()]
    return run_pipeline_on_frame(CVFrame.from_roi_image(image()), PipelineSpec(cv_mode="industrial", steps=steps))


def test_training_image_and_native_operations_support_selection_of_both_size_tails():
    import cv2
    baseline = _frame()
    initial = verify_result(baseline.mask, baseline.contours)
    assert initial["component_count"] == initial["contour_count"] == EXPECTED_BASELINE_COUNT
    sizes = [max(cv2.boundingRect(c)[2:]) for c in baseline.contours]
    assert len([size for size in sizes if SIZE_MIN <= size <= SIZE_MAX]) == EXPECTED_SELECTED_COUNT
    assert len([size for size in sizes if size < SIZE_MIN]) == 3
    assert len([size for size in sizes if size > SIZE_MAX]) == 1
    assert image().shape == (HEIGHT, WIDTH, 3) == (800, 1200, 3)
    assert np.unique(image().reshape(-1, 3), axis=0).shape[0] > 10000
    assert min(item["mask_iou"] for item in initial["independent_alpha_geometry"]) >= .95
    # Count-correct but displaced output must fail independent alpha truth.
    with pytest.raises(AssertionError, match="annotated material"):
        verify_result(np.roll(baseline.mask, 25, axis=1), baseline.contours)
    extra = baseline.mask.copy()
    extra[20:23, 20:23] = 255
    with pytest.raises(AssertionError, match="annotated material"):
        verify_result(extra, baseline.contours)
    with pytest.raises(AssertionError, match="annotated material"):
        verify_result(baseline.mask, baseline.contours[:-1])


def test_input_is_repeatable_and_evidence_snapshots_do_not_mutate_sources(tmp_path):
    first = write_input(tmp_path)
    second = write_input(tmp_path)
    assert first == second
    assert first["pixels_sha256"] == digest(image())
    root = tmp_path / "personal"
    (root / "plugin_src").mkdir(parents=True)
    (root / "screph-plugin.json").write_text("{}", encoding="utf-8")
    source = root / "plugin_src/plugin.py"
    source.write_text("# observed source version one\n", encoding="utf-8")
    before = snapshot_sources(root, tmp_path, "v1")
    source.write_text("# observed source version two\n", encoding="utf-8")
    after = snapshot_sources(root, tmp_path, "v2")
    assert before["source_tree_sha256"] != after["source_tree_sha256"]
    assert (tmp_path / "v1/plugin_src/plugin.py").read_text() == "# observed source version one\n"
    assert source.read_text() == "# observed source version two\n"


def test_source_import_does_not_execute_full_image_checkbox_on_empty_canvas(tmp_path, qtbot, monkeypatch):
    """Enabling this actual control is a Run command, even during setup."""
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QCheckBox
    from application_test_lab.plugin_authoring_film import processing

    canvas = SimpleNamespace(image_source=None)
    canvas.has_source_image = lambda: canvas.image_source is not None
    dispatched = []
    controls = {name: QCheckBox() for name in (
        "auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk",
        "show_overlay_chk", "fill_overlay_chk")}
    for widget in controls.values():
        qtbot.addWidget(widget)
    controls["apply_to_full_image_chk"].toggled.connect(lambda checked: dispatched.append("apply") if checked else None)
    panel = SimpleNamespace(**controls, automatic_compute=SimpleNamespace(invalidate=lambda: None),
                            context_ports=SimpleNamespace(jobs=SimpleNamespace(is_running=False)))
    class CaptureScope:
        def __init__(self, ex, **kwargs):
            pass
        def replace_photo(self, path):
            canvas.image_source = SimpleNamespace(image=QImage(path), source_ref="fixture-source",
                frame_ref="fixture-frame", context=SimpleNamespace(source_image_sha256="fixture-sha"))
    monkeypatch.setattr(processing, "OwnedPhotoCaptureScope", CaptureScope)
    capture = SimpleNamespace(go_to_frame=lambda _index: None)
    selector = SimpleNamespace(ensure_capture_ui=lambda **_kwargs: None, screen_capture_widget=capture)
    view = SimpleNamespace(width=lambda: 1000, height=lambda: 700, set_scale_factor=lambda _value: None)
    ex = SimpleNamespace(scene=SimpleNamespace(view=view), selector=selector, canvas=canvas, panel=panel,
                         output=tmp_path, final_evidence={}, preserve_check=lambda widget, value: widget.setChecked(value),
                         wait=lambda predicate, _label, *_args: predicate)
    for condition in processing.source(ex):
        assert condition()
    assert ex.final_evidence["training_input"]["pixels_sha256"] == digest(image())
    assert not controls["apply_to_full_image_chk"].isChecked()
    assert dispatched == []


def test_passive_panel_review_finds_authored_ui_in_split_sources(tmp_path):
    from application_test_lab.plugin_authoring_film.presentation import panel_source
    package = tmp_path / "plugin_src"
    package.mkdir()
    (package / "plugin.py").write_text("# factory only\n", encoding="utf-8")
    panel = package / "panel.py"
    panel.write_text("# filmValueMin preview_pipeline apply_pipeline cv.authoring\n", encoding="utf-8")
    assert panel_source(tmp_path) == panel


@pytest.mark.parametrize("step,key,value", [("hsv_mask", "morphology", 0),
    ("extract_contours", "result_mode", "segmentation"),
    ("extract_contours", "output_mode", ["binary"])])
def test_offline_preflight_rejects_unknown_effective_pipeline_parameters(step, key, value):
    requirements = required_parameters()
    requirements[step][key] = value
    with pytest.raises(ValueError, match="unsupported industrial parameters: " + step + ":" + key):
        authoring_schema_preflight(requirements)


def test_offline_preflight_uses_only_segmentation_and_contours():
    receipt = authoring_schema_preflight()
    assert [check["step_type"] for check in receipt["checks"]] == ["hsv_mask", "extract_contours"]
    assert receipt["model_requests"] == 0 and receipt["cv_executed"] is False


def test_creation_presentation_preserves_exact_multiline_task(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget
    from application_plugins.manager_widget import _CreateDialog
    from application_test_lab.plugin_authoring_film.presentation import creation_fields
    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = _CreateDialog(parent)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    def empty(*_args, **_kwargs):
        if False:
            yield
    class Presenter:
        def click(self, widget, **kwargs):
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
            yield from empty()
        def fill(self, widget, value):
            widget.setText(value)
            yield from empty()
        def choose(self, widget, value):
            widget.setCurrentIndex(widget.findData(value))
            yield from empty()
        def key(self, widget, key, *, modifiers=Qt.KeyboardModifier.NoModifier):
            QTest.keyClick(widget, key, modifiers)
            yield from empty()
    ex = SimpleNamespace(presentation=Presenter(), film_cue=empty, film_barrier=empty)
    task = "Точная задача\nсо второй строкой."
    list(creation_fields(ex, dialog, identity="film-test", title="Учебный пример", objective=task))
    assert dialog.objective.toPlainText() == task
    assert dialog.host.currentData() == "mode"


def test_saved_run_observation_reads_replaced_canonical_element():
    from application_test_lab.plugin_authoring_film.processing import _saved_run_ids
    old = SimpleNamespace(image_series=[SimpleNamespace(cv_run_id="previous-run")])
    canvas = SimpleNamespace(elements_map={"input": old})
    previous = _saved_run_ids(canvas, "input")
    # The actual background publication owner commits a copied element.
    canvas.elements_map["input"] = SimpleNamespace(image_series=[
        SimpleNamespace(cv_run_id="previous-run"), SimpleNamespace(cv_run_id="new-owner-run")])
    assert _saved_run_ids(canvas, "input") - previous == {"new-owner-run"}
    assert {entry.cv_run_id for entry in old.image_series} == {"previous-run"}


def test_refinement_creates_new_chat_through_history_ui_without_importing_usage(qtbot, tmp_path, monkeypatch):
    from uuid import uuid4
    from PySide6.QtCore import QObject, QTimer
    from PySide6.QtWidgets import QComboBox, QTextEdit, QVBoxLayout, QWidget
    from application_test_lab.plugin_authoring_film.authoring import fresh_refinement_conversation
    import ide_interaction.codegen.agent_core.conversation_history as module
    from ide_interaction.codegen.agent_core.conversation_replay import CodegenConversationIdentity
    from ide_interaction.codegen.gui.chat.transcript import ChatTranscript
    from ide_interaction.codegen.gui.chat_history_popup import CodegenChatHistoryPopup
    from ide_interaction.codegen.gui.conversation_history_controller import CodegenConversationHistoryController
    from ui_common.agent_chat.controls import ChatMenuButton
    from ui_common.agent_chat.transcript_view import ChatTranscriptView
    sessions = tmp_path / "sessions"
    native = sessions / "owned-session/conversations"
    native.mkdir(parents=True)
    monkeypatch.setattr(module, "get_codegen_sessions_root", lambda: sessions)
    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    workspace = tmp_path / "plugin"
    workspace.mkdir()
    scope = CodegenConversationIdentity("owned-session", str(uuid4()), native, "codex", "profile", workspace, "account")
    window = QWidget()
    window.resize(800, 600)
    qtbot.addWidget(window)
    window.codegen_widget = window
    window._chat = ChatTranscript()
    window.chat_view = ChatTranscriptView(window)
    window.chat_input = QTextEdit(window)
    window.chat_history_btn = ChatMenuButton(window, glyph="log")
    window.chat_history_popup = CodegenChatHistoryPopup(window.chat_history_btn)
    window.chat_history_btn.setMenu(window.chat_history_popup)
    window.chat_history_panel = window.chat_history_popup.panel
    window.agent_conversation_replay_controller = SimpleNamespace(set_identity=lambda _identity: None)
    window.agent_chat_controller = SimpleNamespace(refresh_action_requests=lambda: None, state=SimpleNamespace(worker=None))
    window._set_status_message = lambda *_args, **_kwargs: None
    window.chat_history_controller = CodegenConversationHistoryController(window)
    old = window.chat_history_controller.set_scope(scope)
    window._chat.add(role="user", content="Previously completed authoring")
    window.chat_history_controller.save()
    window.codegen_chat_backend_combo = QComboBox(window)
    window.codegen_chat_backend_combo.addItem("Codex", "codex")
    window.codegen_chat_model_combo = QComboBox(window)
    window.codegen_chat_model_combo.addItem("Saved model", {"model_id": "saved-model", "profile_id": "profile"})
    window.code_workspace_owner = SimpleNamespace(binding=lambda: (str(workspace), None))
    layout = QVBoxLayout(window)
    layout.addWidget(window.chat_history_btn)
    layout.addWidget(window.chat_input)
    window.chat_view.hide()
    window.codegen_chat_backend_combo.hide()
    window.codegen_chat_model_combo.hide()
    window.show()
    qtbot.waitExposed(window)
    ex = QObject()
    ex.done = ex.cancel_requested = False
    ex.output, ex.final_evidence = tmp_path, {}
    ex.context = SimpleNamespace(model_budget=SimpleNamespace(snapshot=lambda: {
        "run_id": "new-phase-run", "records": [], "requests": 0}))
    callbacks = []
    ex.defer = lambda function, *args: callbacks.append(lambda: function(*args))
    ex.wait = lambda predicate, _label, *_args: predicate
    flow = fresh_refinement_conversation(ex, window)
    waiting, finished, errors = [None], [], []
    driver = QTimer(ex)
    driver.setInterval(20)
    def advance():
        try:
            if waiting[0] is None or waiting[0]():
                waiting[0] = next(flow)
        except StopIteration:
            driver.stop()
            finished.append(True)
        except Exception as error:
            driver.stop()
            errors.append(error)
    driver.timeout.connect(advance)
    try:
        driver.start()
        qtbot.waitUntil(lambda: bool(finished or errors), timeout=5000)
        if errors:
            raise errors[0]
    finally:
        driver.stop()
        for callback in reversed(callbacks):
            callback()
    receipt = ex.final_evidence["refinement_conversation"]
    assert receipt["old_conversation_id"] == old.conversation_id
    assert receipt["new_conversation_id"] != old.conversation_id
    assert receipt["previous_chat_preserved"] is True
    assert receipt["usage_imported"] is False
    assert receipt["requests_before"] == receipt["requests_after"] == 0
