"""Commit a verified background result to its original canonical Canvas ROI."""

from copy import deepcopy

from screen_selector.cv.auto_tune.background_contracts import BackgroundCVReceipt
from screen_selector.cv.deferred_binding import binding_from_request, PROPERTY_KEY
from .authoring.cv_state import (
    CanvasCVState, CanvasCVLifecycle, lifecycle_from_state,
    PROPERTY_KEY as LIFECYCLE_KEY,
)


def publish_background_cv_result(main_window, *, frozen, request, result, validate_target,
                                 prepared=None, replace_image_path="", annotation="",
                                 clear_transient_state=True):
    from screen_selector.cv.results.cv_saver import persist_background_cv_bundle

    if prepared is None:
        prepared = persist_background_cv_bundle(
            frozen=frozen, request=request, result=result, validate_target=validate_target,
        )
    if prepared.execution_recipe_hash != request.execution_recipe_hash or not prepared.run_id:
        raise ValueError("Background CV bundle has no verified recipe/run identity")
    element = validate_target()
    binding = binding_from_request(request)
    target = frozen.target
    state = CanvasCVState(
        target.element_id, target.context.stable_key, CanvasCVLifecycle.READY,
        result_saved=True, result={
            "run_id": prepared.run_id, "artifact_ref": prepared.artifact_ref,
            "artifact_sha256": str(prepared.metadata.get("primary_output_sha256") or ""),
        },
    )
    lifecycle = lifecycle_from_state(
        state, binding, target.context.to_dict(),
        source_identity=str((element.properties or {}).get("geometry_source_sha256")
                            or (element.properties or {}).get("geometry_source_revision")
                            or binding["source_sha256"] or binding["source_ref"]),
    )
    updated = deepcopy(element)
    if prepared.region_rgba is not None:
        _register_prepared_region(prepared.entry, prepared.region_rgba, frozen.series_kind)
    if replace_image_path:
        updated.image_series = [entry for entry in updated.image_series
                                if entry.image_path != replace_image_path]
    if annotation:
        prepared.entry.annotation = annotation
    if not clear_transient_state:
        _prepare_annotation_request(prepared.entry)
    updated.image_series.append(prepared.entry)
    if prepared.entry.region_id and not updated.properties.get("primary_region_id"):
        updated.properties["primary_region_id"] = prepared.entry.region_id
    updated.properties[PROPERTY_KEY] = binding
    updated.properties[LIFECYCLE_KEY] = lifecycle
    # No event loop or worker handoff between this last check and owner mutation.
    validate_target()
    main_window.canvas_controller.update_element(updated)
    actual = main_window.selection_manager.get_element_by_id(target.element_id)
    if (actual is None or actual.uuid_val != target.element_uuid
            or actual.properties.get(PROPERTY_KEY) != binding
            or actual.properties.get(LIFECYCLE_KEY) != lifecycle
            or not any(entry.cv_run_id == prepared.run_id for entry in actual.image_series)):
        raise RuntimeError("Canvas rejected the background CV publication")
    deferred = getattr(main_window, "deferred_cv_binding", None)
    if deferred is not None and clear_transient_state:
        deferred.cv_states._items.pop(target.element_id, None)
    if not clear_transient_state:
        _request_annotation(main_window, target.element_id, prepared.entry)
    return BackgroundCVReceipt(
        target.request_id, target.element_id, target.element_uuid, True, "published",
        request.execution_recipe_hash, prepared.run_id, prepared.artifact_ref,
    )


def publish_prepared_cv_series(main_window, *, guard, entry, replace_image_path="",
                               region_rgba=None, series_kind="cv_result"):
    """Attach already written evidence to the exact original owner, without I/O."""
    element = guard.validate()
    updated = deepcopy(element)
    if region_rgba is not None:
        _register_prepared_region(entry, region_rgba, series_kind)
    if replace_image_path:
        updated.image_series = [existing for existing in updated.image_series
                                if existing.image_path != replace_image_path]
    updated.image_series.append(entry)
    _prepare_annotation_request(entry)
    if entry.region_id and not updated.properties.get("primary_region_id"):
        updated.properties["primary_region_id"] = entry.region_id
    guard.validate()
    main_window.canvas_controller.update_element(updated)
    actual = main_window.selection_manager.get_element_by_id(element.id)
    if (actual is None or actual.uuid_val != element.uuid_val
            or not any(item.cv_run_id == entry.cv_run_id for item in actual.image_series)):
        raise RuntimeError("Canvas rejected the CV series publication")
    _request_annotation(main_window, element.id, entry)


def _register_prepared_region(entry, rgba, kind):
    from screen_selector.cv.segmentation.models import register_region_with_view, get_region_for_view
    view = register_region_with_view(rgba, "auto", entry.image_path)
    region = get_region_for_view(view)
    if region is not None:
        region.kind = kind
    entry.region_id = view.region_id


def _prepare_annotation_request(entry):
    from .annotation_requirement_policy import ACTION_CV_RESULT_SAVED, TARGET_KIND_IMAGE_SERIES_ENTRY
    entry.annotation_request_action = ACTION_CV_RESULT_SAVED
    entry.annotation_request_target_kind = TARGET_KIND_IMAGE_SERIES_ENTRY


def _request_annotation(main_window, element_id, entry):
    from .annotation_requirement_policy import (
        ACTION_CV_RESULT_SAVED, TARGET_KIND_IMAGE_SERIES_ENTRY, request_voice_annotation_on_canvas,
    )
    request_voice_annotation_on_canvas(
        main_window.canvas_controller, target_id=entry.annotation_target_id,
        target_kind=TARGET_KIND_IMAGE_SERIES_ENTRY, action=ACTION_CV_RESULT_SAVED,
        has_existing_annotation=bool(str(entry.annotation or "").strip()),
        metadata={"element_id": element_id, "kind": "cv_result", "cv_run_id": entry.cv_run_id},
    )
