"""Window-scoped shortcuts and the dataset inspector's real item delegate."""

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QStyle, QStyleOptionViewItem

from screen_selector.selector.domain.canvas_object_display import CanvasObjectDisplayMode

from .selection import require


def visibility(scene, _kinds):
    current = scene.add("dataset", (20, 50, 90, 130))
    linked = scene.add("dataset", (120, 50, 190, 130), foreign=True)
    foreign = scene.add("dataset", (220, 50, 290, 130), foreign=True)
    hidden = scene.add("dataset", (320, 50, 390, 130), foreign=True)
    ordinary = scene.add("ordinary", (420, 50, 490, 130), foreign=True)
    scene.link(ordinary, linked)
    scene.hide(hidden)
    scene.canvas.set_object_display_mode("current_image")
    scene.canvas.set_dataset_object_display_mode("current_image")

    def visible(subject):
        return scene.canvas.is_element_visible(subject.id) and subject.id in scene.canvas.visible_elements_map()

    yield "Current-image scope established for both frame categories"
    require(visible(current), "Current dataset frame is absent")
    require(not any(visible(s) for s in (linked, foreign, hidden, ordinary)), "Foreign frames leaked into current-image mode")
    # F6 walks the three ordinary scopes: current image -> images selected on
    # the timeline -> all images. Dataset frames keep their own scope.
    scene.key(Qt.Key.Key_F6)
    yield "F6 limits ordinary frames to the images selected on the timeline"
    require(scene.canvas.object_display_mode == CanvasObjectDisplayMode.SELECTED_IMAGES,
            "F6 did not switch to the frames of selected images")
    require(visible(current), "The ordinary scope changed the dataset frame of the current image")
    require(not any(visible(s) for s in (linked, foreign, hidden, ordinary)),
            "An empty timeline selection showed frames of other images")
    scene.key(Qt.Key.Key_F6)
    yield "Second F6 shows ordinary project frames and linked dataset frames"
    require(scene.canvas.object_display_mode == CanvasObjectDisplayMode.ALL, "Second F6 did not show all images")
    require(all(visible(s) for s in (current, linked, ordinary)), "F6 omitted current or linked dataset frames")
    require(not visible(foreign) and not visible(hidden), "F6 exposed unrelated or individually hidden dataset frames")
    button = scene.selector.findChild(QAbstractButton, "canvasWorkspaceObjectDisplayToggle")
    require(button is not None and button.isVisible(), "Frame display button is absent")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
    yield "Toolbar button performs the same step as F6"
    require(scene.canvas.object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE,
            "Toolbar step differs from F6")
    require(visible(current) and not visible(linked) and not visible(ordinary), "Toolbar step differs from F6")
    scene.key(Qt.Key.Key_F6, Qt.KeyboardModifier.ShiftModifier)
    yield "Shift+F6 shows other dataset images"
    require(all(visible(s) for s in (current, linked, foreign)), "Dataset shortcut omitted frames")
    require(not visible(hidden) and not visible(ordinary), "Dataset shortcut changed individual hiding or ordinary scope")
    scene.key(Qt.Key.Key_F6, Qt.KeyboardModifier.ShiftModifier)
    yield "Shift+F6 restores current-image dataset scope"
    require(visible(current) and not visible(foreign), "Dataset shortcut did not restore scope")


def dataset_panel(scene, _kinds):
    subject = scene.add("dataset", (50, 60, 160, 150))
    panel = scene.selector.info_panel_controller.view
    widget = panel.dataset_areas
    tabs = panel.element_tree_tabs
    scene.tool("select")
    scene.click(100, 100)
    yield "Canvas dataset frame selected"
    require(tabs.currentWidget() is widget, "Dataset selection opened the ordinary hierarchy")
    index = widget.model.subject_index("element", subject.id)
    require(index.isValid(), "Dataset frame is absent from dataset inspector")
    tree = widget.tree
    tree.expandAll()
    tree.scrollTo(index)
    yield "Dataset row scrolled into view"
    for expected in (False, True):
        index = widget.model.subject_index("element", subject.id)
        option = QStyleOptionViewItem()
        option.initFrom(tree)
        tree.itemDelegate(index).initStyleOption(option, index)
        option.rect = tree.visualRect(index)
        rect = tree.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, tree)
        require(not rect.isEmpty() and tree.viewport().rect().contains(rect.center()), "Dataset checkbox is not reachable")
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        yield f"Dataset checkbox sets visible={expected}"
        # The Canvas applies the flag after the click unwinds, and the inspector
        # projects Canvas object state on a later Qt turn. Both are bounded
        # here; a projection of the previous step may still arrive in between.
        for _turn in range(25):
            index = widget.model.subject_index("element", subject.id)
            checked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
            applied = (subject.id not in scene.canvas.hidden_element_ids) == expected
            if checked == expected and applied:
                break
            yield f"Inspector projects visible={expected}"
        require(checked == expected, "Dataset checkbox did not change state")
        require(applied, "Inspector checkbox and Canvas disagree")
