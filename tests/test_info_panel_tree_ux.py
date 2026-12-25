from __future__ import annotations

from PySide6.QtCore import Qt

from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.ui.info_panel.views.element_tree_widget import ElementTreeWidget


def _tree(qtbot):
    tree = ElementTreeWidget()
    qtbot.addWidget(tree)
    tree.resize(330, 220)
    tree.show()
    return tree


def _elements(count=3):
    return {
        str(index): {"id": str(index), "name": f"Item {index:03}", "parent_id": "root"}
        for index in range(count)
    } | {"root": {"id": "root", "name": "Container"}}


def test_search_reveals_ancestors_and_preserves_projected_selection(qtbot):
    tree = _tree(qtbot)
    elements = _elements()
    elements["1"]["description_human"] = "Launch the control panel"
    tree.update_tree(elements, "2")
    tree.set_expanded_element_ids(())
    tree.set_selection_set_display(element_ids=("0", "2"))
    requests = []
    counts = []
    tree.selection_set_requested.connect(requests.append)
    tree.filter_counts_changed.connect(lambda matched, total: counts.append((matched, total)))

    tree.set_filter_text("control launch")

    assert tree.element_item_map["root"].isExpanded()
    assert not tree.element_item_map["1"].isHidden()
    assert tree.element_item_map["0"].isHidden()
    assert set(tree.selected_subject_ids("element")) == {"0", "2"}
    assert tree.expanded_element_ids() == ()
    assert tree.filter_counts() == (1, 4)
    tree.set_expanded_element_ids(())
    assert tree.element_item_map["root"].isExpanded()

    tree.update_tree(elements, "2")
    assert not tree.element_item_map["1"].isHidden()
    assert set(tree.selected_subject_ids("element")) == {"0", "2"}
    tree.set_filter_text("")
    assert not tree.element_item_map["root"].isExpanded()
    assert all(not item.isHidden() for item in tree.element_item_map.values())
    assert counts[-1] == (4, 4)
    assert requests == []


def test_refresh_preserves_user_columns_expansion_group_and_scroll(qtbot):
    tree = _tree(qtbot)
    elements = _elements(120)
    tree.update_tree(elements, "root")
    tree.set_expanded_element_ids(("root",))
    tree.element_item_map["root"].setExpanded(False)
    tree.update_tree(elements, "root")
    assert not tree.element_item_map["root"].isExpanded()
    tree.element_item_map["root"].setExpanded(True)
    tree.set_column_widths((210, 90))
    tree.set_selection_set_display(element_ids=("1", "90"))
    tree.doItemsLayout()
    tree.verticalScrollBar().setValue(600)
    scroll = tree.verticalScrollBar().value()
    assert scroll > 0
    requests = []
    tree.selection_set_requested.connect(requests.append)

    tree.update_tree(elements, "root")

    assert tree.column_widths() == (210, 90)
    assert tree.element_item_map["root"].isExpanded()
    assert set(tree.selected_subject_ids("element")) == {"1", "90"}
    assert tree.verticalScrollBar().value() == scroll
    assert requests == []


def test_default_name_column_fills_viewport_without_saving_auto_widths(qtbot):
    tree = _tree(qtbot)
    resize_notifications = []
    tree.header().sectionResized.connect(lambda *args: resize_notifications.append(args))
    tree.update_tree({"root": {"id": "root", "name": "Root"}}, None)

    assert tree.columnWidth(tree.COL_NAME) + tree.columnWidth(tree.COL_ID) == tree.viewport().width()
    assert tree.column_widths() == ()
    assert resize_notifications == []
    tree.resize(620, 220)
    qtbot.waitUntil(lambda: tree.columnWidth(tree.COL_NAME) + tree.columnWidth(tree.COL_ID) == tree.viewport().width())
    assert tree.column_widths() == ()
    assert resize_notifications == []

    tree.set_column_widths((220, 70))
    tree.resize(700, 220)
    assert tree.columnWidth(tree.COL_NAME) == 220
    assert tree.column_widths() == (220, 70)
    tree.setColumnWidth(tree.COL_NAME, 260)
    tree.resize(740, 220)
    assert tree.column_widths() == (260, 70)


def test_keyboard_navigation_and_visibility_use_the_existing_owner_signals(qtbot):
    tree = _tree(qtbot)
    tree.update_tree(_elements(), "root")
    tree.set_expanded_element_ids(("root",))
    tree.setFocus()
    selection_requests, activations, visibility = [], [], []
    tree.selection_set_requested.connect(selection_requests.append)
    tree.item_selected.connect(activations.append)
    tree.element_visibility_toggled.connect(lambda item_id, visible: visibility.append((item_id, visible)))

    qtbot.keyClick(tree, Qt.Key.Key_Down)
    assert activations[-1] == "0"
    assert selection_requests[-1]["anchor_id"] == "0"
    assert selection_requests[-1]["element_ids"] == []
    qtbot.keyClick(tree, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert selection_requests[-1]["anchor_id"] == "1"
    assert set(selection_requests[-1]["element_ids"]) == {"0", "1"}
    assert activations[-1] == "0"   # a set opens no frame
    before = len(selection_requests)
    qtbot.keyClick(tree, Qt.Key.Key_V, Qt.KeyboardModifier.AltModifier)
    assert visibility == [("1", False)]
    assert len(selection_requests) == before


def test_feature_search_uses_display_and_stable_ids_and_keeps_visibility_path(qtbot):
    tree = _tree(qtbot)
    feature = ImagePrimitiveFeature(kind=FeatureKind.PIXEL, id="feat-stable", display_id="7", name="Pixel marker", owner_element_id="root")
    tree.update_tree(_elements(), "root", features_data={feature.id: feature})
    tree.set_filter_text("feat-stable")
    assert not tree.element_item_map[feature.id].isHidden()
    assert tree.filter_counts() == (1, 5)
    tree.setCurrentItem(tree.element_item_map[feature.id])
    emitted = []
    tree.feature_visibility_toggled.connect(lambda subject_id, visible: emitted.append((subject_id, visible)))
    qtbot.keyClick(tree, Qt.Key.Key_V, Qt.KeyboardModifier.AltModifier)
    assert emitted == [(feature.id, False)]
    assert tree.element_item_map[feature.id].data(tree.COL_NAME, Qt.ItemDataRole.AccessibleTextRole)
