"""Canvas ownership adapter for the Qt-free RegionDraft boundary."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.creation_tools import (
    CreationSpec,
    creation_spec_for_mode,
)
from screen_selector.selector.application.region_draft import (
    RegionDraftContext,
    RegionDraftIssueCode,
    RegionDraftOwnerToken,
)
from screen_selector.selector.application.mode_status_hints import mode_status_message


def region_draft_context_for_controller(
    controller,
    *,
    mode=None,
    spec: CreationSpec | None = None,
    tool_options: Mapping[str, object] | None = None,
    pixel_input_token=None,
) -> RegionDraftContext:
    canvas = getattr(controller, "canvas_controller", controller)
    resolved_spec = spec or creation_spec_for_mode(
        getattr(canvas, "mode", None) if mode is None else mode
    )
    if resolved_spec is None:
        raise ValueError("Active Canvas mode is not a creation mode")
    source_size = _source_size(canvas)
    return RegionDraftContext.create(
        spec=resolved_spec,
        owner=current_region_draft_owner(
            canvas,
            pixel_input_token=pixel_input_token,
        ),
        source_size=source_size,
        source_revision_token=str(getattr(canvas, "geometry_source_revision_token")()),
        tool_options=tool_options,
    )


def current_region_draft_owner(
    controller,
    *,
    pixel_input_token=None,
) -> RegionDraftOwnerToken:
    canvas = getattr(controller, "canvas_controller", controller)
    session = getattr(canvas, "interaction_session", None)
    lease = getattr(session, "gesture_lease", None)
    view = getattr(canvas, "view", None)
    pane_id = str(
        getattr(lease, "pane_id", "") or getattr(view, "pane_id", "") or "primary"
    )
    source_revision = int(getattr(canvas, "source_revision", 0) or 0)
    context_revision = int(getattr(canvas, "context_revision", 0) or 0)
    material_revision = int(
        getattr(pixel_input_token, "material_revision", source_revision)
        or source_revision
    )
    coordinate_token = _coordinate_token(canvas, pixel_input_token)
    return RegionDraftOwnerToken(
        pane_id=pane_id,
        interaction_lease_id=int(getattr(lease, "lease_id", 0) or 0),
        mode_revision=int(getattr(canvas, "mode_revision", 0) or 0),
        source_revision=source_revision,
        context_revision=context_revision,
        material_revision=material_revision,
        tool_options_revision=int(
            getattr(canvas, "magnetic_lasso_options_revision", 0) or 0
        ),
        coordinate_space_token=coordinate_token,
    )


def region_draft_is_current(controller, draft, *, pixel_input_token=None) -> bool:
    return draft.context.is_current(
        current_region_draft_owner(
            controller,
            pixel_input_token=pixel_input_token,
        )
    )


def undo_polygon_vertex(controller) -> bool:
    draft = controller.region_draft
    if draft is None or draft.shape != "polygon":
        return False
    if not region_draft_is_current(controller, draft) or len(draft.points) <= 1:
        controller.reset_state()
    else:
        controller.region_draft = draft.undo_polygon_point()
    updater = getattr(controller.main_window_logic, "update_status_bar", None)
    if callable(updater):
        updater(mode_status_message(draft.context.spec.mode.value))
    controller.canvas_controller.update_view()
    return True


def reject_polygon_completion(controller, result) -> None:
    if any(issue.code is RegionDraftIssueCode.STALE_OWNER for issue in result.issues):
        controller.reset_state()
        return
    # Validation must not discard editable vertices. The user can undo the
    # last point and complete the same draft after correcting its boundary.
    updater = getattr(controller.main_window_logic, "update_status_bar", None)
    if callable(updater):
        updater(
            QCoreApplication.translate(
                "RegionDraft",
                "Полигон не создан. Проверьте размер, число вершин и пересечения. Backspace/Del удаляет последнюю вершину, Esc отменяет контур.",
            )
        )


def _coordinate_token(canvas, pixel_input_token) -> str:
    if pixel_input_token is not None:
        token = getattr(pixel_input_token, "coordinate_space_token", None)
        if token:
            return str(token)
        fingerprint = getattr(pixel_input_token, "fingerprint", None)
        if fingerprint:
            return str(fingerprint)
    source_token = str(getattr(canvas, "geometry_source_revision_token")())
    return f"{source_token}:context:{int(getattr(canvas, 'context_revision', 0) or 0)}"


def _source_size(canvas) -> tuple[int, int] | None:
    image_context = getattr(canvas, "image_context", None)
    raw_size = dict(getattr(image_context, "raw_size_px", {}) or {})
    width = int(raw_size.get("w", 0) or 0)
    height = int(raw_size.get("h", 0) or 0)
    return (width, height) if width > 0 and height > 0 else None


__all__ = [
    "current_region_draft_owner",
    "region_draft_context_for_controller",
    "region_draft_is_current",
    "reject_polygon_completion",
    "undo_polygon_vertex",
]
