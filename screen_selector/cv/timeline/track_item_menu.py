"""Connect recorded-action and CV marks to the existing interval editor."""
from __future__ import annotations

from copy import deepcopy
from typing import Mapping

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMenu

from .metrics_binding import capture_frame_manager, scope_for_frame



def timeline_menu_scope(host, frame_index: int):
    """Freeze cheap source metadata across a popup's nested Qt event loop."""
    manager = capture_frame_manager(host.timeline_frame_source, host.timeline_metrics_source)
    return (
        id(host.timeline_frame_source),
        id(manager),
        host._state.frame_count,
        host.frame_projection.generation,
        host._state.source_type,
        host._state.can_scrub,
        host._recording_state,
        host._cleanup_started,
        getattr(manager, "timeline_id", None),
        getattr(manager, "timeline_revision", None),
        getattr(manager, "external_source_generation", None),
        deepcopy(scope_for_frame(manager, frame_index)),
    )


def show_track_item_menu(host, payload: Mapping, global_position: object) -> bool:
    """Return whether this menu owns the item; keep interval state in its owner."""
    if payload.get("kind") not in {"action_sequence", "action_cv", "cv_timeline_result"}:
        return False
    try:
        start = int(payload["start_frame"])
        end = int(payload["end_frame"])
    except (KeyError, TypeError, ValueError):
        return True
    if not 0 <= start <= end < host._state.frame_count:
        return True

    scope = timeline_menu_scope(host, start)
    menu = QMenu(host)
    select_action = menu.addAction(QCoreApplication.translate('TimelineTrackItemMenu', "Выделить диапазон"))
    select_action.setObjectName("selectTrackItemRangeAction")
    add_action = menu.addAction(QCoreApplication.translate('TimelineTrackItemMenu', "Добавить диапазон к выделению"))
    add_action.setObjectName("addTrackItemRangeAction")
    try:
        selected = menu.exec(host._menu_global_position(global_position))
        if selected not in (select_action, add_action):
            return True
        if host._cleanup_started:
            return True
        if timeline_menu_scope(host, start) != scope:
            host.warning_emitted.emit(QCoreApplication.translate('TimelineTrackItemMenu', "Таймлайн изменился. Выберите отметку повторно."))
            return True
        additive = selected is add_action
        coordinator = host._selection_coordinator
        coordinator.handle_interval_selection_started(start, additive)
        coordinator.handle_interval_selection_finished(start, end, additive)
        host.set_selection_details_expanded(True)
        return True
    finally:
        menu.deleteLater()
