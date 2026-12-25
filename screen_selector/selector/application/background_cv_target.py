"""Selector authority for a captured ROI, independent of active selection."""

from screen_selector.cv.auto_tune.background_contracts import (
    BackgroundCVTarget, canonical_json,
)


def element_source_identity(element) -> str:
    properties = element.properties or {}
    return canonical_json({key: value for key, value in properties.items()
                           if key.startswith("geometry_source_")
                           or key in {"geometry_coordinate_space", "frame_binding"}})


def element_processing_identity(element) -> str:
    properties = element.properties or {}
    return canonical_json({
        "binding": properties.get("cv_compute_binding"),
        "series": [str(getattr(entry, "cv_run_id", "") or "")
                   for entry in element.image_series],
    })


def project_identity(main_window) -> tuple[int, str, str]:
    canvas = main_window.canvas_controller
    generation = int(canvas._project_generation)
    project_ref = str(canvas.current_project_file_path or "").strip()
    project_ref = project_ref or f"runtime-project:{generation}"
    session = str(main_window.screenshot_manager.session_data_path or "")
    return generation, project_ref, session


def validate_background_target(main_window, target: BackgroundCVTarget):
    if project_identity(main_window) != (
        target.project_generation, target.project_ref, target.session_path,
    ):
        raise ValueError("project_or_session_changed")
    element = main_window.selection_manager.get_element_by_id(target.element_id)
    if element is None or str(element.uuid_val) != target.element_uuid:
        raise ValueError("target_removed_or_replaced")
    if int(element.geometry_revision) != target.context.geometry_revision:
        raise ValueError("target_geometry_revision_changed")
    pending = getattr(getattr(main_window.canvas_controller,
                              "_geometry_edit_manager", None), "session", None)
    if pending is not None and target.element_id in pending.snapshots:
        raise ValueError("target_geometry_editing")
    if canonical_json(element.geometry_v1.to_payload()) != target.geometry_json:
        raise ValueError("target_geometry_changed")
    if element_source_identity(element) != target.source_identity_json:
        raise ValueError("target_source_changed")
    if element_processing_identity(element) != target.binding_before_json:
        raise ValueError("target_processing_changed")
    return element
