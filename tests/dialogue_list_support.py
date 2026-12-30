"""The list of dialogues in the left column of an agent window, as a person reads and clicks it."""
from PySide6.QtCore import Qt


def shown_rows(panel):
    """The rows on the screen, by the key of their dialogue."""
    return {key: item.text(0) for key, item in panel.list._items.items()}


def selected(panel):
    item = panel.list.tree.currentItem()
    return item.data(0, Qt.ItemDataRole.UserRole) if item is not None else ""


def click_dialogue(panel, key, qtbot):
    tree, item = panel.list.tree, panel.list._items[key]
    tree.scrollToItem(item)
    with qtbot.waitSignal(panel.list.dialogue_opened):  # the click ends before the dialogue opens
        qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(item).center())


def unfold(panel, name, qtbot):
    """Open or close the group with this beginning of its heading."""
    tree = panel.list.tree
    heading = next(tree.topLevelItem(index) for index in range(tree.topLevelItemCount())
                   if tree.topLevelItem(index).text(0)[2:].startswith(name))
    before = heading.text(0)[0]
    tree.scrollToItem(heading)
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(heading).center())
    qtbot.waitUntil(lambda: not any(tree.topLevelItem(index).text(0).startswith(f"{before} {name}")
                                    for index in range(tree.topLevelItemCount())))
