"""Focus, coordinates and reproducible command sequences on the real Canvas."""

import random

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPlainTextEdit, QToolButton

from ..canvas.geometry import same_bounds


def _visible_point(ex, x, y):
    view = ex.scene.view
    point = ex.scene.point(x, y)
    area = ex.selector.active_scroll_area
    area.ensureVisible(point.x(), point.y(), 20, 20)
    local = area.viewport().mapFromGlobal(view.mapToGlobal(point))
    ex.check("Pointer target is in the visible viewport", True,
             area.viewport().rect().contains(local), matches=area.viewport().rect().contains(local))


def coordinates(ex):
    scene = ex.scene
    frames = [scene.add(kind, (40+index*110, 50, 120+index*110, 130))
              for index, kind in enumerate(("ordinary", "dataset", "feature"))]
    source = ex.canvas.image_source
    for scale in (0.5, 1.0, 2.0):
        scene.view.set_scale_factor(scale)
        yield ex.settle()
        for index, subject in enumerate(frames):
            x, y = 80+index*110, 90
            _visible_point(ex, x, y)
            scene.move(x, y)
            scene.click(x, y)
            yield ex.settle()
            ex.check(f"Pick {subject.kind.value} at scale {scale}", subject.id,
                     ex.canvas.selection_subject.id, matches=ex.canvas.selection_subject == subject)
            with scene.accept_geometry_change():
                scene.press(x, y)
                scene.move(x+32, y+24, held=True)
                scene.release(x+32, y+24)
            yield ex.settle()
            expected = (72+index*110, 74, 152+index*110, 154)
            ex.check("Drag uses image coordinates", str(expected), list(scene.bounds(subject)),
                     matches=same_bounds(scene.bounds(subject), expected))
            scene.action("selectorUndoAction")
            yield ex.settle()
        ex.check("Zoom leaves canonical image unchanged", True, ex.canvas.image_source is source,
                 matches=ex.canvas.image_source is source)
    ex.final_evidence["display"] = {"device_pixel_ratio": scene.view.devicePixelRatioF(),
                                    "logical_dpi": scene.view.screen().logicalDotsPerInch()}
    workspace = ex.selector.canvas_workspace
    old_layout, old_active, old_view = workspace.layout_mode, workspace.active_pane().pane_id, scene.view
    old_scales = {pane.pane_id: pane.canvas_view.scale_factor for pane in workspace.panes()}
    old_sizes = workspace.splitter_size_state()
    try:
        if len(workspace.panes()) == 1:
            scene.action("canvasWorkspaceLayout_split_vertical")
        yield ex.settle()
        for pane in workspace.panes()[:2]:
            scene.view = pane.canvas_view
            scene.view.set_scale_factor(0.5)
            yield ex.settle()
            subject = frames[0]
            scene.click(80, 90)
            yield ex.settle()
            ex.check("Pointer activates its own pane", pane.pane_id, workspace.active_pane().pane_id,
                     matches=workspace.active_pane().pane_id == pane.pane_id)
            ex.check("Panes select the same canonical frame", subject.id, ex.canvas.selection_subject.id,
                     matches=ex.canvas.selection_subject == subject)
            with scene.accept_geometry_change():
                scene.press(80, 90)
                scene.move(112, 114, held=True)
                scene.release(112, 114)
            yield ex.settle()
            ex.check("Pane-local coordinates edit canonical geometry", "32,24 displacement", scene.bounds(subject),
                     matches=same_bounds(scene.bounds(subject), (72, 74, 152, 154)))
            scene.action("selectorUndoAction")
            yield ex.settle()
    finally:
        workspace.activate_pane(old_active)
        workspace.set_layout(old_layout, close_excess_panes=True)
        for pane in workspace.panes():
            pane.canvas_view.set_scale_factor(old_scales[pane.pane_id])
        workspace.restore_splitter_size_state(old_sizes)
        scene.view = old_view


def keyboard_focus(ex):
    scene = ex.scene
    subject = scene.add("ordinary", (40, 40, 180, 140))
    scene.click(100, 90)
    yield ex.settle()
    from screen_selector.selector.ui.info_panel.views.element_properties_widget import ElementPropertiesWidget
    properties = ex.selector.findChild(ElementPropertiesWidget)
    editor = properties.main_annotation_edit
    editor.setPlainText("")
    editor.setFocus()
    QTest.keyClicks(editor, "frame description")
    QTest.keyClick(editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(editor, Qt.Key.Key_Delete)
    yield ex.settle()
    ex.check("Delete in annotation edits text", "empty text and existing frame",
             {"text": editor.toPlainText(), "frame_exists": subject.id in ex.canvas.elements_map},
             matches=not editor.toPlainText() and subject.id in ex.canvas.elements_map)
    QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    yield ex.settle()
    ex.check("Undo in annotation restores text", "frame description", editor.toPlainText(),
             matches=editor.toPlainText() == "frame description")
    outside = QPlainTextEdit()
    outside.setObjectName("testLabOutsideSelector")
    ex.defer(outside.deleteLater)
    ex.defer(outside.close)
    outside.show()
    outside.activateWindow()
    outside.setFocus()
    yield ex.wait(lambda: outside.isActiveWindow() and outside.hasFocus(), "Focus moved outside Selector")
    scope = ex.canvas.object_display_mode
    QTest.keyClick(outside, Qt.Key.Key_F6)
    yield ex.settle()
    ex.check("F6 outside Selector leaves its scope unchanged", str(scope), str(ex.canvas.object_display_mode),
             matches=ex.canvas.object_display_mode == scope)
    outside.close()
    ex.selector.activateWindow()
    scene.view.setFocus()
    yield ex.wait(lambda: ex.selector.isActiveWindow(), "Focus returned to Selector")
    scene.key(Qt.Key.Key_F6)
    yield ex.settle()
    ex.check("F6 inside Selector changes scope", "changed", str(ex.canvas.object_display_mode),
             matches=ex.canvas.object_display_mode != scope)
    scene.press(100, 90)
    scene.move(110, 95, held=True)
    scene.key(Qt.Key.Key_Escape)
    scene.release(110, 95)
    yield ex.settle()
    ex.check("Escape releases the unfinished drag", "original bounds", list(scene.bounds(subject)),
             matches=same_bounds(scene.bounds(subject), (40, 40, 180, 140)))
    scene.press(100, 90)
    scene.move(130, 110, held=True)
    editor.setFocus()
    yield ex.settle()
    scene.release(130, 110)
    ex.check("Focus loss rolls back an unfinished drag", "original bounds", list(scene.bounds(subject)),
             matches=same_bounds(scene.bounds(subject), (40, 40, 180, 140)))


def command_sequence(ex):
    scene = ex.scene
    seed = ex.parameters["seed"]
    rng = random.Random(seed)
    frames = [scene.add(kind, (30+index*190, 50, 130+index*190, 140))
              for index, kind in enumerate(("ordinary", "dataset", "feature"))]
    initial = {subject.id: scene.bounds(subject) for subject in frames}
    transitions = []
    for index in range(ex.parameters["operations"]):
        subject = frames[rng.randrange(len(frames))]
        x1, y1, x2, y2 = scene.bounds(subject)
        dx, dy = rng.choice((-24, 24)), rng.choice((-18, 18))
        slot = frames.index(subject)
        cell_left, cell_right = 10+190*slot, 180+190*slot
        resize = index % 4 == 1
        if (x1+dx < cell_left or (not resize and x2+dx > cell_right)
                or (resize and x2-x1-dx < 55)):
            dx = -dx
        if y1+dy < 10 or y2+dy > 310:
            dy = -dy
        x, y = (x1+x2)/2, (y1+y2)/2
        scene.tool("universal" if resize or index % 2 == 0 else "select")
        scene.click(x, y)
        ex.check("Random command targets the intended frame", subject.id, ex.canvas.selection_subject.id,
                 matches=ex.canvas.selection_subject == subject)
        if resize:
            x, dy = x1, 0
            scene.move(x, y)
        baseline = scene.history.stack.index()
        with scene.accept_geometry_change():
            scene.press(x, y)
            scene.move(x+dx, y+dy, held=True)
            scene.release(x+dx, y+dy)
            if resize:
                scene.click(630, 350)
        yield ex.settle(0.03)
        expected = (x1+dx, y1, x2, y2) if resize else (x1+dx, y1+dy, x2+dx, y2+dy)
        ex.check(f"Command {index+1} {'resizes' if resize else 'moves'} one frame", str(expected), list(scene.bounds(subject)),
                 matches=same_bounds(scene.bounds(subject), expected))
        ex.check("One commit adds one history entry", baseline+1, scene.history.stack.index(),
                 matches=scene.history.stack.index() == baseline+1)
        transitions.append({"action": "resize" if resize else "move", "subject_kind": subject.kind.value,
                            "slot": slot, "dx": dx, "dy": dy})
        if index % 3 == 0:
            scene.action("selectorUndoAction")
            yield ex.settle(0.03)
            ex.check("Intermediate Undo restores previous geometry", str((x1,y1,x2,y2)), list(scene.bounds(subject)),
                     matches=same_bounds(scene.bounds(subject), (x1,y1,x2,y2)))
            scene.action("selectorRedoAction")
            yield ex.settle(0.03)
    terminal = {subject.id: scene.bounds(subject) for subject in frames}
    for _ in transitions:
        scene.action("selectorUndoAction")
        yield ex.settle(0.02)
    actual = {subject.id: scene.bounds(subject) for subject in frames}
    ex.check("Full Undo restores the mixed scene", str(initial), actual, matches=actual == initial)
    for _ in transitions:
        scene.action("selectorRedoAction")
        yield ex.settle(0.02)
    actual = {subject.id: scene.bounds(subject) for subject in frames}
    ex.check("Full Redo restores the final scene", str(terminal), actual, matches=actual == terminal)
    scene.tool("universal")
    ex.canvas.set_relation_type("association")
    source, target = frames[0], frames[-1]
    a, b = scene.bounds(source), scene.bounds(target)
    sx, sy = (a[0]+a[2])/2, (a[1]+a[3])/2
    tx, ty = (b[0]+b[2])/2, (b[1]+b[3])/2
    edges = set(ex.canvas.edges_map)
    scene.click(sx, sy)
    yield ex.settle(0.1)
    handle = scene.view.findChild(QToolButton, "canvasRelationHandle")
    ex.check("Selected frame exposes the relation handle", True,
             handle is not None and handle.isVisible(),
             matches=handle is not None and handle.isVisible())
    QTest.mouseClick(handle, Qt.MouseButton.LeftButton)
    scene.move(tx, ty)
    scene.click(tx, ty)
    yield ex.settle()
    created = set(ex.canvas.edges_map)-edges
    ex.check("A relation joins element and feature after geometry edits", 1, len(created), matches=len(created) == 1)
    scene.click(sx, sy)
    with scene.confirm_delete(source):
        scene.key(Qt.Key.Key_Delete)
    yield ex.settle()
    ex.check("Delete removes the frame and its relation", "no frame or orphan edge", list(ex.canvas.edges_map),
             matches=source.id not in ex.canvas.elements_map and not created.intersection(ex.canvas.edges_map))
    scene.action("selectorUndoAction")
    yield ex.settle()
    ex.check("Undo restores geometry and relation together", "restored frame and edge", list(ex.canvas.edges_map),
             matches=source.id in ex.canvas.elements_map and created.issubset(ex.canvas.edges_map)
             and scene.bounds(source) == terminal[source.id])
    ex.final_evidence.update(seed=seed, commands=transitions)
