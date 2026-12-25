from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QMenu


logger = logging.getLogger(__name__)


def add_owned_submenu(menu: QMenu, title: str) -> QMenu:
    submenu = QMenu(str(title), menu)
    menu.addMenu(submenu)
    owned_submenus = getattr(menu, "_owned_submenus", None)
    if owned_submenus is None:
        owned_submenus = []
        menu._owned_submenus = owned_submenus
    owned_submenus.append(submenu)
    return submenu


def _keep_menu_alive_until_hidden(menu) -> None:
    parent_getter = getattr(menu, "parent", None)
    parent = parent_getter() if callable(parent_getter) else None
    if parent is None:
        return
    active_menus = getattr(parent, "_active_context_menus", None)
    if active_menus is None:
        active_menus = []
        parent._active_context_menus = active_menus
    active_menus.append(menu)

    def _release_menu_reference() -> None:
        try:
            active_menus.remove(menu)
        except ValueError:
            logger.error(
                "Context menu lifetime release requested for an unknown menu."
            )

    about_to_hide = getattr(menu, "aboutToHide", None)
    connector = getattr(about_to_hide, "connect", None)
    if callable(connector):
        connector(_release_menu_reference)
    else:
        logger.error("Context menu has no aboutToHide signal; lifetime may leak.")


def popup_context_menu(menu, global_pos: object | None) -> None:
    position = global_pos
    if position is None:
        position = QCursor.pos()
    elif hasattr(position, "toPoint"):
        position = position.toPoint()
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    _keep_menu_alive_until_hidden(menu)
    menu.popup(position)
