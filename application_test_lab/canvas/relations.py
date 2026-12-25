"""Universal linking, target hover, cancellation and the real dataset dialog."""

from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton

from .selection import require


def relations(scene, kinds):
    scene.tool("universal")
    scene.canvas.set_relation_type("association")
    yield "Universal tool activated for linking"

    def arm_relation(anchor, x, y):
        scene.click(x, y)
        require(scene.canvas.selection_subject == anchor, "Relation source was not selected")
        handle = scene.view.frame_relation_handle
        require(handle.isVisible() and handle.isEnabled(), "Selected frame relation handle is unavailable")
        QTest.mouseClick(handle, Qt.MouseButton.LeftButton)

    for column, kind in enumerate(kinds):
        x = 20 + column * 200
        anchor = scene.add("ordinary", (x, 40, x+75, 120))
        target = scene.add(kind, (x+95, 170, x+175, 250))
        before = set(scene.canvas.edges_map)
        arm_relation(anchor, x+35, 80)
        yield f"{kind}: relation handle arms a relation"
        require(scene.canvas.edge_controller.relation_pending, "Relation handle did not arm a relation")
        scene.move(x+130, 210)
        yield f"{kind}: hover relation target"
        hovered = scene.canvas.hover_feature_id if kind == "feature" else scene.canvas.hover_element_id
        require(hovered == target.id, "Relation hover differs from frame selection")
        scene.key(Qt.Key.Key_Escape)
        yield f"{kind}: Escape cancels pending relation"
        require(not scene.canvas.edge_controller.relation_pending, "Escape did not cancel pending relation")
        require(set(scene.canvas.edges_map) == before, "Cancelling relation mutated the graph")
        arm_relation(anchor, x+35, 80)
        yield f"{kind}: restart relation"
        chooser = QTimer(scene.selector)
        chooser.setInterval(20)
        chosen = []
        deadline = monotonic() + 5

        def choose_dataset():
            for widget in QApplication.topLevelWidgets():
                if widget.objectName() == "dataset_area_relation_warning" and widget.isVisible():
                    button = widget.findChild(QAbstractButton, "dataset_area_relation_dataset")
                    if button is not None and button.isEnabled():
                        chosen.append(button.objectName())
                        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                        chooser.stop()
                        return
                    widget.reject()
            if monotonic() > deadline:
                chooser.stop()

        if kind == "dataset":
            chooser.timeout.connect(choose_dataset)
            chooser.start()
        try:
            scene.click(x+130, 210)
            yield f"{kind}: click commits relation"
            added = set(scene.canvas.edges_map).difference(before)
            require(len(added) == 1, "Target click did not create exactly one relation")
            edge = scene.canvas.edges_map[next(iter(added))]
            require(edge.source.id == anchor.id, "Relation source changed")
            if kind == "dataset":
                require(bool(chosen), "Dataset warning dialog was not exercised")
                require(edge.target.kind.value == "dataset_model", "Dataset choice linked a concrete image")
                require(edge.target.id == "dataset:live-canvas-check", "Dataset identity was lost")
            else:
                require(edge.target.id == target.id, "Relation target differs from hover")
            scene.action("selectorUndoAction")
            yield f"{kind}: Undo relation"
            require(set(scene.canvas.edges_map) == before, "Undo did not remove new relation")
        finally:
            chooser.stop()
            chooser.deleteLater()
