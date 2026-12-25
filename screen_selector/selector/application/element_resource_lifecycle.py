from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ElementResourceCleanupResult:
    element_id: str
    persisted_runs_removed: int = 0
    persisted_selections_removed: int = 0
    persisted_paths_removed: int = 0
    runtime_states_removed: int = 0
    errors: tuple[str, ...] = ()

    @property
    def success(self) -> bool:
        return not self.errors


def cleanup_removed_element_resources(
    main_window,
    element_id: str,
    *,
    canvas_controller=None,
) -> ElementResourceCleanupResult:
    """Release every resource aggregate owned by a removed selector element."""
    target_id = str(element_id or "").strip()
    errors: list[str] = []
    run_count = selection_count = path_count = history_count = 0

    canvas = canvas_controller or getattr(main_window, "canvas_controller", None)
    # A project Undo command restores the domain aggregate, so deleting its
    # owned files here would make the restored model point at missing bytes.
    # Keep the manifest/artifacts as a tombstone until a later compaction pass
    # can prove that no history entry references them.
    if getattr(main_window, "project_undo_service", None) is not None:
        logger.info(
            "Deferring element resource cleanup while project history is active: %s",
            target_id,
        )
        return ElementResourceCleanupResult(element_id=target_id)

    data_manager = getattr(canvas, "data_manager", None)
    purge = getattr(data_manager, "purge_element_cv_resources", None)
    if not callable(purge):
        if getattr(data_manager, "current_manifest_index", None) is not None:
            errors.append("cv_resource_store_unavailable")
        else:
            logger.debug(
                "Element has no loaded CV resource store; persisted cleanup is not required element=%s",
                target_id,
            )
    else:
        try:
            report = purge(target_id)
            run_count = len(tuple(getattr(report, "run_ids", ()) or ()))
            selection_count = len(
                tuple(getattr(report, "selection_ids", ()) or ())
            )
            path_count = len(tuple(getattr(report, "deleted_paths", ()) or ()))
            errors.extend(str(item) for item in tuple(report.errors or ()))
        except Exception as exc:
            logger.exception(
                "Element resource cleanup failed in CV store element=%s",
                target_id,
                exc_info=exc,
            )
            errors.append(f"cv_resource_cleanup_failed: {exc}")

    panel = getattr(main_window, "cv_panel_widget", None) if main_window else None
    discard = getattr(panel, "discard_element_history", None)
    if callable(discard):
        try:
            history_count = int(discard(target_id) or 0)
        except Exception as exc:
            logger.exception(
                "Element runtime CV history cleanup failed element=%s",
                target_id,
                exc_info=exc,
            )
            errors.append(f"cv_runtime_history_cleanup_failed: {exc}")

    frame_capture = (
        getattr(main_window, "frame_bound_series_capture_controller", None)
        if main_window
        else None
    )
    release_frame = getattr(frame_capture, "release_element", None)
    if callable(release_frame):
        try:
            if not release_frame(target_id, reason="element_resource_lifecycle"):
                errors.append("frame_bound_resource_cleanup_failed")
        except Exception as exc:
            logger.exception(
                "Frame-bound resource cleanup failed element=%s",
                target_id,
                exc_info=exc,
            )
            errors.append(f"frame_bound_resource_cleanup_failed: {exc}")

    result = ElementResourceCleanupResult(
        element_id=target_id,
        persisted_runs_removed=run_count,
        persisted_selections_removed=selection_count,
        persisted_paths_removed=path_count,
        runtime_states_removed=history_count,
        errors=tuple(errors),
    )
    if result.success:
        logger.info(
            "Element resources released element=%s runs=%s selections=%s paths=%s runtime_states=%s",
            target_id,
            run_count,
            selection_count,
            path_count,
            history_count,
        )
    else:
        logger.error(
            "Element resource cleanup incomplete element=%s errors=%s",
            target_id,
            list(result.errors),
        )
    return result
