"""Mount the trusted contribution and execute its draft through the real CV UI."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QPlainTextEdit, QSpinBox

from ..applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from ..journeys.base import PrerequisiteUnavailable
from ..plugin_scenario import (_capture, _input, _read_connection, _reveal, _select, _widget)
from .fixtures import (HEIGHT, VALUE_MIN, WIDTH, digest, image, verify_result, write_input)


def click(ex, widget):
    yield from _reveal(ex, widget, control=True)
    presentation = getattr(ex, "presentation", None)
    if presentation is not None:
        yield from presentation.click(widget)
    else:
        from ..demo_gestures import _click_point
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=_click_point(widget, widget.window(), None))


def fill(ex, widget, value):
    yield from _reveal(ex, widget, control=True)
    presentation = getattr(ex, "presentation", None)
    if presentation is not None:
        yield from presentation.fill(widget, value)
    else:
        widget.setFocus()
        QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(widget, str(value))
        QTest.keyClick(widget, Qt.Key.Key_Tab)


def source(ex):
    if ex.scene is None:
        raise RuntimeError("Plugin film requires the standard CanvasScene owner (manage_canvas=True)")
    ex.selector.ensure_capture_ui(show=True)
    # Full-image mode is an executing command, not a passive input preference:
    # checking it on an empty Canvas warns, checking it later runs CV. Use an
    # exact authored ROI and the ordinary explicit Apply action instead.
    for name, value in (("auto_recalculate_result_chk", False), ("auto_apply_future_chk", False),
                        ("apply_to_full_image_chk", False)):
        ex.preserve_check(getattr(ex.panel, name), value)
    ex.panel.automatic_compute.invalidate()
    yield ex.wait(lambda: not ex.panel.context_ports.jobs.is_running, "CV owner is idle before source import", 30)
    fixture = write_input(ex.output)
    scope = OwnedPhotoCaptureScope(ex, audit_name="plugin_film_capture")
    ex.fixture_capture_scope = scope
    scope.replace_photo(fixture["path"])
    capture = ex.selector.screen_capture_widget
    capture.go_to_frame(0)
    def ready():
        current = ex.canvas.image_source
        if current is None or current.image.isNull():
            return False
        from ..guided_tour.recording import image_digest
        from PySide6.QtGui import QImage
        pixels = image()
        expected = QImage(pixels.data, WIDTH, HEIGHT, pixels.strides[0], QImage.Format.Format_BGR888).copy()
        return bool(current.source_ref and current.frame_ref and current.context.source_image_sha256
                    and image_digest(current.image) == image_digest(expected))
    yield ex.wait(ready, "Canvas displays the exact deterministic input through Capture", 30)
    for name in ("show_overlay_chk", "fill_overlay_chk"):
        ex.preserve_check(getattr(ex.panel, name), False)
    ex.scene.view.set_scale_factor(min(ex.scene.view.width() / (WIDTH+40), ex.scene.view.height() / (HEIGHT+40)))
    ex.final_evidence["training_input"] = fixture
    ex.film_source_binding = source_binding(ex)
    ex.final_evidence["training_source_binding"] = ex.film_source_binding
    return fixture


def source_binding(ex):
    """Read the current native source; this never reinstalls lost pixels."""
    from ..guided_tour.recording import image_digest
    current = ex.canvas.image_source
    if current is None or current.image.isNull() or not ex.canvas.has_source_image():
        raise AssertionError("The teaching image is no longer the real Canvas source")
    return {"source_ref": current.source_ref, "frame_ref": current.frame_ref,
            "source_image_sha256": current.context.source_image_sha256,
            "qimage_sha256": image_digest(current.image)}


def require_source(ex, boundary):
    expected = getattr(ex, "film_source_binding", None)
    if expected is None:
        return
    actual = source_binding(ex)
    ex.check("Teaching source survives " + boundary, expected, actual, matches=expected == actual)


def select_input(ex):
    """Fixture defines the input region; selection is an actual Canvas click."""
    require_source(ex, "input region preparation")
    if not hasattr(ex, "film_input_subject"):
        from .authoring_text import source_title
        ex.film_input_subject = ex.scene.add("ordinary", (0, 0, WIDTH, HEIGHT),
                                            name=source_title(ex.parameters.get("narration_locale", "ru-RU")))
    ex.scene.tool("select")
    ex.scene.click(WIDTH / 2, HEIGHT / 2)
    yield ex.wait(lambda: ex.canvas.selection_subject == ex.film_input_subject,
                  "Actual Canvas click selects the full teaching-image region", 10)
    yield ex.wait(lambda: ex.panel.context_ports.input.capture_selected_roi(ex.panel) is not None,
                  "CV input owner resolves the authored teaching region", 10)
    # Selection can restore its own view preferences. The already-preserved
    # manual-compute controls retain this journey's explicit Run boundary.
    ex.panel.auto_recalculate_result_chk.setChecked(False)
    ex.panel.auto_apply_future_chk.setChecked(False)
    ex.panel.apply_to_full_image_chk.setChecked(False)
    ex.panel.automatic_compute.invalidate()
    snapshot = ex.panel.context_ports.input.capture_selected_roi(ex.panel)
    if tuple(snapshot.rect) != (0., 0., float(WIDTH), float(HEIGHT)) or not np.array_equal(snapshot.image, image()):
        raise AssertionError("Selected ROI does not contain the exact teaching input")
    ex.film_input_lineage = snapshot.lineage
    ex.film_input_token = snapshot.roi_input_token_payload()
    ex.final_evidence["training_input_region"] = {"element_id": ex.film_input_subject.id,
        "rect": list(snapshot.rect), "input_sha256": digest(snapshot.image), "selection": "actual_canvas_click"}


def context(ex, *, trusted=True):
    from application_plugins.manifest import read_manifest
    from mode_plugins.catalog import get_registry
    from screen_selector.cv.extension_policy import panel_context
    path = Path(str(ex.parameters.get("plugin_path", ""))).expanduser()
    if not path.is_absolute():
        raise PrerequisiteUnavailable("Select the explicit trusted personal plugin path")
    passive = read_manifest(path)
    ex.parameters["plugin_id"] = passive.id
    manifest, _config, _settings = _input(ex)
    if trusted:
        _read_connection(ex, manifest)
    candidates = [p for p in get_registry().contexts("industrial") if p.id == manifest.id]
    ex.check("Fresh registry contains this industrial plugin", 1, len(candidates), matches=len(candidates) == 1)
    spec = candidates[0]
    requested = str(ex.parameters.get("context_id") or manifest.id)
    ex.check("Generated plugin retained the requested context", requested, spec.context, matches=requested == spec.context)
    picker = ex.selector.program_mode_combo
    original = picker.selection(picker.currentIndex())
    ex.defer(_select, picker, *original)
    require_source(ex, "before personal-context switch")
    _select(picker, "industrial", spec.context)
    yield ex.wait(lambda: panel_context(ex.panel) == ("industrial", spec.context), "Personal context selected through actual mode action", 20)
    host = ex.panel.extension_host
    if host.error or manifest.id not in host.mounts:
        raise AssertionError("Personal CV contribution did not mount: " + str(host.error))
    roots = list(host.mounts[manifest.id].containers.values())
    panel = _widget(roots, "filmPlanarPanel")
    yield from _reveal(ex, panel)
    require_source(ex, "personal-context admission and panel reveal")
    ex.final_evidence.update(plugin_path=str(manifest.root), plugin_id=manifest.id, context_id=spec.context,
                             plugin_panel_screenshot=_capture(ex, ex.selector, "plugin-panel-mounted"))
    return manifest, panel


def builtin(ex, beat):
    """Show existing CNC commands without executing machine/program operations."""
    from screen_selector.cv.extension_policy import panel_context
    picker = ex.selector.program_mode_combo
    original = picker.selection(picker.currentIndex())
    require_source(ex, "before existing CNC-context switch")
    _select(picker, "industrial", "cnc_planar")
    yield ex.wait(lambda: panel_context(ex.panel) == ("industrial", "cnc_planar"), "Existing planar CNC context is visible", 20)
    mount = ex.panel.extension_host.mounts.get("cnc")
    if mount is None:
        raise PrerequisiteUnavailable("Existing planar CNC example is unavailable")
    roots = list(mount.containers.values())
    panel = _widget(roots, "cncPlanarWorkspace")
    yield from _reveal(ex, panel)
    require_source(ex, "existing CNC-context admission and panel reveal")
    yield from ex.film_cue(beat, window=ex.selector, target=panel)
    for name in ("cncConfigure_work_area", "cncConfigure_stock", "cncConfigure_fixture", "cncConfigure_exclusion", "cncOpenRuntime"):
        control = _widget(roots, name, QAbstractButton)
        yield from _reveal(ex, control, control=True)
        ex.check("Existing CNC example command is available: " + name, True,
                 control.isEnabled(), matches=control.isEnabled())
        if getattr(ex, "presentation", None) is not None:
            yield from ex.presentation.point(control)
    ex.final_evidence.setdefault("builtin_example", []).append(_capture(ex, ex.selector, "builtin-cnc-" + beat))
    yield from ex.film_barrier()
    _select(picker, *original)
    yield ex.wait(lambda: panel_context(ex.panel) == original, "Original context restored after existing example")
    require_source(ex, "return from existing CNC context")


def prepare(ex, panel, *, refined):
    from screen_selector.cv.pipeline.result_identity import displayed_publication
    before = displayed_publication(ex.panel)
    yield from select_input(ex)
    value = _widget([panel], "filmValueMin", QSpinBox)
    yield from fill(ex, value, VALUE_MIN)
    ex.check("Material brightness field committed", VALUE_MIN, value.value(), matches=value.value() == VALUE_MIN)
    size_button = panel.findChild(QAbstractButton, "filmOpenSizes")
    ex.check("Size inspection belongs to the refined version", refined, size_button is not None,
             matches=(size_button is not None) == refined)
    ex.check("No trivial area field was added", None, panel.findChild(QSpinBox, "filmMinArea"),
             matches=panel.findChild(QSpinBox, "filmMinArea") is None)
    proposal = _widget([panel], "filmPipelineProposal", QPlainTextEdit)
    yield from click(ex, _widget([panel], "filmPreparePipeline", QAbstractButton))
    yield ex.wait(lambda: bool(panel.property("filmPreviewReceipt")), "Plugin previews through the published CV authoring port", 10)
    preview = json.loads(panel.property("filmPreviewReceipt"))
    if preview.get("executed") is not False or not proposal.toPlainText().strip():
        raise AssertionError("Plugin did not expose a nonexecuting reviewed proposal")
    yield from click(ex, _widget([panel], "filmApplyPipeline", QAbstractButton))
    yield ex.wait(lambda: bool(panel.property("filmApplyReceipt")), "Plugin explicitly applies the reviewed pipeline", 10)
    applied = json.loads(panel.property("filmApplyReceipt"))
    if applied.get("executed") is not False or applied.get("processing_mode") != "pipeline_linear":
        raise AssertionError("Applying plugin draft must activate linear processing without execution")
    spec = ex.panel.pipeline_editor.get_spec()
    steps = [s for s in spec.steps if s.enabled]
    wanted = ["hsv_mask", "extract_contours"]
    if [s.type for s in steps] != wanted or steps[0].params.get("v_min") != VALUE_MIN:
        raise AssertionError("Applied owner pipeline differs from the requested native plugin proposal")
    if displayed_publication(ex.panel) != before or ex.panel.context_ports.jobs.is_running:
        raise AssertionError("Plugin applied a draft but unexpectedly executed CV")
    evidence = {"preview": preview, "apply": applied, "steps": [asdict(s) for s in steps], "executed": False}
    ex.final_evidence["pipeline_authoring"] = evidence
    return evidence


def _saved_run_ids(canvas, element_id):
    """Publication replaces canonical elements; never retain their old object."""
    element = canvas.elements_map.get(element_id)
    return {entry.cv_run_id for entry in getattr(element, "image_series", ()) if entry.cv_run_id}


def run(ex, *, phase):
    """Exactly one native button click, captured publication, actual pixels."""
    from ..guided_tour.cv_methods import ApplyWatch
    from screen_selector.cv.pipeline.result_identity import displayed_publication
    from screen_selector.cv.pipeline.models import serialize_pipeline_spec, pipeline_spec_semantic_digest
    from screen_selector.cv.utils.roi import numpy_mask_to_qimage
    jobs, panel = ex.panel.context_ports.jobs, ex.panel
    yield ex.wait(lambda: not jobs.is_running, "CV owner is ready for an explicit Run", 20)
    before = displayed_publication(panel)
    input_element_id = ex.film_input_subject.id
    previous_run_ids = _saved_run_ids(ex.canvas, input_element_id)
    expected_pipeline = serialize_pipeline_spec(panel.pipeline_editor.get_spec())
    expected_pipeline_digest = pipeline_spec_semantic_digest(panel.pipeline_editor.get_spec())
    expected_owner = panel.execution_context.owner_id
    expected_context = panel.current_selection_context_token().stable_key
    watch = ApplyWatch(jobs)
    def complete(request, result, publication):
        try:
            watch.completed((request, result, publication, displayed_publication(panel),
                             np.array(panel.last_mask, copy=True),
                             [np.array(c, copy=True) for c in (panel.last_contours or [])]))
        except Exception as error:
            watch.error = str(error)
    links = [jobs.completed.connect(complete, Qt.ConnectionType.DirectConnection),
             panel.apply_now_btn.clicked.connect(watch.clicked, Qt.ConnectionType.DirectConnection)]
    try:
        yield from click(ex, panel.apply_now_btn)
        yield ex.wait(lambda: watch.packet is not None or bool(watch.error), "CV published a new result for this source and draft", 35)
        watch.require()
    finally:
        from PySide6.QtCore import QObject
        for link in links:
            QObject.disconnect(link)
    request, result, publication, display, mask, contours = watch.packet
    from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict
    actual_pipeline = deserialize_pipeline_spec_strict(json.loads(request.pipeline_json or "{}"))
    if (not result.ok or result.value is None or result.value.request is not request
            or not publication or not publication.accepted or not result.request.job_id
            or request.owner_id != expected_owner or request.context_revision != expected_context
            or request.ui_mode != "pipeline_linear" or request.live_preview or not request.force_save
            or request.execution_recipe_hash != publication.execution_recipe_hash
            or panel._last_execution_recipe_hash != request.execution_recipe_hash
            or pipeline_spec_semantic_digest(actual_pipeline) != expected_pipeline_digest
            or panel._last_applied_pipeline_json != request.pipeline_json
            or not np.array_equal(request.image, image())
            or tuple(request.roi_rect) != (0., 0., float(WIDTH), float(HEIGHT))
            or not request.input_token_json or not request.execution_recipe().lineage
            or request.execution_recipe().lineage != ex.film_input_lineage
            or any(request.roi_input_token().get(key) != value for key, value in ex.film_input_token.items())
            or not np.array_equal(mask, result.value.frame.mask)):
        raise AssertionError("New CV result failed source/request/recipe/publication identity checks")
    # current_result_receipt intentionally certifies selected single methods
    # only. Pipelines use the publication acknowledgement plus frozen request
    # and their native displayed ResultPublication, never that narrow facade.
    if display is not None and (display == before or display.run_id != result.request.job_id
                                or display.recipe_digest != request.execution_recipe_hash):
        raise AssertionError("Displayed pipeline publication belongs to another execution")
    receipt = {"format": "screph.observed-pipeline-publication.v1", "job_id": result.request.job_id,
               "owner_id": request.owner_id, "context_key": request.context_revision,
               "recipe_hash": request.execution_recipe_hash, "input_json": request.input_token_json,
               "params_json": request.params_json, "mask_digest": digest(mask),
               "publication": asdict(publication), "display": asdict(display) if display else None,
               "pipeline": json.loads(request.pipeline_json), "authored_pipeline": expected_pipeline}
    mask_path = ex.output / (phase + "-actual-mask.png")
    if not numpy_mask_to_qimage(mask).save(str(mask_path), "PNG"):
        raise OSError("Cannot preserve the actual accepted mask")
    contour_path = ex.output / (phase + "-actual-contours.json")
    contour_path.write_text(json.dumps([c.tolist() for c in contours]), encoding="utf-8")
    evidence = {"phase": phase, "accepted_publication": True, "receipt": receipt,
        "mask": {"path": str(mask_path), "sha256": sha256(mask_path.read_bytes()).hexdigest()},
        "contours": {"path": str(contour_path), "sha256": sha256(contour_path.read_bytes()).hexdigest()},
        "accepted_result_screenshot": _capture(ex, ex.selector, phase + "-accepted-result"),
        "input_sha256": digest(request.image), "actual_run": True,
        "saved_run_observation": {"element_id": input_element_id, "previous_ids": sorted(previous_run_ids)}}
    ex.final_evidence["cv_run"] = evidence
    publication_path = ex.output / (phase + "-accepted-publication.json")
    publication_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    evidence["accepted_publication_file"] = str(publication_path)
    evidence["checks"] = verify_result(mask, contours)
    yield ex.wait(lambda: not jobs.is_running, "Explicit CV job drained", 10)
    def new_saved_runs():
        current = _saved_run_ids(ex.canvas, input_element_id)
        evidence["saved_run_observation"]["current_ids"] = sorted(current)
        return current - previous_run_ids
    yield ex.wait(lambda: bool(new_saved_runs()), "Canonical owner exposes the new actual saved pipeline run", 20)
    saved_run_ids = new_saved_runs()
    if len(saved_run_ids) != 1:
        raise AssertionError("Explicit pipeline result did not create one actual saved CV run")
    saved_run_id = saved_run_ids.pop()
    evidence["cv_run_id"] = saved_run_id
    # The panel preview and Canvas contour overlay remain production-owned.
    yield from _reveal(ex, panel.preview)
    pixmap = panel.preview.pixmap()
    if pixmap is None or pixmap.isNull():
        raise AssertionError("Actual CV result preview is empty")
    preview = _capture(ex, ex.selector, phase + "-mask-preview")
    from ..guided_tour.mask_focus import _mask_tile, _tile_preview
    original_info_visible = ex.selector.info_dock.isVisible()
    ex.defer(ex.selector.info_dock.setVisible, original_info_visible)
    ex.selector.info_dock_tabs.show_information()
    yield ex.wait(lambda: _tile_preview(_mask_tile(ex.selector, saved_run_id)) is not None,
                  "InfoPanel displays the exact saved pipeline mask", 10)
    yield from _reveal(ex, _tile_preview(_mask_tile(ex.selector, saved_run_id)))
    saved_mask = _capture(ex, ex.selector, phase + "-saved-mask")
    if not panel.show_overlay_chk.isChecked():
        yield from click(ex, panel.show_overlay_chk)
    if panel.fill_overlay_chk.isChecked():
        yield from click(ex, panel.fill_overlay_chk)
    overlay = _capture(ex, ex.selector, phase + "-contour-overlay")
    evidence.update(preview_screenshot=preview, contour_screenshot=overlay, saved_mask_screenshot=saved_mask)
    return evidence
