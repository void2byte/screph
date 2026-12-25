"""One quiet line in the agent window: old dialogues can be cleaned up. No popup, no focus."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QLocale, QSize, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget

from ai_agent.chat.session_storage import owning_dialogue
from ai_agent.conversations.cleanup_offer import (GIB, claim_offer, dialogue_bytes, disk_is_short,
                                                  trash_is_the_reason)
from runtime.qt_jobs import QtJobController
from ui_common.agent_chat.controls import ChatIconButton

FIRST_CHECK_MS = 10_000  # the window opens first


class CleanupLine(QWidget):
    """``check`` is called by the window after it opened and once an hour."""

    def __init__(self, workspace) -> None:
        super().__init__(workspace)
        self.setObjectName("agentWorkspaceCleanupLine")
        self._workspace = workspace
        self._estimate = None
        self._job = QtJobController(self)
        self._job.finished.connect(self._checked)
        self._first = QTimer(self)
        self._first.setSingleShot(True)
        self._first.setInterval(FIRST_CHECK_MS)
        self._first.timeout.connect(self.check)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 0, 0)
        layout.setSpacing(4)
        self.link = _ElidedLink(self)
        self.link.setObjectName("agentWorkspaceCleanupLink")
        self.link.clicked.connect(self._open_cleanup)
        layout.addWidget(self.link, 1)
        self.close_button = ChatIconButton("close", self)
        self.close_button.setObjectName("agentWorkspaceCleanupClose")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.close_button.clicked.connect(self.hide)
        layout.addWidget(self.close_button)
        self.hide()
        self.retranslate_ui()

    def check_soon(self) -> None:
        self._first.start()

    def check(self) -> None:
        # The week of silence starts with the line, so only a window the person sees may ask for it.
        workspace = self._workspace
        if not self.isHidden() or not workspace.on_screen() or self._job.is_running:
            return
        root, _ = owning_dialogue(workspace.store.sessions_root, workspace.store.session_id)
        self._job.start("agent.dialogues.cleanup_offer", lambda _request, _token: claim_offer(root))

    def _checked(self, result) -> None:
        if result.ok and result.value is not None:
            self._estimate = result.value
            self.retranslate_ui()
            self.show()

    def _open_cleanup(self) -> None:
        from data_privacy_center.launcher import open_data_privacy_center
        from data_privacy_center.providers.agent import AgentDataProvider
        from data_privacy_center.providers.project_storage import TRASH_AREA_ID

        self.hide()
        open_data_privacy_center(self._workspace, area_id=(
            TRASH_AREA_ID if trash_is_the_reason(self._estimate) else AgentDataProvider.sessions_area_id))

    def retranslate_ui(self) -> None:
        self.close_button.set_label(self.tr("Скрыть предложение"))
        estimate = self._estimate
        if estimate is None:
            return
        dialogues = dialogue_bytes(estimate)
        if disk_is_short(estimate):
            text = self.tr("На диске свободно {free} ГБ, диалоги агента занимают {size} ГБ.").format(
                free=_gigabytes(estimate.free_bytes), size=_gigabytes(dialogues))
        else:
            text = self.tr("Диалоги агента занимают {size} ГБ, корзина хранилища {trash} ГБ.").format(
                size=_gigabytes(dialogues), trash=_gigabytes(estimate.trash_bytes))
        self.link.set_line(text, self.tr("Открыть очистку"))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


class _ElidedLink(QPushButton):
    """A text button that looks like a link. In a narrow window the description gives way, the action stays."""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self._description = self._action = ""
        self.setFlat(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QPushButton { border: none; padding: 2px 0; text-align: left; color: palette(link); }"
                           "QPushButton:hover, QPushButton:focus { text-decoration: underline; }")

    def set_line(self, description: str, action: str) -> None:
        self._description, self._action = description + " ", action
        self.setAccessibleName(self._description + action)
        self.setToolTip(self._description + action)
        self.updateGeometry()
        self._elide()

    def _elide(self) -> None:
        room = self.width() - self._width(self._action)
        self.setText(self.fontMetrics().elidedText(
            self._description, Qt.TextElideMode.ElideRight, max(0, room)) + self._action)

    def _width(self, text: str) -> int:
        return self.fontMetrics().horizontalAdvance(text)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def sizeHint(self) -> QSize:
        return QSize(self._width(self._description + self._action), super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(self._width(self._action), super().minimumSizeHint().height())


def _gigabytes(value: int) -> str:
    return QLocale().toString(value / GIB, "f", 1)
