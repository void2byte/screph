"""Explicit native Save of the accepted functional ROS contour result."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtCore import QObject, Qt


def save_cv_result(ex, navigation, actions):
    """Archive through the panel button without replacing the accepted run."""
    from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
    from screen_selector.cv.result_store.paths import get_cv_session_dir

    panel = ex.panel
    expected = deepcopy(navigation.runs["plate_contours"])
    parameters = deepcopy(panel.method_params_editor.get_params())
    if (not expected["accepted_publication"] or expected["contours_count"] != 2
            or get_current_algo_mode_key(panel) != "Contours"
            or get_current_algo_ui_mode(panel) != "single_method"
            or parameters != expected["parameters"]
            or panel._last_execution_recipe_hash != expected["recipe_sha256"]):
        raise AssertionError("Explicit CV Save requires the accepted final two-contour recipe")
    session_id = panel.session_id_edit.text().strip() or "cv_session"
    root = Path(get_cv_session_dir(session_id)).resolve()
    source = panel.context_ports.input.capture_selected_roi(panel)
    if source is None:
        raise AssertionError("Explicit CV Save requires the current ROS ROI input")
    input_token = deepcopy(source.roi_input_token_payload())
    context_revision = panel.current_selection_context_token().stable_key
    packets = []
    jobs = panel.context_ports.jobs
    yield ex.wait(lambda: not jobs.is_running and panel.save_btn.isEnabled(),
                  "Результат обработки готов к сохранению", 20)
    connection = jobs.work_completed.connect(lambda *packet: packets.append(packet), Qt.ConnectionType.DirectConnection)
    try:
        yield from actions.click(panel.save_btn)
        yield ex.wait(lambda: bool(packets) and not jobs.is_running, "Результат обработки сохранён", 35)
    finally:
        QObject.disconnect(connection)
    if len(packets) != 1 or not packets[0][1].ok or not isinstance(packets[0][1].value, dict):
        raise AssertionError("Explicit CV Save did not finish one successful owner archive job")
    if packets[0][0].context_revision != context_revision:
        raise AssertionError("Explicit CV Save belongs to another selection context")
    saved = packets[0][1].value
    path = Path(saved["path"]).resolve(strict=True)
    if not path.is_relative_to(root) or path.stat().st_size > 8 * 1024 * 1024:
        raise AssertionError("CV archive is outside its owned session or exceeds its read budget")
    raw = path.read_bytes()
    document = json.loads(raw)
    run = document["cv_run"]
    roi = document["roi"]
    if (run["method_key"] != "Contours" or run["run_kind"] != "single_method"
            or run["metadata"]["execution_recipe_hash"] != expected["recipe_sha256"]
            or tuple(roi[key] for key in ("x", "y", "w", "h")) != tuple(expected["roi"])):
        raise AssertionError("Saved CV archive differs from the accepted recipe or source ROI")
    assets = [asset for asset in run["outputs"]["assets"] if asset["kind"] == "contours_json"]
    if len(assets) != 1:
        raise AssertionError("Saved CV archive has no unambiguous contour data")
    contour_path = (root / assets[0]["artifact_ref"]).resolve(strict=True)
    if not contour_path.is_relative_to(root) or contour_path.stat().st_size > 8 * 1024 * 1024:
        raise AssertionError("Saved contour data escaped its archive or exceeds its read budget")
    contour_raw = contour_path.read_bytes()
    if sha256(contour_raw).hexdigest() != assets[0]["sha256"].removeprefix("sha256:"):
        raise AssertionError("Saved contour artifact failed its integrity check")
    contours = json.loads(contour_raw)["contours"]
    if len(contours) != 2 or contours != expected["contours_roi_px"]:
        raise AssertionError("Explicit CV Save changed the accepted contour coordinates")
    current_source = panel.context_ports.input.capture_selected_roi(panel)
    if (current_source is None or current_source.roi_input_token_payload() != input_token
            or panel.current_selection_context_token().stable_key != context_revision
            or navigation.runs["plate_contours"] != expected
            or panel._last_execution_recipe_hash != expected["recipe_sha256"]
            or panel.method_params_editor.get_params() != parameters
            or get_current_algo_mode_key(panel) != "Contours"
            or get_current_algo_ui_mode(panel) != "single_method"):
        raise AssertionError("Explicit CV Save replaced the accepted run or recipe")
    evidence = {"owner": "CVPanel.save_btn", "accepted_run_id": expected["run_id"],
                "archive_run_id": run["run_id"], "archive_path": str(path),
                "archive_sha256": sha256(raw).hexdigest(), "recipe_sha256": expected["recipe_sha256"],
                "contours_count": 2, "coordinates_verified": True, "accepted_run_preserved": True}
    ex.final_evidence["ros_cv_result_save"] = evidence
    return [evidence]
