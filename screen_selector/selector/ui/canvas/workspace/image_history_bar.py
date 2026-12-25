"""Arrows and a list for the images one Canvas pane has shown.

Laid out like the controls of a media player: the inner thin arrows step to
the neighbouring image, the outer bold arrows skip to the nearest image on
which something was done, and the list in the middle shows the whole history
with the current position. The widget only presents; the history and the
navigation belong to its owner (``ui/shell/canvas_image_history.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QSizePolicy,
    QToolButton,
    QWidget,
    QWidgetAction,
)

from ui_common.compact_icons import set_compact_icon

THUMBNAIL_SIZE = (48, 30)
LIST_VISIBLE_ROWS = 12
LIST_MIN_WIDTH = 240
ENTRY_ID_ROLE = Qt.ItemDataRole.UserRole


@dataclass(frozen=True)
class ImageHistoryMenuRow:
    """One line of the history list, newest first."""

    entry_id: int
    text: str
    tooltip: str = ""
    icon: QIcon | None = None
    current: bool = False
    acted: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class ImageHistoryBarState:
    can_step_back: bool = False
    can_step_forward: bool = False
    can_jump_back: bool = False
    can_jump_forward: bool = False
    position: int = 0  # 1-based, 0 = nothing shown yet
    count: int = 0


class CanvasImageHistoryBar(QWidget):
    """Five controls: « ‹ [history ▾] › »."""

    step_requested = Signal(int)
    jump_requested = Signal(int)
    entry_requested = Signal(int)

    def __init__(
        self,
        pane_id: str,
        rows: Callable[[], Sequence[ImageHistoryMenuRow]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pane_id = str(pane_id)
        self._rows = rows
        self._state = ImageHistoryBarState()
        self._chosen = False
        self.setObjectName(f"canvasImageHistory_{self._pane_id}")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 4, 0)
        layout.setSpacing(0)

        def button(name: str) -> QToolButton:
            control = QToolButton(self)
            control.setObjectName(f"canvasImageHistory{name}_{self._pane_id}")
            control.setAutoRaise(True)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setFixedHeight(22)
            layout.addWidget(control)
            return control

        self.jump_back_button = button("JumpBack")
        self.step_back_button = button("StepBack")
        self.history_button = button("List")
        self.step_forward_button = button("StepForward")
        self.jump_forward_button = button("JumpForward")
        for control in (
            self.jump_back_button,
            self.step_back_button,
            self.step_forward_button,
            self.jump_forward_button,
        ):
            control.setFixedWidth(22)
        self.jump_back_button.clicked.connect(lambda: self.jump_requested.emit(-1))
        self.step_back_button.clicked.connect(lambda: self.step_requested.emit(-1))
        self.step_forward_button.clicked.connect(lambda: self.step_requested.emit(1))
        self.jump_forward_button.clicked.connect(lambda: self.jump_requested.emit(1))

        # A list inside the drop-down: thumbnails large enough to tell frames
        # apart (menu icons are 16 px), a scroll bar instead of a menu taller
        # than the screen, and keyboard selection.
        self.history_menu = QMenu(self.history_button)
        self.history_menu.setObjectName(f"canvasImageHistoryMenu_{self._pane_id}")
        self.history_list = QListWidget(self.history_menu)
        self.history_list.setObjectName(f"canvasImageHistoryList_{self._pane_id}")
        self.history_list.setIconSize(QSize(*THUMBNAIL_SIZE))
        self.history_list.setUniformItemSizes(True)
        self.history_list.setFrameShape(QFrame.Shape.NoFrame)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_list.itemClicked.connect(self._activate_item)
        self.history_list.itemActivated.connect(self._activate_item)
        list_action = QWidgetAction(self.history_menu)
        list_action.setDefaultWidget(self.history_list)
        self.history_menu.addAction(list_action)
        self.history_menu.aboutToShow.connect(self._fill_menu)
        self.history_button.setMenu(self.history_menu)
        self.history_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._retranslate()
        self.set_state(self._state)

    # -- state -------------------------------------------------------------------------------

    @property
    def state(self) -> ImageHistoryBarState:
        return self._state

    def set_state(self, state: ImageHistoryBarState) -> None:
        self._state = state
        self.jump_back_button.setEnabled(state.can_jump_back)
        self.step_back_button.setEnabled(state.can_step_back)
        self.step_forward_button.setEnabled(state.can_step_forward)
        self.jump_forward_button.setEnabled(state.can_jump_forward)
        self.history_button.setEnabled(state.count > 0)
        self._refresh_position()

    def _refresh_position(self) -> None:
        state = self._state
        text = f"{state.position}/{state.count}" if state.count else ""
        self.history_button.setText(text)
        self.history_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if text
            else Qt.ToolButtonStyle.ToolButtonIconOnly
        )

    # -- translation -------------------------------------------------------------------------

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate()
        super().changeEvent(event)

    def _retranslate(self) -> None:
        set_compact_icon(
            self.jump_back_button,
            self.tr("К предыдущему изображению с действиями"),
            glyph="jump-back",
            tooltip=self.tr(
                "Вернуться к ближайшему раньше показанному изображению, "
                "с которым что-то делали: разметка, правка, обработка"
            ),
        )
        set_compact_icon(
            self.step_back_button,
            self.tr("Предыдущее показанное изображение"),
            glyph="chevron-left",
            tooltip=self.tr("Показать изображение, которое было в этом окне перед текущим"),
        )
        set_compact_icon(
            self.step_forward_button,
            self.tr("Следующее показанное изображение"),
            glyph="chevron-right",
            tooltip=self.tr("Показать изображение, которое было в этом окне после текущего"),
        )
        set_compact_icon(
            self.jump_forward_button,
            self.tr("К следующему изображению с действиями"),
            glyph="jump-forward",
            tooltip=self.tr(
                "Перейти к ближайшему позже показанному изображению, "
                "с которым что-то делали"
            ),
        )
        set_compact_icon(
            self.history_button,
            self.tr("История изображений окна"),
            glyph="history",
            tooltip=self.tr(
                "Изображения, которые показывались в этом окне, и номер текущего. "
                "Жирным выделены изображения, с которыми что-то делали"
            ),
        )
        self.history_button.setIconSize(QSize(16, 16))
        self._refresh_position()

    # -- list --------------------------------------------------------------------------------

    def _fill_menu(self) -> None:
        """Rebuild the list each time it opens: the history moves on meanwhile."""

        view = self.history_list
        view.clear()  # items are created here and never kept in Python
        self._chosen = False
        rows = tuple(self._rows())
        current_row = 0
        if not rows:
            item = QListWidgetItem(self.tr("Изображения ещё не показывались"))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            view.addItem(item)
        for index, row in enumerate(rows):
            text = self.tr("{entry} — сейчас").format(entry=row.text) if row.current else row.text
            item = QListWidgetItem(text)
            item.setData(ENTRY_ID_ROLE, row.entry_id)
            if row.tooltip:
                item.setToolTip(row.tooltip)
            if row.icon is not None:
                item.setIcon(row.icon)
            if row.acted:
                font = QFont(view.font())
                font.setBold(True)
                item.setFont(font)
            if not row.enabled:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            if row.current:
                current_row = index
            view.addItem(item)
        row_height = max(view.sizeHintForRow(0), THUMBNAIL_SIZE[1] + 4)
        visible = min(max(len(rows), 1), LIST_VISIBLE_ROWS)
        scroll = view.verticalScrollBar().sizeHint().width() if len(rows) > LIST_VISIBLE_ROWS else 0
        view.setFixedSize(
            max(LIST_MIN_WIDTH, view.sizeHintForColumn(0) + scroll + 2 * view.frameWidth() + 8),
            row_height * visible + 2 * view.frameWidth(),
        )
        if rows:
            view.setCurrentRow(current_row)
            view.scrollToItem(view.item(current_row), QListWidget.ScrollHint.PositionAtCenter)
        # Keyboard selection works once the popup is shown.
        QTimer.singleShot(0, view, view.setFocus)

    def _activate_item(self, item: QListWidgetItem) -> None:
        entry_id = item.data(ENTRY_ID_ROLE)
        # A click can also report activation: one choice per opened list.
        if entry_id is None or self._chosen or not item.flags() & Qt.ItemFlag.ItemIsEnabled:
            return
        self._chosen = True
        self.history_menu.close()
        self.entry_requested.emit(int(entry_id))
