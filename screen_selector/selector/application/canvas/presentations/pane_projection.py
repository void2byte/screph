"""Apply one resolved frame to a pane without owning descriptor or document state."""

import logging
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationPaneStatus,
    CanvasPresentationStatus,
    CanvasPresentationKind,
    CanvasPresentationIssue,
)

logger = logging.getLogger(__name__)


def project_frame_to_pane(
    pane, frame, *, projection_hub
) -> CanvasPresentationPaneStatus:
    status = CanvasPresentationPaneStatus(
        status=frame.status,
        stale=frame.status is CanvasPresentationStatus.STALE,
        canvas_read_only=not frame.canvas_interaction_eligible,
        unmapped=not frame.canvas_interaction_eligible
        and frame.status is CanvasPresentationStatus.READY,
        badges=(frame.kind.value,)
        + (
            (frame.status.value,)
            if frame.status is not CanvasPresentationStatus.READY
            else ()
        ),
        issues=frame.issues,
    )
    pane.set_presentation_status(status)
    view = pane.canvas_view
    previous_frame = getattr(view, "presentation_frame", None)
    previous_identity = (
        str(getattr(previous_frame, "presentation_id", "") or ""),
        int(getattr(previous_frame, "material_revision", -1)),
        int(getattr(previous_frame, "content_revision", -1)),
    )
    next_identity = (
        str(frame.presentation_id or ""),
        int(frame.material_revision),
        int(frame.content_revision),
    )
    if previous_identity != next_identity:
        clear_scoped = getattr(
            projection_hub,
            "clear_scoped_overlays_for_view",
            None,
        )
        if callable(clear_scoped):
            cleared_count = clear_scoped(view)
            if cleared_count:
                logger.info(
                    "Canvas presentation-scoped overlays cleared: "
                    "pane=%s previous=%s current=%s count=%s",
                    pane.pane_id,
                    previous_identity[0],
                    next_identity[0],
                    cleared_count,
                )
    apply_frame = getattr(pane.canvas_view, "apply_presentation_frame", None)
    frame_accepted = True
    if callable(apply_frame):
        frame_accepted = apply_frame(frame) is not False
    if frame_accepted:
        replay_overlays = getattr(
            projection_hub,
            "replay_overlays_for_view",
            None,
        )
        if callable(replay_overlays):
            replay_overlays(view)
    if frame.status is CanvasPresentationStatus.READY and not frame_accepted:
        issue = CanvasPresentationIssue(
            code="presentation_frame_rejected",
            message=(
                "The canvas view rejected the presentation frame because "
                "its source, context, or geometry is not current."
            ),
            severity="error",
        )
        status = CanvasPresentationPaneStatus(
            status=CanvasPresentationStatus.INVALID,
            stale=True,
            canvas_read_only=True,
            unmapped=True,
            badges=(frame.kind.value, CanvasPresentationStatus.INVALID.value),
            issues=(issue,),
        )
        pane.set_presentation_status(status)
        logger.error(
            "Canvas presentation frame rejected by pane: pane=%s "
            "presentation=%s kind=%s source_revision=%s "
            "context_revision=%s geometry=%s",
            pane.pane_id,
            frame.presentation_id,
            frame.kind.value,
            frame.source_revision,
            frame.context_revision,
            frame.geometry,
        )
    display_available = getattr(
        pane,
        "set_presentation_display_available",
        None,
    )
    if callable(display_available):
        display_available(
            frame.status is CanvasPresentationStatus.READY
            and frame_accepted
            and frame.kind is not CanvasPresentationKind.SOURCE
        )
    status_setter = getattr(pane, "set_status_badges", None)
    if callable(status_setter):
        status_setter(status.badges, status.issues)
    return status
