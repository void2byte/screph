"""Qt translation/lifetime context shared by the subject menu components."""

from PySide6.QtCore import QCoreApplication
from ..menu_context import AuthoringMenuContext


class MenuComponent:
    def __init__(self, context: AuthoringMenuContext):
        self.context = context

    def tr(self, source: str) -> str:
        return QCoreApplication.translate("ElementContextMenuController", source)
