"""Resolve a command's explicit subject set and explain unavailable operations."""

from dataclasses import dataclass, field

from PySide6.QtCore import QCoreApplication

@dataclass
class FrameActionState:
    snap: bool = False
    keep_proportions: bool = False
    snap_to_grid: bool = False
    grid_size: int = 10
    vertex_edit_subject: object = None
    isolated: frozenset = field(default_factory=frozenset)
    clipboard: object = None


def item_for(controller, subject):
    return (
        controller.elements_cache
        if subject.kind.value == "element"
        else controller.features_cache
    ).get(subject.id)


def selected_frames(controller, subject=None, subjects=()):
    if subject in controller.selection_set and set(subjects).issubset(
        controller.selection_set
    ):
        values = controller.selection_set
    elif subjects:
        values = subjects
    elif controller.selection_set and (
        subject is None or subject in controller.selection_set
    ):
        values = controller.selection_set
    else:
        values = (subject or controller.selection_subject,)
    return tuple(
        dict.fromkeys(
            s
            for s in values
            if s.kind.value in {"element", "feature"}
            and item_for(controller, s) is not None
        )
    )


def edit_reason(controller, subjects, *, geometry=True):
    return controller.frame_document.reason(subjects, geometry=geometry)


def guarded_action(controller, subjects, callback):
    token = controller._object_marquee_context_token()
    items = tuple(item_for(controller, subject) for subject in subjects)

    def invoke():
        if token != controller._object_marquee_context_token() or any(
            item_for(controller, subject) is not item
            for subject, item in zip(subjects, items)
        ):
            from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
                report_block,
            )

            report_block(
                controller,
                QCoreApplication.translate(
                    "FrameActions", "Контекст изменился. Откройте меню снова."
                ),
            )
            return
        return callback()

    return invoke
