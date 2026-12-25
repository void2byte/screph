"""Live: put another timeline frame under the markup of a frame.

Without a project the journey shoots two frames and marks up a small family.
With ``project_path`` it opens a disposable copy of a real project and moves
the markup of ``from_frame_index`` onto ``to_frame_index``. Either way it goes
through the Agent/MCP tool ``canvas.replace_markup_image`` of the running
Selector: preview, apply, Capture's delete guard, Save with validation, Undo.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from time import perf_counter

from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from .base import PrerequisiteUnavailable
from .persistence import clear

SCENARIO_ID = "selector.markup-frame-transfer"
KIND = "canvas.replace_markup_image"


def _frame_ref(manager, index):
    ref = manager.timeline_mapping_service().resolve_placement(index).source_frame_ref
    ordinal = "" if ref.source_frame_ordinal is None else int(ref.source_frame_ordinal)
    return f"{ref.asset_id}@{ref.asset_revision_id}:{ordinal}"


def _show_frame(ex, capture, manager, index):
    canvas = ex.canvas
    expected = _frame_ref(manager, index)
    capture.controller.go_to_frame(index)
    yield ex.wait(lambda: canvas.image_source is not None
                  and str(canvas.image_source.frame_ref or "") == expected
                  and bool(canvas.image_source.context.source_image_sha256),
                  f"Frame {index} is published on Canvas", seconds=60)
    return expected


def _bound_ids(canvas, frame_ref):
    def ids(store):
        return sorted(str(key) for key, item in store.items()
                      if (item.properties or {}).get("geometry_source_frame_ref") == frame_ref)
    return ids(canvas.elements_cache), ids(canvas.features_cache)


def _synthetic(ex, capture):
    """Two shots of the same screen and a parent with a child on the first."""
    from screen_selector.selector.application.canvas.source_identity import source_properties
    from screen_selector.selector.domain.models import ScreenElement

    canvas = ex.canvas
    yield from clear(ex, False)

    def shoot(color):
        previous = getattr(canvas.image_source, "frame_ref", None)
        shot = QImage(640, 360, QImage.Format.Format_RGB32)
        shot.fill(QColor(color))
        if not capture.add_captured_frame(QPixmap.fromImage(shot)):
            raise AssertionError("Capture refused the synthetic screenshot")
        return previous

    previous = shoot("#e9edf2")
    yield ex.wait(lambda: canvas.image_source is not None and canvas.image_source.frame_ref != previous
                  and bool(canvas.image_source.context.source_image_sha256), "First shot is published")
    token = canvas.geometry_source_revision_token()
    binding = {**source_properties(canvas), "geometry_source_revision": token}
    parent = ScreenElement(100, 80, 300, 200, name="panel", properties=dict(binding))
    child = ScreenElement(120, 100, 180, 140, name="button", properties=dict(binding))
    canvas.create_element(parent)
    canvas.create_element(child)
    if canvas._relation_service().establish_hierarchy(parent.id, child.id) is None:
        raise AssertionError("Selector refused the hierarchy of the synthetic markup")
    previous = shoot("#dfe6f2")
    yield ex.wait(lambda: canvas.image_source is not None and canvas.image_source.frame_ref != previous
                  and bool(canvas.image_source.context.source_image_sha256), "Second shot is published")
    return 0, 1


def markup_frame_transfer(ex):
    if QApplication.instance().property("screph.test_mode") is not True:
        raise PrerequisiteUnavailable("A managed Application Test Lab session is required")
    from ai_agent.adapters.canvas_markup_transfer import (
        CanvasMarkupTransferAgentAdapter, canvas_markup_transfer_specs,
    )
    from ai_agent.contracts import ActionRequest, ActionStatus
    from screen_selector.selector.application.element_commands import ElementCommandService

    capture = ex.selector.screen_capture_widget
    canvas = ex.canvas
    yield ex.wait(lambda: not ex.selector.frame_service.startup_pending
                  and not capture.is_media_import_pending(), "Normal startup completed")
    ex.defer(canvas.set_object_display_mode, canvas.object_display_mode)
    canvas.set_object_display_mode("current_image")
    manager = capture.controller.model.frame_manager
    baseline = project = None
    if ex.parameters["project_path"]:
        from .project_performance import _validation_issues, _validation_report, open_project_copy
        _source, _digest, _payload, baseline = yield from open_project_copy(ex)
        project = ex.final_evidence["working_project"]
        source_index, target_index = ex.parameters["from_frame_index"], ex.parameters["to_frame_index"]
        if min(source_index, target_index) < 0:
            raise PrerequisiteUnavailable("Укажите номера исходного и целевого кадров проекта")
    else:
        source_index, target_index = yield from _synthetic(ex, capture)

    source_ref = _frame_ref(manager, source_index)
    target_ref = yield from _show_frame(ex, capture, manager, target_index)
    yield ex.settle(0.3)
    before_elements, before_features = _bound_ids(canvas, source_ref)
    all_ids = (sorted(canvas.elements_cache), sorted(canvas.features_cache), sorted(canvas.edges_map))
    guard = capture.controller._timeline_markup_references
    ex.check("Source frame holds markup before the move", True, bool(before_elements or before_features),
             matches=bool(before_elements or before_features))
    ex.final_evidence["before"] = {
        "source_frame": source_index, "target_frame": target_index, "source_ref": source_ref,
        "target_ref": target_ref, "elements": len(before_elements), "features": len(before_features),
        "screenshot": ex.screenshot("01-target-frame-before")}

    service = ElementCommandService(canvas)
    adapter = CanvasMarkupTransferAgentAdapter(canvas, element_commands=service)
    spec = next(item for item in canvas_markup_transfer_specs() if item.kind == KIND)
    arguments = {"from_frame_index": source_index}
    attempts = []
    for extra in ({}, {"partial": "clip", "outside": "keep", "allow_family_split": True}):
        started = perf_counter()
        action = ActionRequest(KIND, {
            "expected_revision": service.inspect_objects({})["revision"], **arguments, **extra})
        prepared = adapter.preview(action, spec)
        attempts.append({"arguments": extra, "status": prepared.status.value,
                         "error_code": prepared.error_code,
                         "seconds": round(perf_counter() - started, 2),
                         "refusal": {key: value for key, value in dict(prepared.output_payload or {}).items()
                                     if key in {"reason", "count", "target_size"}}})
        if prepared.status == ActionStatus.PREVIEW or prepared.error_code not in {
                "agent.canvas.transfer_out_of_bounds", "agent.canvas.transfer_splits_family"}:
            break
    ex.final_evidence["preview_attempts"] = attempts
    ex.check("Preview lists the move and its consequences", "preview", prepared.status.value,
             matches=prepared.status == ActionStatus.PREVIEW)
    if prepared.status != ActionStatus.PREVIEW:
        raise AssertionError(f"Preview was refused: {prepared.error_code} {prepared.output_payload}")
    plan = prepared.preview_payload
    consequences = plan["consequences"]
    references = [image for row in consequences["cv_bindings"] for image in row["reference_images"]]
    ex.final_evidence["plan"] = {
        "from": plan["from"], "to": plan["to"], "counts": plan["counts"], "decision": plan["decision"],
        "excluded": plan["excluded"],
        "hierarchy_splits": consequences["hierarchy_split_count"],
        "relations_becoming_cross_frame": consequences["relations_becoming_cross_frame_count"],
        "descendants_on_other_frames": len(consequences["descendants_on_other_frames"]),
        "cv_bindings": dict(Counter(row["binding"] for row in consequences["cv_bindings"])),
        "reference_images": {
            "total": len(references),
            "compared": sum(bool(image.get("checked")) for image in references),
            "pixels_equal": sum(bool(image.get("pixels_equal")) for image in references),
            "not_compared": dict(Counter(image.get("reason", "") for image in references
                                         if not image.get("checked")))},
        "feature_assets_stale": len(consequences["feature_assets_stale"]),
        "clip_groups_to_review": consequences["clip_groups_to_review"],
        "source_frame_released": consequences["source_frame"]["released"],
        "temporal_tracks_on_source_frame": consequences["temporal_tracks_on_source_frame"],
        "notes": consequences["notes"]}
    ex.check("Preview changes nothing", (before_elements, before_features), _bound_ids(canvas, source_ref),
             matches=_bound_ids(canvas, source_ref) == (before_elements, before_features))

    history = ex.selector.project_undo_service.stack.count()
    started = perf_counter()
    applied = adapter.apply(replace(action, confirmed=True, preview_token=prepared.preview_token), spec)
    apply_seconds = round(perf_counter() - started, 2)
    ex.check("Markup is moved by one reviewed command", "applied", applied.status.value,
             matches=applied.status == ActionStatus.APPLIED)
    if applied.status != ActionStatus.APPLIED:
        raise AssertionError(f"Apply failed: {applied.error_code} {applied.output_payload}")
    yield ex.settle(0.5)
    receipt = applied.output_payload
    moved = set(receipt["moved"]) | set(receipt["clipped"]) | set(receipt["fitted"])
    ex.check("One project-history entry", history + 1, ex.selector.project_undo_service.stack.count(),
             matches=ex.selector.project_undo_service.stack.count() == history + 1)
    ex.check("Object IDs and relations are kept", all_ids,
             (sorted(canvas.elements_cache), sorted(canvas.features_cache), sorted(canvas.edges_map)),
             matches=(sorted(canvas.elements_cache), sorted(canvas.features_cache),
                      sorted(canvas.edges_map)) == all_ids)
    target_elements, target_features = _bound_ids(canvas, target_ref)
    ex.check("Moved objects are bound to the target frame", True,
             moved <= set(target_elements) | set(target_features),
             matches=moved <= set(target_elements) | set(target_features))
    remaining = guard([(source_index, source_index)])
    ex.check("Capture's delete guard matches the receipt", receipt["source_frame"]["released"],
             not remaining["element_ids"] and not remaining["feature_ids"],
             matches=receipt["source_frame"]["released"]
             == (not remaining["element_ids"] and not remaining["feature_ids"]))
    canvas.update_view()
    drawn = set(ex.scene.view.elements_to_draw)
    moved_elements = moved & set(canvas.elements_cache)
    hidden = set(canvas.hidden_element_ids)
    ex.check("Moved elements are drawn on the target frame", True, moved_elements - hidden <= drawn,
             matches=moved_elements - hidden <= drawn)
    ex.final_evidence["applied"] = {
        "seconds": apply_seconds, "moved": len(receipt["moved"]), "clipped": len(receipt["clipped"]),
        "fitted": len(receipt["fitted"]), "kept": len(receipt["kept"]), "deleted": len(receipt["deleted"]),
        "cv_bindings": dict(Counter(receipt["cv_bindings"].values())),
        "source_frame": {key: receipt["source_frame"][key] for key in ("remaining_count", "released")},
        "screenshot": ex.screenshot("02-target-frame-after")}

    if project and ex.parameters["save"]:
        started = perf_counter()
        saved = canvas.data_manager.save_annotations(project)
        ex.check("Project saves after the move", True, bool(saved), matches=bool(saved))
        if not saved:
            raise AssertionError(str(canvas.data_manager.current_save_diagnostics))
        validation = _validation_report(project)
        introduced = sorted(_validation_issues(validation) - _validation_issues(baseline))
        ex.final_evidence["save"] = {"seconds": round(perf_counter() - started, 1),
                                     "status": validation["status"], "new_issues": introduced[:40]}
        ex.check("Saved project has no new validation issues",
                 {"input_status": baseline["status"], "new_issues": []},
                 {"input_status": validation["status"], "new_issues": introduced[:20]},
                 matches=not introduced and (validation["status"] == "ok") == (baseline["status"] == "ok"))
        after_save = guard([(source_index, source_index)])
        ex.check("Source frame stays released after Save", remaining, after_save, matches=after_save == remaining)

    undone = ex.selector.project_undo_service.undo()
    yield ex.settle(0.5)
    ex.check("One Undo returns the markup to the source frame", (before_elements, before_features),
             _bound_ids(canvas, source_ref),
             matches=bool(getattr(undone, "ok", undone))
             and _bound_ids(canvas, source_ref) == (before_elements, before_features))
    if project:
        # A large project left dirty is written synchronously at close and
        # outlasts the managed shutdown deadline: store the autosave here.
        ok, _path = canvas.data_manager.save_auto_save_now()
        ex.check("Autosave after Undo", True, bool(ok), matches=bool(ok))


def create_execution(context, parameters, parent=None):
    from .base import LiveJourneyExecution
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=markup_frame_transfer, parent=parent, prepare=False,
                                retain_project=bool(parameters.get("project_path")))
