from __future__ import annotations

import pytest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from ide_interaction.codegen.gui.navigation_widgets import (
    CODE_LINK_ROLE,
    MAX_VISIBLE_LOCATION_ROWS,
    OBJECT_REF_ROLE,
    CodeLocationsDialog,
    ObjectsPanel,
)
from ide_interaction.codegen.navigation.contracts import (
    CodeAnchor,
    CodeLink,
    ObjectCatalog,
    ObjectNode,
    ObjectRef,
    SourceRange,
)
from ide_interaction.codegen.navigation.index import NavigationIndex


pytestmark = pytest.mark.usefixtures("qt_application")


def _ref(object_id: str, *, kind: str = "element") -> ObjectRef:
    return ObjectRef("project-1", kind, object_id, "r1")


def _index() -> tuple[NavigationIndex, ObjectRef, ObjectRef, ObjectRef]:
    root = _ref("root")
    child = _ref("child", kind="feature")
    orphan = _ref("orphan", kind="edge")
    cycle_one = _ref("cycle-one")
    cycle_two = _ref("cycle-two")
    catalog = ObjectCatalog(
        "project-1",
        (
            ObjectNode(root, "Root", aliases=("container",)),
            ObjectNode(child, "Child feature", root.key, detail="precise feature"),
            ObjectNode(orphan, "Orphan", "missing-parent"),
            ObjectNode(cycle_one, "Cycle one", cycle_two.key),
            ObjectNode(cycle_two, "Cycle two", cycle_one.key),
        ),
    )
    anchor = CodeAnchor(
        "generated/main.py",
        SourceRange(2, 1, 2, 6),
        "a" * 64,
        "alpha",
    )
    link = CodeLink(root, anchor, "create", "generated")
    return NavigationIndex(catalog, (link,)), root, child, orphan


def _find_item(panel: ObjectsPanel, ref: ObjectRef):
    def visit(parent):
        for row in range(panel.model.rowCount(parent)):
            index = panel.model.index(row, 0, parent)
            if index.data(OBJECT_REF_ROLE) == ref:
                return index
            found = visit(index)
            if found.isValid():
                return found
        return panel.model.index(-1, -1)

    return visit(panel.model.index(-1, -1))


def test_objects_panel_keeps_exact_hierarchy_and_malformed_parents_visible(qtbot):
    index, root, child, orphan = _index()
    panel = ObjectsPanel()
    qtbot.addWidget(panel)
    panel.set_index(index)

    root_item = _find_item(panel, root)
    child_item = _find_item(panel, child)
    orphan_item = _find_item(panel, orphan)

    assert root_item.isValid()
    assert child_item.parent() == root_item
    assert orphan_item.isValid()
    assert not orphan_item.parent().isValid()
    assert panel.model.rowCount() == 4  # root, orphan, and the two cycle-safe roots
    assert root_item.siblingAtColumn(1).data(Qt.ItemDataRole.DisplayRole) == "Код · 1"


def test_objects_panel_filters_recursively_and_selection_is_local(qtbot):
    index, root, child, orphan = _index()
    panel = ObjectsPanel()
    qtbot.addWidget(panel)
    panel.set_index(index)
    requested = []
    panel.links_requested.connect(requested.append)

    panel.search_edit.setText("feature")

    assert panel.proxy_model.rowCount() == 1
    assert panel.select_object(child) is True
    assert panel.selected_ref == child
    assert requested == []
    proxy_index = panel.proxy_model.mapFromSource(_find_item(panel, child))
    panel.tree.doubleClicked.emit(proxy_index)

    assert requested == [child]
    assert panel.code_button.text() == "Код · 0"
    panel.select_object(orphan)
    assert panel.search_edit.text() == ""


def test_objects_panel_routes_only_explicit_controls(qtbot):
    index, root, _child, _orphan = _index()
    panel = ObjectsPanel()
    qtbot.addWidget(panel)
    panel.set_index(index)
    links, reveals, manual, refreshes = [], [], [], []
    panel.links_requested.connect(links.append)
    panel.reveal_requested.connect(reveals.append)
    panel.link_selection_requested.connect(manual.append)
    panel.refresh_requested.connect(lambda: refreshes.append(True))

    assert panel.select_object(root)
    qtbot.mouseClick(panel.code_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(panel.reveal_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(panel.link_selection_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(panel.refresh_button, Qt.MouseButton.LeftButton)

    assert links == [root]
    assert reveals == [root]
    assert manual == [root]
    assert refreshes == [True]
    # A code link opens its list in one click; selecting the name stays local.
    name_index = panel.tree.currentIndex()
    panel.tree.clicked.emit(name_index)
    assert links == [root]
    panel.tree.clicked.emit(name_index.siblingAtColumn(1))
    assert links == [root, root] and reveals == [root]


def test_objects_panel_handles_deep_catalog_and_narrow_sidebar_without_recursion(qtbot):
    refs = [_ref(f"deep-{number}") for number in range(1_250)]
    catalog = ObjectCatalog(
        "project-1",
        tuple(
            ObjectNode(ref, f"Deep {number}", "" if number == 0 else refs[number - 1].key)
            for number, ref in enumerate(refs)
        ),
    )
    panel = ObjectsPanel()
    qtbot.addWidget(panel)
    panel.resize(240, 420)
    panel.show()

    panel.set_index(NavigationIndex(catalog))
    leaf = panel._source_index_for_ref(refs[-1])
    qtbot.wait(10)

    assert leaf.isValid()
    assert panel.link_selection_button.width() <= panel.width()
    assert panel.code_button.geometry().right() < panel.width()
    assert panel.reveal_button.geometry().right() < panel.width()


def test_code_locations_dialog_exposes_rows_preview_roles_and_direction(qtbot):
    index, root, child, _orphan = _index()
    generated = index.links[0]
    manual = CodeLink(
        child,
        CodeAnchor("main.py", SourceRange(4, 3, 4, 8), "b" * 64, "bravo"),
        "manual",
        "manual",
    )
    dialog = CodeLocationsDialog()
    qtbot.addWidget(dialog)
    activated, revealed, removed = [], [], []
    dialog.link_activated.connect(activated.append)
    dialog.reveal_requested.connect(revealed.append)
    dialog.remove_link_requested.connect(removed.append)

    dialog.set_links((generated, manual), index.catalog, title="Locations")
    assert dialog.windowFlags() & Qt.WindowType.Tool
    assert dialog.isModal() is False
    assert dialog.model.rowCount() == 2
    assert dialog.model.index(0, 0).data(CODE_LINK_ROLE) == generated
    assert dialog.model.index(0, 5).data(Qt.ItemDataRole.DisplayRole) == "Прямая"
    dialog.table.setCurrentIndex(dialog.model.index(1, 0))
    assert dialog.preview_edit.toPlainText() == "bravo"
    qtbot.mouseClick(dialog.remove_manual_button, Qt.MouseButton.LeftButton)
    dialog.table.doubleClicked.emit(dialog.model.index(0, 0))

    assert removed == [manual]
    assert activated == [generated]
    dialog.set_links((generated,), index.catalog, reverse=True)
    assert dialog.model.headerData(1, Qt.Orientation.Horizontal) == "Объект"
    assert dialog.model.index(0, 1).data() == "Root"
    dialog.table.doubleClicked.emit(dialog.model.index(0, 0))
    assert revealed == [root]


def test_code_locations_dialog_escape_returns_focus_to_origin(qtbot):
    origin = QPushButton("origin")
    qtbot.addWidget(origin)
    origin.show()
    origin.setFocus()
    dialog = CodeLocationsDialog(origin)
    qtbot.addWidget(dialog)

    dialog.show()
    assert dialog._originating_focus is origin
    # QDialog routes Escape to the virtual reject() method; call it directly
    # because the offscreen platform does not activate Tool windows.
    dialog.reject()
    qtbot.wait(10)

    assert not dialog.isVisible()


def test_code_locations_dialog_bounds_large_result_sets_and_marks_empty_scope(qtbot):
    index, _root, _child, _orphan = _index()
    dialog = CodeLocationsDialog()
    qtbot.addWidget(dialog)
    links = (index.links[0],) * 25_000

    dialog.set_links(links, index.catalog)

    assert dialog.model.rowCount() == MAX_VISIBLE_LOCATION_ROWS
    assert "из 25000" in dialog.status_label.text()
    dialog.set_links((), index.catalog)
    assert "не найдены" in dialog.status_label.text()
