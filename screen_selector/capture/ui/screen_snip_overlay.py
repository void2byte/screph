"""Pick a part of a frozen desktop: a dragged region, a window or a whole screen.

Every screen gets one frameless surface that shows its part of the still,
dimmed, with the current target lit. A narrow translucent bar holds the three
modes as icons; the destination of the snip, the hint and every named action
are in a menu that opens from the bar's right end. The surfaces only pick:
the still, its pixels and the result's scale belong to ``FrozenDesktop``.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ui_common.compact_icons import set_compact_icon
from ui_common.icons import themed_icon

from ..application.screen_snip import (
    SNIP_MODES, SNIP_REGION, SNIP_SCREEN, SNIP_WINDOW, FrozenDesktop, SnipScreen, intersect,
)


MODE_GLYPHS = {SNIP_REGION: "select-area", SNIP_WINDOW: "window", SNIP_SCREEN: "monitor"}
BAR_ALPHA, MENU_ALPHA = 150, 232  # the bar lets the screen show through; the menu holds text
MENU_HIDE_DELAY_MS = 280


def _paint_panel(widget: QWidget, alpha: int, radius: float) -> None:
    """A rounded panel in the window colour; the screen under it stays visible."""
    with QPainter(widget) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fill = QColor(widget.palette().window().color())
        fill.setAlpha(alpha)
        edge = QColor(widget.palette().mid().color())
        edge.setAlpha(min(255, alpha + 60))
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def _button_style(palette: QPalette) -> str:
    """Flat buttons for a translucent panel; the chosen one is tinted and outlined.

    The tint is the highlight colour let through, so the icon and the text
    keep the ordinary ink in a dark and in a light theme.
    """
    tint = palette.highlight().color()
    return (
        "QToolButton { border:1px solid transparent; border-radius:5px; padding:3px;"
        " background:transparent; color:palette(button-text); }"
        "QToolButton:hover { background:rgba(127, 127, 127, 80); }"
        f"QToolButton:checked {{ background:rgba({tint.red()}, {tint.green()}, {tint.blue()}, 120);"
        " border-color:palette(highlight); }"
        "QToolButton:disabled { color:palette(mid); }"
    )


def _divider(parent: QWidget, *, vertical: bool) -> QFrame:
    """A hairline that reads on the translucent panel in both themes."""
    line = QFrame(parent)
    line.setFrameShape(QFrame.Shape.NoFrame)
    line.setStyleSheet("background:rgba(127, 127, 127, 140);")
    if vertical:
        line.setFixedWidth(1)
    else:
        line.setFixedHeight(1)
    return line


class _SnipMenu(QFrame):
    """Everything the bar does not show: where the snip goes, the hint and every action."""

    def __init__(self, overlay: "ScreenSnipOverlay", parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("screenSnipMenu")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet(_button_style(self.palette()) + "QToolButton { padding:3px 10px 3px 6px; }")
        self._overlay = overlay
        self.destination_label = QLabel(overlay.destination_text, self)
        self.destination_label.setObjectName("screenSnipDestination")
        self.destination_label.setVisible(bool(overlay.destination_text))
        self.hint_label = QLabel(self)
        self.hint_label.setObjectName("screenSnipHint")
        self.hint_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        line = _divider(self, vertical=False)
        self.actions: dict[str, QToolButton] = {}
        rows = QGridLayout()
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setHorizontalSpacing(16)
        rows.setVerticalSpacing(1)
        rows.setColumnStretch(0, 1)
        names = {SNIP_REGION: self.tr("Область"), SNIP_WINDOW: self.tr("Окно"), SNIP_SCREEN: self.tr("Экран")}
        entries = [(mode, names[mode], MODE_GLYPHS[mode], str(key)) for key, mode in enumerate(SNIP_MODES, 1)]
        entries.append(("cancel", self.tr("Отмена"), "close", "Esc"))
        for row, (name, label, glyph, key) in enumerate(entries):
            button = QToolButton(self)
            button.setObjectName("screenSnipAction_" + name)
            button.setText(label)
            button.setIcon(themed_icon("compact-" + glyph))
            button.setIconSize(QSize(16, 16))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCheckable(name != "cancel")
            button.setEnabled(name == "cancel" or name in overlay.available_modes)
            shortcut = QLabel(key, self)
            shortcut.setObjectName("screenSnipKey")
            shortcut.setForegroundRole(QPalette.ColorRole.PlaceholderText)
            shortcut.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            rows.addWidget(button, row, 0)
            rows.addWidget(shortcut, row, 1)
            self.actions[name] = button
        self.cancel_button = self.actions["cancel"]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        layout.addWidget(self.destination_label)
        layout.addWidget(self.hint_label)
        layout.addWidget(line)
        layout.addLayout(rows)
        self.hide()

    def paintEvent(self, _event) -> None:
        _paint_panel(self, MENU_ALPHA, 8.0)


class _SnipNote(QFrame):
    """Under the bar while user actions are recorded: where the snip goes, and the other place for it."""

    def __init__(self, overlay: "ScreenSnipOverlay", parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("screenSnipNote")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet(_button_style(self.palette()) + "QToolButton { padding:3px 8px;"
                           " border-color:rgba(127, 127, 127, 140); }")
        self._overlay = overlay
        self.label = QLabel(self)
        self.label.setObjectName("screenSnipRecording")
        self.change_button = QToolButton(self)
        self.change_button.setObjectName("screenSnipChangePlace")
        self.change_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.change_button.clicked.connect(overlay.change_place)
        self.change_button.setVisible(overlay.place_can_change)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 5, 6, 5)
        row.setSpacing(12)
        row.addWidget(self.label)
        row.addWidget(self.change_button)
        self.sync()

    def paintEvent(self, _event) -> None:
        _paint_panel(self, MENU_ALPHA, 7.0)

    def sync(self) -> None:
        if self._overlay.to_recording:
            self.label.setText(self.tr("Идёт запись действий: {recording}. Снимок встанет в неё по времени.").format(
                recording=self._overlay.recording_text))
            self.change_button.setText(self.tr("Сменить расположение"))
            self.change_button.setToolTip(self.tr("Добавить снимок в проект, как без записи"))
        else:
            self.label.setText(self._overlay.destination_text or self.tr("Снимок будет добавлен в проект."))
            self.change_button.setText(self.tr("Вернуть в запись действий"))
            self.change_button.setToolTip("")
        self.adjustSize()


class _SnipBar(QFrame):
    """A narrow row over the screen: the modes as icons and the handle of the menu.

    The bar shows only what is used on every snip. The destination, the hint
    and the named actions with their keys are in the menu that opens when the
    pointer rests on the handle at the right; a click or F1 keeps it open.
    """

    def __init__(self, overlay: "ScreenSnipOverlay", parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("screenSnipBar")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet(_button_style(self.palette()))
        self._overlay = overlay
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons: dict[str, QToolButton] = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(2)
        labels = {
            SNIP_REGION: (self.tr("Область"), self.tr("Выделить прямоугольную область (клавиша 1)")),
            SNIP_WINDOW: (self.tr("Окно"), self.tr("Выбрать окно целиком (клавиша 2)")),
            SNIP_SCREEN: (self.tr("Экран"), self.tr("Снять экран целиком (клавиша 3)")),
        }
        for mode in SNIP_MODES:
            button = QToolButton(self)
            button.setObjectName("screenSnipMode_" + mode)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            set_compact_icon(button, labels[mode][0], glyph=MODE_GLYPHS[mode], tooltip=labels[mode][1])
            button.setEnabled(mode in overlay.available_modes)
            button.clicked.connect(lambda _checked=False, value=mode: self._choose(value))
            self._group.addButton(button)
            self.buttons[mode] = button
            row.addWidget(button)
        row.addSpacing(2)
        row.addWidget(_divider(self, vertical=True))
        row.addSpacing(2)
        self.more_button = QToolButton(self)
        self.more_button.setObjectName("screenSnipMore")
        self.more_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        set_compact_icon(self.more_button, self.tr("Действия и подсказка"), glyph="chevron-down",
                         tooltip=self.tr("Куда попадёт снимок, подсказка и все действия (F1)"))
        row.addWidget(self.more_button)
        self.note = _SnipNote(overlay, parent) if overlay.recording_text else None
        self.menu = _SnipMenu(overlay, parent)
        for name, action in self.menu.actions.items():
            if name == "cancel":
                action.clicked.connect(overlay.cancel)
            else:
                action.clicked.connect(lambda _checked=False, value=name: self._choose(value))
        self._pinned = False
        self._inside: set[QObject] = set()
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(MENU_HIDE_DELAY_MS)
        self._hide_timer.timeout.connect(self._hide_when_left)
        self.more_button.clicked.connect(self.toggle_menu)
        self.more_button.installEventFilter(self)
        self.menu.installEventFilter(self)
        self.sync()

    def paintEvent(self, _event) -> None:
        _paint_panel(self, BAR_ALPHA, 7.0)

    # -- menu ----------------------------------------------------------------------------

    def eventFilter(self, watched, event) -> bool:
        if watched is self.more_button or watched is self.menu:
            if event.type() == QEvent.Type.Enter:
                self._inside.add(watched)
                self.show_menu()
            elif event.type() == QEvent.Type.Leave:
                self._inside.discard(watched)
                self._hide_timer.start()
        return super().eventFilter(watched, event)

    def place_menu(self) -> None:
        """Under the bar and its note, by the right edge of the bar, inside the screen."""
        self.menu.adjustSize()
        host = self.parentWidget()
        limit = max(8, (host.width() if host is not None else self.menu.width()) - self.menu.width() - 8)
        above = self if self.note is None else self.note
        self.menu.move(min(max(8, self.geometry().right() + 1 - self.menu.width()), limit),
                       above.geometry().bottom() + 5)

    def show_menu(self) -> None:
        self._hide_timer.stop()
        self.place_menu()
        self.menu.show()
        self.menu.raise_()

    def hide_menu(self) -> None:
        self._pinned = False
        self._hide_timer.stop()
        self.menu.hide()

    def toggle_menu(self) -> None:
        """Keep the menu open without the pointer on it, or close a kept one."""
        if self._pinned:
            self.hide_menu()
        else:
            self._pinned = True
            self.show_menu()

    def _hide_when_left(self) -> None:
        if not self._pinned and not self._inside:
            self.menu.hide()

    def _choose(self, mode: str) -> None:
        self.hide_menu()
        self._overlay.set_mode(mode)
        self.sync()

    # -- state ---------------------------------------------------------------------------

    def sync(self) -> None:
        mode = self._overlay.mode
        for name, button in self.buttons.items():
            button.setChecked(name == mode)
            self.menu.actions[name].setChecked(name == mode)
        self.menu.hint_label.setText({
            SNIP_REGION: self.tr("Протяните мышью по нужной области. Esc или правая кнопка — отмена."),
            SNIP_WINDOW: self.tr("Щёлкните по нужному окну. Esc или правая кнопка — отмена."),
            SNIP_SCREEN: self.tr("Щёлкните по нужному экрану. Esc или правая кнопка — отмена."),
        }[mode])
        if self.note is not None:
            self.note.sync()
            self.menu.destination_label.setVisible(bool(self._overlay.destination_text)
                                                   and not self._overlay.to_recording)
        self.adjustSize()
        if self.menu.isVisible():
            self.place_menu()


class _SnipSurface(QWidget):
    """One screen of the still; reports what the pointer picks on it."""

    def __init__(self, overlay: "ScreenSnipOverlay", screen: SnipScreen, qt_screen=None) -> None:
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setObjectName("screenSnipSurface")
        self.setAccessibleName(self.tr("Выбор области снимка экрана"))
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.overlay = overlay
        self.screen_info = screen
        self._pixmap = overlay.frozen.screen_pixmap(screen)
        self._drag_start: QPointF | None = None
        self._drag_current: QPointF | None = None
        self._hover: QPointF | None = None
        self.bar: _SnipBar | None = None
        if qt_screen is not None:
            self.setScreen(qt_screen)
        self.setGeometry(screen.logical)
        self.sync_mode()

    # -- geometry ------------------------------------------------------------------------

    def _global(self, local: QPointF) -> QPointF:
        return QPointF(local.x() + self.screen_info.logical.x(), local.y() + self.screen_info.logical.y())

    def _local_rect(self, physical) -> QRectF:
        visible = intersect(physical, self.screen_info.physical)
        if visible is None:
            return QRectF()
        rect = self.screen_info.to_logical(visible)
        return rect.translated(-self.screen_info.logical.x(), -self.screen_info.logical.y())

    def _clamped(self, point: QPointF) -> QPointF:
        return QPointF(min(max(point.x(), 0.0), float(self.width())),
                       min(max(point.y(), 0.0), float(self.height())))

    def _region_selection(self):
        if self._drag_start is None or self._drag_current is None:
            return None
        return self.overlay.frozen.select_region(
            self.screen_info, self._global(self._drag_start), self._global(self._drag_current))

    def _window_under(self, local: QPointF | None):
        if local is None:
            return None
        return self.overlay.frozen.window_at(*self.screen_info.to_physical(*self._global(local).toTuple()))

    def highlight(self):
        """What would be taken now: the lit rectangle and its size in native pixels."""
        mode = self.overlay.mode
        if mode == SNIP_REGION:
            selection = self._region_selection()
            return None if selection is None else (self._local_rect(selection.rect), selection.rect)
        if self._hover is None:
            return None
        if mode == SNIP_SCREEN:
            return QRectF(self.rect()), self.screen_info.physical
        window = self._window_under(self._hover)
        if window is None:
            return None
        selection = self.overlay.frozen.select_window(window)
        return None if selection is None else (self._local_rect(selection.rect), selection.rect)

    # -- presentation ---------------------------------------------------------------------

    def sync_mode(self) -> None:
        self._drag_start = self._drag_current = None
        self.setCursor(Qt.CursorShape.CrossCursor if self.overlay.mode == SNIP_REGION
                       else Qt.CursorShape.PointingHandCursor)
        if self.bar is not None:
            self.bar.sync()
            self._place_bar()
        self.update()

    def attach_bar(self) -> None:
        self.bar = _SnipBar(self.overlay, self)
        self._place_bar()
        self.bar.show()

    def _place_bar(self) -> None:
        if self.bar is not None:
            self.bar.adjustSize()
            self.bar.move(max(8, (self.width() - self.bar.width()) // 2), 12)
            if self.bar.note is not None:
                self.bar.note.move(max(8, (self.width() - self.bar.note.width()) // 2),
                                   self.bar.geometry().bottom() + 5)
            self.bar.place_menu()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_bar()

    def paintEvent(self, _event) -> None:
        with QPainter(self) as painter:
            target = QRectF(self.rect())
            painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
            painter.fillRect(target, QColor(0, 0, 0, 110))
            lit = self.highlight()
            if lit is None:
                return
            rect, physical = lit
            scale_x = self._pixmap.width() / max(1.0, target.width())
            scale_y = self._pixmap.height() / max(1.0, target.height())
            painter.drawPixmap(rect, self._pixmap, QRectF(rect.x() * scale_x, rect.y() * scale_y,
                                                          rect.width() * scale_x, rect.height() * scale_y))
            accent = self.palette().highlight().color()
            painter.setPen(QPen(accent, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(1.0, 1.0, -1.0, -1.0))
            # The size is the size of the frame the snip becomes: native pixels.
            label = f"{physical.width} × {physical.height}"
            metrics = painter.fontMetrics()
            box = QRectF(0, 0, metrics.horizontalAdvance(label) + 12, metrics.height() + 6)
            box.moveTo(min(max(rect.left(), 4.0), target.right() - box.width() - 4.0),
                       rect.bottom() + 6 if rect.bottom() + box.height() + 10 < target.bottom()
                       else max(4.0, rect.top() - box.height() - 6))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 190))
            painter.drawRoundedRect(box, 4.0, 4.0)
            painter.setPen(QColor(255, 255, 255))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)

    # -- input ----------------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.overlay.cancel()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.bar is not None:
            self.bar.hide_menu()  # the pick has begun: nothing covers the screen
        position = self._clamped(event.position())
        mode = self.overlay.mode
        if mode == SNIP_REGION:
            self._drag_start = self._drag_current = position
        elif mode == SNIP_SCREEN:
            self.overlay.finish(self.overlay.frozen.select_screen(self.screen_info))
        else:
            window = self._window_under(position)
            selection = None if window is None else self.overlay.frozen.select_window(window)
            if selection is not None:
                self.overlay.finish(selection)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        self._hover = self._clamped(event.position())
        if self._drag_start is not None:
            self._drag_current = self._hover
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._drag_start is None:
            return
        self._drag_current = self._clamped(event.position())
        selection = self._region_selection()
        self._drag_start = self._drag_current = None
        if selection is not None:
            self.overlay.finish(selection)
        self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.overlay.cancel()
            return
        chosen = {Qt.Key.Key_1: SNIP_REGION, Qt.Key.Key_2: SNIP_WINDOW, Qt.Key.Key_3: SNIP_SCREEN}.get(event.key())
        if chosen is not None:
            self.overlay.set_mode(chosen)
            return
        if event.key() == Qt.Key.Key_F1:
            self.overlay.toggle_menu()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        # Closing a surface by the window system is a cancel of the whole pick.
        if not self.overlay.closing:
            self.overlay.cancel()
        super().closeEvent(event)


def _global_keyboard():
    """The Windows keyboard hook library, or ``None`` where global keys are not observed."""
    from screph_process.platform_support import current_platform, supports_global_hotkeys

    if current_platform() != "windows" or not supports_global_hotkeys():
        return None
    try:
        import keyboard
    except Exception:  # the library is optional: Esc then works only in the focused still
        return None
    return keyboard


class _GlobalEscape(QObject):
    """Esc cancels the pick even when Windows keeps the keyboard in another program.

    The snip usually starts from a global hotkey pressed in another window, and
    Windows may refuse to activate the still: its key events then go to that
    window. For the life of the pick Esc is watched globally and gives the same
    cancel as "Cancel" in the menu. The key is only observed, not swallowed.
    """

    pressed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._keyboard = None
        self._handle = None

    def start(self) -> None:
        if self._handle is not None:
            return
        backend = _global_keyboard()
        if backend is None:
            return
        try:
            # The hook thread emits; the queued connection runs the cancel in the GUI thread.
            self._handle = backend.add_hotkey("esc", self.pressed.emit, suppress=False)
            self._keyboard = backend
        except Exception:
            self._handle = None

    def stop(self) -> None:
        handle, backend = self._handle, self._keyboard
        self._handle = self._keyboard = None
        if handle is None or backend is None:
            return
        try:
            backend.remove_hotkey(handle)
        except Exception:
            pass


class ScreenSnipOverlay(QObject):
    """One pick over a frozen desktop; emits the selection or ``None``."""

    finished = Signal(object)
    mode_changed = Signal(str)

    def __init__(self, frozen: FrozenDesktop, *, mode: str = SNIP_REGION, destination_text: str = "",
                 recording_text: str = "", place_can_change: bool = True,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.frozen = frozen
        self.destination_text = str(destination_text or "")
        # While user actions are recorded the snip goes there, unless the user chooses the usual place.
        self.recording_text = str(recording_text or "")
        self.to_recording = bool(self.recording_text)
        self.place_can_change = bool(place_can_change)
        # A window can be picked only where the windows of the still are known.
        self.available_modes = tuple(
            item for item in SNIP_MODES if item != SNIP_WINDOW or frozen.windows)
        self.mode = mode if mode in self.available_modes else SNIP_REGION
        self.surfaces: list[_SnipSurface] = []
        self.closing = False
        self._done = False
        self._escape = _GlobalEscape(self)
        self._escape.pressed.connect(self.cancel, Qt.ConnectionType.QueuedConnection)

    def show(self, *, qt_screens=None, cursor_position=None) -> None:
        by_name = {str(screen.name()): screen for screen in
                   (qt_screens if qt_screens is not None else QGuiApplication.screens())}
        for screen in self.frozen.screens:
            self.surfaces.append(_SnipSurface(self, screen, by_name.get(screen.name)))
        if not self.surfaces:
            self.cancel()
            return
        position = cursor_position if cursor_position is not None else QCursor.pos()
        focused = next((surface for surface in self.surfaces
                        if surface.screen_info.logical.contains(position)), self.surfaces[0])
        focused.attach_bar()
        for surface in self.surfaces:
            surface.show()
        self.activate()
        self._escape.start()

    def activate(self) -> None:
        """Give the keyboard back to the pick: the surface that carries the bar."""
        focused = next((surface for surface in self.surfaces if surface.bar is not None), None)
        if focused is None:
            return
        for surface in self.surfaces:
            surface.raise_()
        focused.raise_()
        focused.activateWindow()
        focused.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    @property
    def bar(self) -> _SnipBar | None:
        return next((surface.bar for surface in self.surfaces if surface.bar is not None), None)

    def set_mode(self, mode: str) -> None:
        if mode not in self.available_modes or mode == self.mode:
            if self.bar is not None:
                self.bar.sync()
            return
        self.mode = mode
        for surface in self.surfaces:
            surface.sync_mode()
        self.mode_changed.emit(mode)

    def change_place(self) -> None:
        """Send the snip to the project instead of the running recording, or back."""
        self.to_recording = bool(self.recording_text) and not self.to_recording
        for surface in self.surfaces:
            if surface.bar is not None:
                surface.sync_mode()

    def toggle_menu(self) -> None:
        """Open or close the menu with the destination, the hint and the actions."""
        if self.bar is not None:
            self.bar.toggle_menu()

    def finish(self, selection) -> None:
        if self._done:
            return
        self._done = True
        self.close()
        self.finished.emit(selection)

    def cancel(self) -> None:
        self.finish(None)

    def close(self) -> None:
        self.closing = True
        self._escape.stop()
        surfaces, self.surfaces = self.surfaces, []
        for surface in surfaces:
            surface.hide()
            surface.deleteLater()
