"""Selection and context-menu journeys across all shared frame types."""

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def frame_selection(scene, kinds):
    scene.tool("select")
    yield "Select tool activated through its button"
    for column, kind in enumerate(kinds):
        x = 20 + column * 200
        inner = scene.add(kind, (x+30, 60, x+100, 130), name=f"{kind} inner")
        outer = scene.add(kind, (x, 30, x+160, 190), name=f"{kind} outer")
        scene.move(x+60, 95)
        yield f"{kind}: hover nested frames (outer added last)"
        hovered = scene.canvas.hover_feature_id if kind == "feature" else scene.canvas.hover_element_id
        require(hovered == inner.id, f"{kind}: hover chose a different frame")
        scene.click(x+60, 95)
        yield f"{kind}: click nested frames"
        require(scene.canvas.selection_subject == inner, f"{kind}: click and hover disagree")
        scene.click(x+162, 95)
        yield f"{kind}: click just outside the outer frame"
        require(scene.canvas.selection_subject not in (inner, outer), f"{kind}: outside click selected a nearby frame")
        scene.hide(inner)
        scene.move(x+60, 95)
        yield f"{kind}: hover with inner frame hidden"
        hovered = scene.canvas.hover_feature_id if kind == "feature" else scene.canvas.hover_element_id
        require(hovered == outer.id, f"{kind}: hidden frame captured hover")
        scene.click(x+60, 95)
        yield f"{kind}: click selects visible outer frame"
        require(scene.canvas.selection_subject == outer, f"{kind}: hidden frame captured selection")


def menu_actions(menu):
    for action in menu.actions():
        yield action
        if action.menu() is not None:
            yield from menu_actions(action.menu())


def active_menu(scene):
    menus = tuple(getattr(scene.view, "_active_context_menus", ()))
    require(len(menus) == 1 and menus[0].isVisible(), "Right click did not open exactly one context menu")
    return menus[0]


def context_menu(scene, kinds):
    scene.tool("select")
    for column, kind in enumerate(kinds):
        x = 20 + column * 200
        anchor = scene.add(kind, (x, 40, x+70, 120), name=f"{kind} menu")
        target = scene.add("ordinary", (x+100, 210, x+160, 270))
        other = scene.add("ordinary", (x+100, 10, x+160, 35))
        edges = []
        for count in (0, 1, 2):
            if count:
                edges.append(scene.link(anchor if count == 1 else other, target if count == 1 else anchor))
            # Near bottom-left avoids the relation line crossing the centre.
            scene.click(x+8, 110, button=Qt.MouseButton.RightButton)
            yield f"{kind}: open context menu with {count} relations"
            require(scene.canvas.selection_subject == anchor, f"{kind}: context menu selected wrong frame")
            menu = active_menu(scene)
            actions = list(menu_actions(menu))
            for name in ("subjectMenuSelect", "subjectMenuCreateRelation"):
                require(any(a.objectName() == name and a.isEnabled() for a in actions), f"Missing menu action: {name}")
            removals = [a for a in actions if a.objectName() == "subjectMenuDeleteRelation"]
            require({a.data() for a in removals} == {e.id for e in edges}, "Menu relation list disagrees with project")
            if count == 1 and kind != "feature":
                QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(removals[0]).center())
                yield f"{kind}: delete relation through menu"
                require(edges[0].id not in scene.canvas.edges_map, "Menu did not delete relation")
                scene.action("selectorUndoAction")
                yield f"{kind}: Undo restores deleted relation"
                require(edges[0].id in scene.canvas.edges_map, "Undo did not restore relation")
            else:
                menu.close()
            yield f"{kind}: menu closed without blocking Selector"
