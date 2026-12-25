"""Native Save evidence must match the accepted two-contour result."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLineEdit, QPushButton, QVBoxLayout, QWidget

from application_test_lab.ros_film.workflow_actions import NativeQtActions
from application_test_lab.ros_film.workflow_inspection import save_cv_result


class Jobs(QObject):
    work_completed = Signal(object, object)
    is_running = False


@pytest.mark.parametrize("change", [None, "coordinates", "recipe", "identity", "integrity", "worker", "source"])
def test_native_save_verifies_archive_and_preserves_accepted_run(qtbot, tmp_path, monkeypatch, change):
    from screen_selector.cv.panel import constants
    from screen_selector.cv.result_store import paths

    panel = QWidget()
    qtbot.addWidget(panel)
    panel.save_btn = QPushButton("Save", panel)
    panel.session_id_edit = QLineEdit("test", panel)
    layout = QVBoxLayout(panel)
    layout.addWidget(panel.save_btn)
    layout.addWidget(panel.session_id_edit)
    panel.show()
    qtbot.waitExposed(panel)
    params = {"contour_area_min": 40000.0}
    panel.method_params_editor = NS(get_params=lambda: dict(params))
    panel._last_execution_recipe_hash = "recipe"
    jobs = Jobs(panel)
    input_token = {"frame_ref": "accepted-frame"}
    source = NS(roi_input_token_payload=lambda: dict(input_token))
    panel.context_ports = NS(jobs=jobs, input=NS(capture_selected_roi=lambda panel: source))
    panel.current_selection_context_token = lambda: NS(stable_key="same-context")
    monkeypatch.setattr(constants, "get_current_algo_mode_key", lambda panel: "Contours")
    monkeypatch.setattr(constants, "get_current_algo_ui_mode", lambda panel: "single_method")
    monkeypatch.setattr(paths, "get_cv_session_dir", lambda sid: tmp_path)
    expected = dict(accepted_publication=True, contours_count=2, recipe_sha256="recipe",
                    parameters=dict(params), roi=[1, 2, 30, 40], run_id="accepted-run",
                    contours_roi_px=[[[1, 2], [3, 4]], [[5, 6], [7, 8]]])
    navigation = NS(runs={"plate_contours": deepcopy(expected)})
    contours = deepcopy(expected["contours_roi_px"])
    if change == "coordinates":
        contours[0][0][0] += 1
    contour_raw = json.dumps({"contours": contours}).encode()
    (tmp_path / "contours.json").write_bytes(contour_raw)
    document = {"roi": dict(zip(("x", "y", "w", "h"), expected["roi"])),
                "cv_run": {"run_id": "archive-run", "method_key": "Contours", "run_kind": "single_method",
                           "metadata": {"execution_recipe_hash": "other" if change == "recipe" else "recipe"},
                           "outputs": {"assets": [{"kind": "contours_json", "artifact_ref": "contours.json",
                                        "sha256": "wrong" if change == "integrity" else sha256(contour_raw).hexdigest()}]}}}
    archive = tmp_path / "run_record.json"
    archive.write_text(json.dumps(document), encoding="utf-8")
    clicked = []
    def save():
        clicked.append(True)
        if change == "identity":
            navigation.runs["plate_contours"]["run_id"] = "substituted-run"
        if change == "source":
            input_token["frame_ref"] = "substituted-frame"
        jobs.work_completed.emit(NS(context_revision="same-context"),
                                 NS(ok=change != "worker", value={"path": str(archive), "report": {}}))
    panel.save_btn.clicked.connect(save)
    # No presentation, clock, narration, recording or settle operation exists.
    ex = NS(panel=panel, panel_focus=NS(focus=lambda widget: None),
            final_evidence={}, wait=lambda predicate, label, seconds: predicate)
    actions = NativeQtActions(ex)
    flow = save_cv_result(ex, navigation, actions)
    if change:
        with pytest.raises(AssertionError):
            for predicate in flow:
                assert predicate()
        assert "ros_cv_result_save" not in ex.final_evidence
    else:
        for predicate in flow:
            assert predicate()
        evidence = ex.final_evidence["ros_cv_result_save"]
        assert evidence["accepted_run_id"] == "accepted-run"
        assert evidence["archive_run_id"] == "archive-run"
        assert evidence["coordinates_verified"] and evidence["accepted_run_preserved"]
        assert navigation.runs["plate_contours"] == expected
    assert clicked == [True]
