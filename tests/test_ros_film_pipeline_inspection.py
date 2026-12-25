"""Falsification of the temporary same-photo pipeline evidence contract."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

from application_test_lab.ros_film.pipeline_inspection import (
    CONTOURS, MEDIAN, RosPipelineInspection, verify_publication, verify_steps,
    hold_contours_until_speech_end,
)


def payload():
    return {"steps": [
        {"id": "m", "type": MEDIAN, "enabled": True, "params": {"kernel": 3}},
        {"id": "c", "type": CONTOURS, "enabled": True, "params": {"contour_circ_min": 0.0}},
    ]}


@pytest.mark.parametrize("change", ["reverse", "disabled", "same_id", "kernel", "contours", "extra"])
def test_reject_wrong_pipeline(change):
    chain = payload()
    if change == "reverse":
        chain["steps"].reverse()
    elif change == "disabled":
        chain["steps"][0]["enabled"] = False
    elif change == "same_id":
        chain["steps"][1]["id"] = "m"
    elif change == "kernel":
        chain["steps"][0]["params"]["kernel"] = 5
    elif change == "contours":
        chain["steps"][1]["params"]["contour_circ_min"] = .8
    else:
        chain["steps"].append(deepcopy(chain["steps"][1]))
    with pytest.raises(AssertionError):
        verify_steps(chain, {"contour_circ_min": 0.0})


def packet():
    chain = payload()
    source = np.arange(60, dtype=np.uint8).reshape(4, 5, 3)
    lineage = NS(source_ref="ros-photo", revision="original")
    expected = {"owner": "panel", "context": "subject", "rect": (4, 7, 5, 4),
                "image": source, "lineage": lineage, "token": {"source_ref": "ros-photo"},
                "pipeline": chain, "contours_params": {"contour_circ_min": 0.0}}
    request = NS(force_save=True, live_preview=False, is_full_image=False, method_flow_json="",
                 mode="Pipeline", ui_mode="pipeline_linear", owner_id="panel", context_revision="subject",
                 roi_rect=expected["rect"], execution_recipe=lambda: NS(lineage=lineage),
                 image=source.copy(), roi_input_token=lambda: {"source_ref": "ros-photo"},
                 pipeline_json=json.dumps(chain), execution_recipe_hash="recipe")
    trace = [{"id": row["id"], "type": row["type"], "status": "ok", "stop_pipeline": False,
              "source_identity_stable": True} for row in chain["steps"]]
    frame = NS(normalized_status=lambda: "ok", metrics={"pipeline_steps": trace}, contours=[])
    result = NS(ok=True, value=NS(request=request, frame=frame), request=NS(job_id="real-job"))
    publication = NS(accepted=True, execution_recipe_hash="recipe")
    return expected, request, result, publication


def test_accepts_exact_same_source_publication():
    receipt = verify_publication(*packet())
    assert receipt["stage_ids"] == ["m", "c"]
    assert receipt["job_id"] == "real-job"
    assert receipt["accepted_publication"]


@pytest.mark.parametrize("change", ["rejected", "wrong_request", "source", "token", "recipe",
                                    "missing_stage", "wrong_stage", "stage_error", "identity", "context"])
def test_reject_stale_failed_or_substituted_result(change):
    expected, request, result, publication = packet()
    if change == "rejected":
        publication.accepted = False
    elif change == "wrong_request":
        result.value.request = NS()
    elif change == "source":
        request.image[0, 0] = 255
    elif change == "token":
        request.roi_input_token = lambda: {"source_ref": "fixture"}
    elif change == "recipe":
        publication.execution_recipe_hash = "other"
    elif change == "missing_stage":
        result.value.frame.metrics["pipeline_steps"].pop()
    elif change == "wrong_stage":
        result.value.frame.metrics["pipeline_steps"][1]["type"] = "canny"
    elif change == "stage_error":
        result.value.frame.metrics["pipeline_steps"][1]["status"] = "error"
    elif change == "identity":
        result.value.frame.metrics["pipeline_steps"][1]["source_identity_stable"] = False
    else:
        request.context_revision = "other"
    with pytest.raises(AssertionError):
        verify_publication(expected, request, result, publication)


def test_cleanup_does_not_restore_over_running_worker():
    scope = NS(saved={}, restored=False, jobs=NS(is_running=True),
               ex=NS(context=NS(session_tainted=False)))
    with pytest.raises(RuntimeError, match="active"):
        RosPipelineInspection._restore(scope)
    assert scope.ex.context.session_tainted


def test_native_method_accepts_full_contours_params_in_pipeline():
    from application_test_lab.intro_film.navigation import PARAMS
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
    from screen_selector.cv.pipeline.registry import merge_params_with_defaults
    params = merge_params_with_defaults(CONTOURS, PARAMS, cv_mode="general")
    chain = PipelineSpec(steps=[StepSpec("m", MEDIAN, params={"kernel": 3}),
                                StepSpec("c", CONTOURS, params=params)])
    assert all(params[key] == value for key, value in PARAMS.items())
    assert verify_steps(serialize_pipeline_spec(chain), params) == [("m", MEDIAN), ("c", CONTOURS)]


@pytest.mark.parametrize("terminal", ["completed", "audio_error", "hidden"])
def test_contours_preview_waits_for_audio_completion(qtbot, terminal):
    from PySide6.QtWidgets import QTableWidget, QVBoxLayout, QWidget
    popup = QWidget()
    measurements = QWidget(popup)
    measurements.table = QTableWidget(2, 3, measurements)
    QVBoxLayout(measurements).addWidget(measurements.table)
    QVBoxLayout(popup).addWidget(measurements)
    qtbot.addWidget(popup)
    popup.show()
    voice = NS(busy=True, error="", stop=lambda: None)
    ex = NS(parameters={"narration_enabled": True}, demo_narration=voice,
            wait=lambda predicate, reason, seconds: predicate)
    flow = hold_contours_until_speech_end(ex, popup, measurements)
    predicate = next(flow)
    assert not predicate()
    assert popup.isVisible() and measurements.table.isVisible()
    # Ending a fixed display hold cannot close the preview while audio is busy.
    qtbot.wait(20)
    assert not predicate()
    assert popup.isVisible() and measurements.table.isVisible()
    voice.busy = False
    if terminal == "audio_error":
        voice.error = "Audio output failed"
        with pytest.raises(RuntimeError, match="Audio output failed"):
            next(flow)
    elif terminal == "hidden":
        popup.hide()
        with pytest.raises(AssertionError, match="before narration completed"):
            next(flow)
    else:
        assert predicate()
        with pytest.raises(StopIteration):
            next(flow)
        assert popup.isVisible() and measurements.table.isVisible()


@pytest.mark.parametrize("wrong_count", [False, True])
def test_functional_gallery_uses_native_large_preview_without_presentation(qtbot, monkeypatch, wrong_count):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
    from application_test_lab.ros_film.workflow_actions import NativeQtActions
    from screen_selector.cv.pipeline.stage_gallery import (
        LINEAR_SOURCE, PipelineStageGalleryDialog, StageGalleryItem, StageGallerySnapshot,
    )
    from screen_selector.cv.pipeline.ui.step_result_model import collect_step_results
    from screen_selector.cv.pipeline.ui.contour_measurements import FORMAT

    owner = QWidget()
    qtbot.addWidget(owner)
    source_layout = QVBoxLayout(owner)
    editor = QWidget(owner)
    source_layout.addWidget(editor)
    card_layout = QVBoxLayout(editor)
    editor._step_cards = {}
    editor.pipeline_previews_pane = QWidget(editor)
    editor.set_inline_stage_preview_visibility = lambda visible: None
    chain = payload()
    rows = [{"id": index, "area_px2": 40000.0, "perimeter_px": 800.0, "circularity": .78}
            for index in (1, 2)]
    table = {"format": FORMAT, "coordinate_space": "stage_px", "rows": rows,
             "total_count": 3 if wrong_count else 2, "shown_count": 2,
             "invalid_count": 0, "truncated": bool(wrong_count)}
    items = []
    for index, stage in enumerate(chain["steps"], 1):
        image = QImage(80, 50, QImage.Format.Format_RGB888)
        image.fill(0xA0A0A0 + index)
        card = QWidget(editor)
        card.title_lbl, card.preview_label = QLabel(stage["id"], card), QLabel("Preview", card)
        layout = QVBoxLayout(card)
        layout.addWidget(card.title_lbl)
        layout.addWidget(card.preview_label)
        card._runtime_preview = image
        card_layout.addWidget(card)
        editor._step_cards[stage["id"]] = card
        trace = {"id": stage["id"], "type": stage["type"], "title": stage["id"], "qimg": image,
                 "runtime_state": "executed"}
        if stage["type"] == CONTOURS:
            trace["output_payloads"] = [{"kind": "contours", "port_key": "contours",
                                         "available": True, "table": table, "preview_qimg": image}]
        result = collect_step_results([trace])[0]
        items.append(StageGalleryItem(index, stage["id"], stage["type"], stage["id"],
                                      image, "computed", "details", "executed", result))
    window = PipelineStageGalleryDialog()
    qtbot.addWidget(window)
    window.set_context(panel=NS(), source=LINEAR_SOURCE,
                       provider=lambda: StageGallerySnapshot(LINEAR_SOURCE, tuple(items)), editor_widget=editor)
    window.refresh()
    window.show()
    qtbot.waitUntil(lambda: len(window._hover_targets) == 2)
    source_token = {"source_ref": "same-ros-image"}
    snapshot = NS(lineage="same-lineage", image=np.zeros((2, 3, 3), np.uint8),
                  roi_input_token_payload=lambda: source_token)
    panel = NS(tr=lambda text: text,
               pipeline_editor=NS(linear_editor=editor, get_spec=lambda: chain, get_graph_spec=lambda: {}),
               context_ports=NS(jobs=NS(is_running=False), input=NS(capture_selected_roi=lambda panel: snapshot)),
               method_params_editor=NS(get_params=lambda: {"contour_area_min": 40000.0}))
    ex = NS(panel=panel, selector=owner, final_evidence={}, defer=lambda callback: None,
            panel_focus=NS(focus=lambda widget: None),
            set_host=lambda host: None, wait=lambda predicate, label, seconds: predicate)
    actions = NativeQtActions(ex)
    def processing_method(panel, key):
        assert key == "Contours"
        if False:
            yield
    actions.processing_method = processing_method
    scope = RosPipelineInspection(ex, NS(lineage=snapshot.lineage, input_pixels=snapshot.image), actions=actions)
    scope.payload, scope.run = chain, {"recipe_sha256": "recipe", "contours_count": 2}
    scope.expanded, scope.editor_parent, scope.graph_before = window, owner, {}
    scope.saved = {"params": panel.method_params_editor.get_params(), "input_token": source_token}
    scope._restore = lambda: None
    monkeypatch.setattr("screen_selector.cv.pipeline.models.serialize_pipeline_spec", lambda value: value)
    monkeypatch.setattr("screen_selector.cv.pipeline.method_graph_ui.models.serialize_graph_spec", lambda value: value)
    monkeypatch.setattr("screen_selector.cv.panel.constants.get_current_algo_mode_key", lambda panel: "Contours")
    monkeypatch.setattr("screen_selector.cv.panel.constants.get_current_algo_ui_mode", lambda panel: "single_method")
    flow = scope.inspect_restore()
    try:
        if wrong_count:
            with pytest.raises(AssertionError, match="measurements"):
                for predicate in flow:
                    qtbot.waitUntil(predicate)
        else:
            for predicate in flow:
                qtbot.waitUntil(predicate)
            assert not window.isVisible()
            assert editor.parentWidget() is owner
            assert scope.run["editor_restored"] and scope.run["single_contours_restored"]
            assert all(row["expanded_preview_shown"] and row["inspection_hold_seconds"] == 0
                       for row in scope.run["stages"])
            assert scope.run["stages"][1]["contour_measurements"]["total_count"] == 2
    finally:
        flow.close()
        window.close()
