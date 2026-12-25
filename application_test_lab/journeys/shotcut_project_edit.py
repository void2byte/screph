"""Reopen an Agent-authored project, edit real Canvas/CV controls, save and reopen."""

from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QToolTip

from screen_selector.cv.deferred_binding import element_binding
from screen_selector.selector.domain.selection_subject import SelectionSubject
from .base import LiveJourneyExecution
from .explorer_items_runtime import prepare_cv_runtime
from . import cv

SCENARIO_ID = "shotcut.project-edit"


def select(ex, element):
    ex.scene.tool("select")
    ex.scene.click((element.x1+element.x2)/2, (element.y1+element.y2)/2)
    yield ex.settle()
    ex.check("Canvas click selects the saved object", element.id, ex.canvas.selection_subject.id,
             matches=ex.canvas.selection_subject == SelectionSubject.element(element.id))
    ex.panel.auto_recalculate_result_chk.setChecked(False)
    ex.panel.auto_apply_future_chk.setChecked(False)
    yield ex.wait(lambda: not cv.jobs(ex).is_running, "Selection CV restoration reached idle")


def compute(ex, element, label):
    ex.selector.cv_panel_scroll.ensureWidgetVisible(ex.panel.apply_now_btn)
    packets = []
    def completed(request, result, publication):
        packets.append((request, result, publication))
    cv.jobs(ex).completed.connect(completed)
    try:
        runs = yield from cv.apply(ex, SelectionSubject.element(element.id))
    finally:
        cv.jobs(ex).completed.disconnect(completed)
    receipt = getattr(ex.panel, "_published_result_observation", None)
    if receipt is None:
        raise AssertionError("Manual Apply has no current accepted result")
    mask = np.array(ex.panel.last_mask, copy=True) if ex.panel.last_mask is not None else None
    row = {"element_id": element.id, "name": element.name, "run_ids": sorted(runs),
           "receipt": asdict(receipt), "nonzero": int(np.count_nonzero(mask)) if mask is not None else None}
    packet = next((p for p in packets if p[1].request.job_id == receipt.job_id), None)
    if packet is None or not packet[2].accepted:
        raise AssertionError("No exact accepted publication for the visible result")
    if (packet[0].context_revision != ex.panel.current_selection_context_token().stable_key
            or packet[0].execution_recipe_hash != ex.panel._last_execution_recipe_hash):
        raise AssertionError("Accepted result differs from the current ROI or recipe")
    row["recipe_hash"] = packet[0].execution_recipe_hash
    row["status"] = str(packet[1].value.frame.normalized_status())
    row["text"] = str(packet[1].value.frame.text or "")
    ex.final_evidence.setdefault("manual_runs", {})[label] = row
    if mask is not None:
        from screen_selector.cv.utils.roi import numpy_mask_to_qimage
        numpy_mask_to_qimage(mask).save(str(ex.output / (label+"-mask.png")))
    ex.screenshot(label)
    return mask


def parameter(ex, step_id, key, value, label):
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode
    editor = ex.panel.pipeline_editor.linear_editor
    single = get_current_algo_ui_mode(ex.panel) == "single_method"
    if single:
        dialog = None
        control = ex.panel.method_params_editor._widgets[key]
        ex.selector.cv_panel_scroll.ensureWidgetVisible(control)
    else:
        editor.reveal_step(step_id)
        card = editor.step_presentation_widget(step_id)
        ex.selector.cv_panel_scroll.ensureWidgetVisible(card.settings_btn)
        QTest.mouseClick(card.settings_btn, Qt.MouseButton.LeftButton)
        yield ex.wait(lambda: step_id in editor._step_settings_windows,
                      "User opened the CV step parameter dialog")
        dialog = editor._step_settings_windows[step_id]
        control = dialog._widgets[key]
    widget = control.primary_widget() if hasattr(control, "primary_widget") else control
    if dialog is not None:
        dialog._scroll.ensureWidgetVisible(widget)
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    if isinstance(widget, QComboBox):
        index = widget.findData(value)
        if index < 0:
            raise AssertionError(f"CV parameter choice is unavailable: {key}={value}")
        QTest.keyClick(widget, Qt.Key.Key_Home)
        for _ in range(index):
            QTest.keyClick(widget, Qt.Key.Key_Down)
    else:
        QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(widget, str(value))
    # Commit by leaving the editor. Return would activate the dialog's default
    # VLM tuning button and is not part of this manual parameter demonstration.
    QTest.keyClick(widget, Qt.Key.Key_Tab)
    yield ex.settle()
    actual = (ex.panel.method_params_editor.get_params()[key] if single
              else next(s for s in editor.get_spec().steps if s.id == step_id).params[key])
    ex.check("Typed CV parameter reached the owner recipe", value, actual, matches=actual == value)
    (dialog or ex.panel.method_params_editor).grab().save(str(ex.output / (label+"-parameter.png")))
    if dialog is not None:
        dialog.close()
    yield ex.settle()


def save_and_reopen(ex, path, expected_geometry):
    handler = ex.selector.action_handler
    profile = handler.get_save_profile()
    environment = replace(profile.result_project.python_environment,
                          enabled=False, sync_dependencies=False, allow_network=False)
    handler.set_save_profile(replace(profile, result_project=replace(
        profile.result_project, python_environment=environment)), persist_user_settings=False)
    if not handler.quick_save():
        raise RuntimeError("Normal Save flow could not publish the edited project and CV delivery")
    new_sha = sha256(path.read_bytes()).hexdigest()
    if not ex.canvas.load_project(str(path)):
        raise RuntimeError("Edited project could not reopen")
    yield ex.settle()
    for identity, expected in expected_geometry.items():
        loaded = ex.canvas.elements_map[identity]
        actual = [loaded.x1, loaded.y1, loaded.x2, loaded.y2]
        ex.check("Save/reopen preserves the user's Canvas edit", expected, actual,
                 matches=actual == expected)
    ex.final_evidence.update(edited_project=str(path), edited_sha256=new_sha,
                            new_model_requests=False, input_actuation=False)
    (ex.output / "editing-receipt.json").write_text(json.dumps(ex.final_evidence,
        ensure_ascii=False, indent=2), encoding="utf-8")


def drag_boundary(ex, identity, side, distance):
    element = ex.canvas.elements_map[identity]
    before = [element.x1, element.y1, element.x2, element.y2]
    start = element.x1 if side == "left" else element.x2
    middle = (element.y1 + element.y2) / 2
    ex.scene.tool("universal")
    ex.scene.move(start, middle)
    yield ex.settle()
    ex.scene.press(start, middle)
    ex.scene.move(start + distance, middle, held=True)
    with ex.scene.accept_geometry_change():
        ex.scene.release(start + distance, middle)
        ex.scene.click(30, 30)
    yield ex.settle()
    element = ex.canvas.elements_map[identity]
    expected = list(before)
    expected[0 if side == "left" else 2] += distance
    actual = [element.x1, element.y1, element.x2, element.y2]
    ex.check("User resized the Canvas search ROI", expected, actual, matches=actual == expected)
    return actual


def shotcut_project_edit(ex):
    path = Path(ex.parameters["project_path"]).resolve(strict=True)
    if sha256(path.read_bytes()).hexdigest() != ex.parameters["project_sha256"]:
        raise ValueError("Working project changed before UI review")
    ex.final_evidence["input_project"] = str(path)
    ex.final_evidence["input_sha256"] = ex.parameters["project_sha256"]
    yield from prepare_cv_runtime(ex)
    ocr = Path(ex.parameters["tesseract_path"]).resolve(strict=True)
    ex.preserve_setting("cv.ocr.tesseract_path", str(ocr))
    if not ex.canvas.load_project(str(path)):
        raise RuntimeError("Normal Selector project load failed")
    yield ex.settle()
    ex.selector.showMaximized()
    ex.selector.resizeDocks([ex.selector.capture_dock], [520], Qt.Orientation.Vertical)
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
    yield ex.settle()
    image = ex.canvas.image_source.image
    ex.scene.view.set_scale_factor(min(1., (ex.scene.view.width()-25)/image.width(),
                                      (ex.scene.view.height()-25)/image.height()))
    ex.canvas.set_object_display_mode("all")
    ex.canvas.update_view()
    elements = {e.name: e for e in ex.canvas.elements_map.values()}
    ex.check("Normal reopen restores editable objects", 3, len(elements),
             matches=set(elements) == {"green_scene", "source_controls", "export_button"})
    ex.final_evidence["authored_bindings"] = {n: element_binding(e) for n, e in elements.items()}
    ex.screenshot("reopened-project")
    if ex.parameters.get("preview_only"):
        ex.selector.fit_image_action.trigger()
        yield ex.settle()
        ex.screenshot("overview")
        for name, element in elements.items():
            yield from select(ex, element)
            ex.selector.fit_image_action.trigger()
            ex.selector.cv_panel_scroll.ensureWidgetVisible(ex.panel.pipeline_editor)
            QTest.mouseMove(ex.selector.menuBar(), QPoint(450, 10))
            QToolTip.hideText()
            yield ex.settle()
            ex.screenshot("view-"+name)
        code_file = str(ex.parameters.get("code_file") or "").strip()
        if code_file:
            from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
            source = Path(code_file).resolve(strict=True)
            if source.name != "automation.py" or source.parent != path.parents[2]:
                raise ValueError("Code must be the automation.py adjacent to this delivered project")
            checksum = sha256(source.read_bytes()).hexdigest()
            window = open_codegen_workspace_file(source.parent, source, project_json=path,
                                                  settings_manager=ex.selector.settings_manager)
            window.showMaximized()
            yield ex.wait(lambda: window.isVisible(), "The native-authored file is open in Screph Code")
            yield ex.settle()
            window.grab().save(str(ex.output / "code-open.png"))
            ex.final_evidence.update(code_file=str(source), code_sha256=checksum,
                                    code_left_open=True, model_request_sent=False)
            ex.selector.raise_()
            ex.selector.activateWindow()
            yield ex.settle()
            ex.check("Opening Code preserves native bytes", checksum,
                     sha256(source.read_bytes()).hexdigest(),
                     matches=sha256(source.read_bytes()).hexdigest() == checksum)
        ex.check("Review leaves canonical project unchanged", ex.parameters["project_sha256"],
                 sha256(path.read_bytes()).hexdigest(),
                 matches=sha256(path.read_bytes()).hexdigest() == ex.parameters["project_sha256"])
        return
    refinement = ex.parameters.get("refinement", "none")
    if refinement != "none":
        expected = {e.id: [e.x1, e.y1, e.x2, e.y2] for e in elements.values()}
        if refinement == "source_bounds":
            element = elements["source_controls"]
            yield from select(ex, element)
            before = list(expected[element.id])
            yield from drag_boundary(ex, element.id, "left", -12)
            changed = yield from drag_boundary(ex, element.id, "right", 12)
            expected[element.id] = changed
            ex.final_evidence["geometry_edit"] = {"before": before, "after": changed,
                                                   "via": "Canvas boundary drag"}
            element = ex.canvas.elements_map[element.id]
            yield from select(ex, element)
            mask = yield from compute(ex, element, "source-expanded")
            ex.check("Expanded Source ROI still detects the handles", True,
                     mask is not None and bool(np.count_nonzero(mask)),
                     matches=mask is not None and bool(np.count_nonzero(mask)))
        elif refinement == "negative_green":
            element = elements["green_scene"]
            yield from select(ex, element)
            yield from compute(ex, element, "green-before")
            from screen_selector.cv.panel.constants import get_current_algo_ui_mode
            if get_current_algo_ui_mode(ex.panel) == "single_method":
                step_id = ""
            else:
                hsv = [s for s in ex.panel.pipeline_editor.get_spec().steps if s.type == "hsv_mask"]
                if len(hsv) != 1:
                    raise AssertionError("Expected exactly one editable HSV operation")
                step_id = hsv[0].id
            yield from parameter(ex, step_id, "v_min", 255, "saved-negative")
            empty = yield from compute(ex, element, "saved-negative")
            ex.check("Saved negative control removes green pixels", 0, int(np.count_nonzero(empty)),
                     matches=empty is not None and not np.count_nonzero(empty))
        else:
            raise ValueError(f"Unknown refinement: {refinement}")
        yield from save_and_reopen(ex, path, expected)
        return
    for name in ("source_controls", "export_button", "green_scene"):
        element = elements[name]
        yield from select(ex, element)
        yield from compute(ex, element, name)
        if name == "export_button":
            ocr_steps = [s for s in ex.panel.pipeline_editor.get_spec().steps if s.type == "text_ocr"]
            if len(ocr_steps) != 1:
                raise AssertionError("One editable native OCR step required")
            yield from parameter(ex, ocr_steps[0].id, "language", "rus+eng", "ocr-language")
            yield from compute(ex, element, "russian-export")
            text = ex.final_evidence["manual_runs"]["russian-export"]["text"]
            ex.check("User-selected OCR language reads the real Russian label", "Экспорт", text,
                     matches="экспорт" in text.casefold())
    green_id = elements["green_scene"].id
    green = ex.canvas.elements_map[green_id]
    baseline = [green.x1, green.y1, green.x2, green.y2]
    ex.scene.tool("universal")
    middle = (green.y1+green.y2)/2
    ex.scene.move(green.x1, middle)
    yield ex.settle()
    ex.scene.press(green.x1, middle)
    ex.scene.move(green.x1-20, middle, held=True)
    with ex.scene.accept_geometry_change():
        ex.scene.release(baseline[0]-20, middle)
        ex.scene.click(30, 30)
    yield ex.settle()
    green = ex.canvas.elements_map[green_id]
    changed = [green.x1, green.y1, green.x2, green.y2]
    ex.check("User resized the Canvas search ROI", [baseline[0]-20, *baseline[1:]], changed,
             matches=changed == [baseline[0]-20, *baseline[1:]])
    ex.final_evidence["geometry_edit"] = {"before": baseline, "after": changed, "via": "Canvas boundary drag"}
    yield from select(ex, green)
    normal = yield from compute(ex, green, "expanded-roi")
    spec = ex.panel.pipeline_editor.get_spec()
    hsv = [s for s in spec.steps if s.type == "hsv_mask" and s.enabled]
    if len(hsv) != 1 or normal is None or not np.count_nonzero(normal):
        raise AssertionError("Native recipe has no one editable HSV step and nonempty mask")
    step_id, original = hsv[0].id, hsv[0].params["v_min"]
    yield from parameter(ex, step_id, "v_min", 255, "changed")
    empty = yield from compute(ex, green, "threshold-255")
    ex.check("User parameter changes actual CV pixels", 0, int(np.count_nonzero(empty)),
             matches=empty is not None and not np.count_nonzero(empty))
    yield from parameter(ex, step_id, "v_min", original, "restored")
    restored = yield from compute(ex, green, "threshold-restored")
    ex.check("Restoring parameter reproduces the result", True, np.array_equal(normal, restored),
             matches=np.array_equal(normal, restored))
    # This example runs in the prepared Screph runtime. Save must regenerate
    # CV delivery, while creating/installing another environment is unnecessary.
    yield from save_and_reopen(ex, path, {green_id: changed})


def create_execution(context, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
        journey=shotcut_project_edit, parent=parent, prepare=False, retain_project=True)
