"""Real pointer gestures and the composed Selector undo router."""

from PySide6.QtCore import Qt

from .selection import require


def same_bounds(actual, expected, tolerance=2):
    return all(abs(a-b) <= tolerance for a, b in zip(actual, expected))


def move_undo(scene, kinds):
    scene.tool("select")
    yield "Select/move tool activated"
    for column, kind in enumerate(kinds):
        x = 30 + column * 200
        subject = scene.add(kind, (x, 60, x+80, 140))
        initial = scene.bounds(subject)
        baseline = scene.history.stack.index()
        scene.click(x+40, 100)
        yield f"{kind}: single click"
        require(scene.bounds(subject) == initial, "Click moved geometry")
        require(scene.history.stack.index() == baseline, "Click created an undo command")
        scene.press(x+40, 100)
        yield f"{kind}: hold inside frame"
        scene.move(x+65, 115, held=True)
        yield f"{kind}: drag preview"
        with scene.accept_geometry_change():
            scene.release(x+65, 115)
        yield f"{kind}: release commits movement"
        moved = scene.bounds(subject)
        require(same_bounds(moved, (x+25, 75, x+105, 155)), f"{kind}: unexpected drag geometry {moved}")
        require(scene.history.stack.index() == baseline+1, "Drag did not create exactly one undo command")
        scene.action("selectorUndoAction")
        yield f"{kind}: Undo movement"
        require(scene.bounds(subject) == initial, "Undo did not restore original bounds")
        scene.action("selectorRedoAction")
        yield f"{kind}: Redo movement"
        require(scene.bounds(subject) == moved, "Redo did not restore moved bounds")


def resize(scene, kinds):
    scene.tool("universal")
    yield "Universal tool activated"
    for column, kind in enumerate(kinds):
        x = 40 + column * 200
        subject = scene.add(kind, (x, 60, x+80, 140))
        initial = scene.bounds(subject)
        baseline = scene.history.stack.index()
        scene.move(x, 100)
        yield f"{kind}: hover left boundary"
        require(bool(scene.view.resize_handles_to_draw), "Resize handles are absent on boundary")
        require(scene.view.cursor().shape() == Qt.CursorShape.SizeHorCursor, "Boundary cursor does not indicate resize")
        scene.press(x, 100)
        scene.move(x-20, 100, held=True)
        yield f"{kind}: resize preview"
        scene.key(Qt.Key.Key_Escape)
        scene.release(x-20, 100)
        yield f"{kind}: Escape cancels resize"
        require(scene.bounds(subject) == initial, "Escape did not roll back resize preview")
        require(scene.history.stack.index() == baseline, "Cancelled resize wrote history")
        scene.move(x, 100)
        scene.press(x, 100)
        scene.move(x-20, 100, held=True)
        with scene.accept_geometry_change():
            scene.release(x-20, 100)
            # Resize can remain a multipass draft until focus/selection changes.
            scene.click(610, 310)
        yield f"{kind}: resize commits"
        require(same_bounds(scene.bounds(subject), (x-20, 60, x+80, 140)), "Resize changed incorrect boundary")
        scene.action("selectorUndoAction")
        yield f"{kind}: Undo resize"
        require(scene.bounds(subject) == initial, "Undo did not restore original size")
