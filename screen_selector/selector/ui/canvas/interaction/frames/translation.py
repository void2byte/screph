"""Atomic translation of the selected objects and explicitly included contents.

The gesture keeps bounded geometry snapshots. History is recorded once on release
through the project's mutation gateway; no command is emitted during pointer moves.
"""

from screen_selector.selector.application.authoring.geometry_transaction import (
    FrameGeometryTransaction,
)
from screen_selector.selector.ui.canvas.interaction.frames.picking import (
    choose_at_point,
    select_subject,
    subjects_at_point,
)


def participants(controller, *, selected=None):
    if selected is None:
        selected = controller.selection_set_payload()
    elements = set(selected["element_ids"])
    features = set(selected["feature_ids"])
    if getattr(controller, "move_selection_contents", False):
        pending = list(elements)
        children = {}
        for item in controller.elements_cache.values():
            children.setdefault(str(getattr(item, "parent_id", "") or ""), []).append(
                str(item.id)
            )
        while pending:
            for child in children.get(pending.pop(), ()):
                if child not in elements:
                    elements.add(child)
                    pending.append(child)
        features.update(
            str(item.id)
            for item in controller.features_cache.values()
            if str(item.owner_element_id) in elements
        )
    return tuple(sorted(elements)), tuple(sorted(features))


def _frame_selection(subject):
    kind = subject.kind.value
    return {
        "element_ids": (subject.id,) if kind == "element" else (),
        "feature_ids": (subject.id,) if kind == "feature" else (),
    }


def begin_selection_translation(controller, pos) -> bool:
    element_ids, feature_ids = participants(controller)
    if not element_ids and not feature_ids:
        # Without a selection set the selected frame is the Move tool's target:
        # it moves even where other frames overlap it under the pointer.
        element_ids, feature_ids = participants(
            controller, selected=_frame_selection(controller.selection_subject)
        )
    chosen = {("element", key) for key in element_ids} | {
        ("feature", key) for key in feature_ids
    }
    if not any(
        (subject.kind.value, subject.id) in chosen
        for subject in subjects_at_point(controller, pos, objects_only=True)
    ):
        subject = choose_at_point(controller, pos, objects_only=True)
        if subject is None:
            return False
        select_subject(controller, subject)
        controller.clear_selection_set(reason="move_single_frame")
        element_ids, feature_ids = participants(
            controller, selected=_frame_selection(subject)
        )
    if any(key not in controller.elements_cache for key in element_ids) or any(
        key not in controller.features_cache for key in feature_ids
    ):
        return True
    if not controller.finalize_pending_geometry_edit(trigger="move_selection_set"):
        return True
    session = FrameGeometryTransaction(
        controller.frame_document, (pos.x(), pos.y()), element_ids, feature_ids
    )
    if session.allowed():
        controller._selection_translation = session
    return True


def update_selection_translation(controller, pos, modifiers=None) -> bool:
    session = getattr(controller, "_selection_translation", None)
    if session is None:
        return False
    if not session.current():
        cancel_selection_translation(controller)
        return True
    from PySide6.QtCore import Qt
    from screen_selector.selector.ui.canvas.interaction.frames.constraints import (
        translation_delta,
    )

    session.delta = translation_delta(
        controller, session, pos, modifiers or Qt.KeyboardModifier.NoModifier
    )
    session.apply(*session.delta)
    controller.update_view()
    return True


def finish_selection_translation(controller) -> bool:
    session = getattr(controller, "_selection_translation", None)
    if session is None:
        return False
    controller._selection_translation = None
    # A published commit has already rebuilt the projection
    # (``publish_geometry``); a rejected or empty one restored the snapshot.
    if not session.finish():
        controller.update_view()
    return True


def cancel_selection_translation(controller, *, publish=True):
    session = getattr(controller, "_selection_translation", None)
    pending = getattr(controller, "_selection_drag", None)
    controller._selection_drag = None
    controller._selection_translation = None
    if session is not None:
        session.cancel()
        controller._update_cursor_shape(controller.current_mouse_pos)
        if publish:
            controller.update_view()
    return session is not None or pending is not None
