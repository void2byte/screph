"""Subject menu responsibility: policy."""

from __future__ import annotations
from ui_common import notifications

from PySide6.QtCore import QCoreApplication
from .component import MenuComponent
import logging

logger = logging.getLogger(__name__)


class PolicyMenuActions(MenuComponent):
    def __init__(self, context):
        super().__init__(context)

    def _locked_ids(self, kind: str, object_ids: list[str]) -> list[str]:
        canvas = self.context.canvas
        checker = getattr(canvas, "is_object_locked", None)
        if not callable(checker):
            logger.error(
                "ElementContextMenuController: object lock API missing for %s.", kind
            )
            return list(object_ids)
        return [object_id for object_id in object_ids if checker(kind, object_id)]

    def _ensure_unlocked(self, kind: str, object_ids: list[str]) -> bool:
        locked_ids = self._locked_ids(kind, object_ids)
        if not locked_ids:
            return True
        logger.warning(
            "ElementContextMenuController: operation blocked for locked %s objects: %s",
            kind,
            locked_ids,
        )
        notifications.warning(
            self.context.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Объект заблокирован"
            ),
            QCoreApplication.translate(
                "ElementContextMenuController",
                "Операция отменена: заблокированы объекты ({count}).",
            ).format(count=len(locked_ids)),
        )
        return False

    def _ensure_elements_deletable(self, element_ids: list[str]) -> bool:
        canvas = self.context.canvas
        guard = getattr(canvas, "require_element_delete_unlocked", None)
        if not callable(guard):
            logger.error(
                "ElementContextMenuController: element deletion guard is missing."
            )
            return False
        blocked = [element_id for element_id in element_ids if not guard(element_id)]
        if not blocked:
            return True
        logger.warning(
            "ElementContextMenuController: deletion blocked for elements: %s", blocked
        )
        notifications.warning(
            self.context.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Объект заблокирован"
            ),
            QCoreApplication.translate(
                "ElementContextMenuController",
                "Операция отменена: элемент или связанный объект заблокирован.",
            ),
        )
        return False
