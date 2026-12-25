"""Geometry plans for numeric editing, alignment, distribution and keyboard moves."""

from PySide6.QtCore import QCoreApplication

from visual_authoring import GeometryBounds
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_geometry,
)
from screen_selector.selector.application.authoring.geometry_transaction import (
    FrameGeometryTransaction,
)
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    report_block,
)
from screen_selector.selector.ui.authoring.frames.context import edit_reason, item_for


def capture(controller, subjects):
    reason = edit_reason(controller, subjects)
    if reason:
        report_block(controller, reason)
        return None
    if not controller.finalize_pending_geometry_edit(trigger="frame_action"):
        return None
    return FrameGeometryTransaction(
        controller.frame_document,
        (0, 0),
        tuple(s.id for s in subjects if s.kind.value == "element"),
        tuple(s.id for s in subjects if s.kind.value == "feature"),
    )


def geometries_for(controller, subjects):
    return {
        (s.kind.value, s.id): frame_geometry(item_for(controller, s)) for s in subjects
    }


def union_bounds(geometries):
    values = [g.bounds for g in geometries.values()]
    return GeometryBounds(
        min(b.left for b in values),
        min(b.top for b in values),
        max(b.right for b in values),
        max(b.bottom for b in values),
    )


def resize_plan(geometries, target):
    before = union_bounds(geometries)
    if any(
        (old > 0 and new < 1) or (old == 0 and new != 0)
        for old, new in ((before.width, target.width), (before.height, target.height))
    ):
        raise ValueError("Frame dimensions must be positive")
    sx = target.width / before.width if before.width else 1
    sy = target.height / before.height if before.height else 1
    def x(value):
        # Preserve authored outer edges exactly: a floating-point overshoot
        # would be expanded by ScreenElement's covering pixel bounds.
        if value == before.left:
            return target.left
        if value == before.right:
            return target.right
        return target.left + (value - before.left) * sx

    def y(value):
        if value == before.top:
            return target.top
        if value == before.bottom:
            return target.bottom
        return target.top + (value - before.top) * sy

    return {
        key: geometry.transformed_to_bounds(
            GeometryBounds(
                x(geometry.bounds.left), y(geometry.bounds.top),
                x(geometry.bounds.right), y(geometry.bounds.bottom),
            )
        )
        for key, geometry in geometries.items()
    }


def apply_plan(controller, subjects, planner, *, label):
    session = capture(controller, subjects)
    if session is None:
        return False
    try:
        plans = planner(geometries_for(controller, subjects))
        if not session.current() or not session.allowed():
            return False
        session.apply_geometries(plans)
        return session.finish(label=label)
    except Exception:
        session.cancel()
        raise
    finally:
        controller.update_view()


def nudge(controller, subjects, dx, dy):
    return apply_plan(
        controller,
        subjects,
        lambda items: {
            key: geometry.translated(dx, dy) for key, geometry in items.items()
        },
        label=QCoreApplication.translate("FrameActions", "Сдвинуть выбранные области"),
    )


def arrange(controller, subjects, operation):
    def plan(items):
        active = controller.selection_subject
        anchor = items.get(
            (active.kind.value, active.id), next(iter(items.values()))
        ).bounds
        result = {}
        if operation.startswith("distribute_"):
            horizontal = operation == "distribute_x"
            ordered = sorted(
                items.items(),
                key=lambda pair: (
                    pair[1].bounds.left if horizontal else pair[1].bounds.top
                ),
            )
            first, last = ordered[0][1].bounds, ordered[-1][1].bounds
            sizes = [
                g.bounds.width if horizontal else g.bounds.height for _, g in ordered
            ]
            start = first.left if horizontal else first.top
            end = last.right if horizontal else last.bottom
            gap = (end - start - sum(sizes)) / (len(ordered) - 1)
            for (key, geometry), size in zip(ordered, sizes):
                bounds = geometry.bounds
                result[key] = geometry.translated(
                    start - bounds.left if horizontal else 0,
                    0 if horizontal else start - bounds.top,
                )
                start += size + gap
            return result
        for key, geometry in items.items():
            b = geometry.bounds
            x, y, w, h = b.left, b.top, b.width, b.height
            if operation == "left":
                x = anchor.left
            elif operation == "right":
                x = anchor.right - w
            elif operation == "top":
                y = anchor.top
            elif operation == "bottom":
                y = anchor.bottom - h
            elif operation == "center_x":
                x = anchor.center[0] - w / 2
            elif operation == "center_y":
                y = anchor.center[1] - h / 2
            elif operation == "width":
                w = anchor.width
            elif operation == "height":
                h = anchor.height
            elif operation == "size":
                w, h = anchor.width, anchor.height
            else:
                raise ValueError(f"Unknown arrangement: {operation}")
            result[key] = geometry.transformed_to_bounds(
                GeometryBounds.from_xywh(x, y, w, h)
            )
        return result

    try:
        return apply_plan(
            controller,
            subjects,
            plan,
            label=QCoreApplication.translate(
                "FrameActions", "Упорядочить выбранные области"
            ),
        )
    except ValueError:
        report_block(
            controller,
            QCoreApplication.translate(
                "FrameGeometryDialog",
                "Эти размеры не образуют допустимую область. Увеличьте размер.",
            ),
        )
        return False
