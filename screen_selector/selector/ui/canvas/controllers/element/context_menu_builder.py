from typing import Callable
from PySide6.QtCore import QPointF
from PySide6.QtGui import QCursor, QAction
from PySide6.QtWidgets import QMenu

from .settings_adapter import GeometrySettingsAccessor
from .hit_test_service import vertex_index_at_point


def build_vertex_context_menu(
    view,
    element,
    pos: QPointF,
    settings: GeometrySettingsAccessor,
    on_delete_vertex: Callable[[int], None],
    on_insert_vertex: Callable[[QPointF], None],
) -> QMenu:
    """Build context menu for polygon/path vertex operations.
    - Shows 'Удалить вершину' if a vertex under cursor.
    - Always shows 'Добавить вершину (в ближайший сегмент)'.
    Returns QMenu (caller is responsible for exec at global position).
    """
    menu = QMenu(view)
    vidx = vertex_index_at_point(element, pos, settings.get_handle_size())
    if vidx is not None:
        del_act = QAction(view.tr("Удалить вершину"), menu)
        del_act.triggered.connect(lambda: on_delete_vertex(vidx))
        menu.addAction(del_act)
    add_act = QAction(view.tr("Добавить вершину (в ближайший сегмент)"), menu)
    add_act.triggered.connect(lambda: on_insert_vertex(pos))
    menu.addAction(add_act)
    return menu
