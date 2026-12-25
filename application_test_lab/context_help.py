"""Click-only context help linked to the shared demonstration playback."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QStyle,
    QToolButton,
    QVBoxLayout,
)

from ui_common.icons import themed_icon


def _topic(key):
    from .help_topics import get_topic

    return get_topic(key)


def _demonstrations():
    from .demonstrations import DEMONSTRATIONS

    return {item.scenario_id: item for item in DEMONSTRATIONS}


def _missing_assets():
    from .distribution import missing_demo_assets

    return missing_demo_assets()


def _shared_player():
    from .demo_playback import demonstration_playback

    return demonstration_playback()


class _DemoLink(QLabel):
    """A wrapping, focusable link for one exact demonstration scenario."""

    def __init__(self, scenario_id: str, label: str, parent):
        super().__init__(parent)
        self.scenario_id = scenario_id
        self.setObjectName(f"demoHelpPlay_{scenario_id}")
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setText(f'<a href="{escape(scenario_id, quote=True)}">{escape(label)}</a>')
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.setOpenExternalLinks(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(label)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.linkActivated.emit(self.scenario_id)
            event.accept()
            return
        super().keyPressEvent(event)


class _DemoHelpPopup(QFrame):
    """Dismiss an anchor click without replaying it as a fresh open request."""

    def mousePressEvent(self, event):
        owner = self.parentWidget()
        if (event.button() == Qt.MouseButton.LeftButton
                and not self.rect().contains(event.position().toPoint())
                and owner.rect().contains(owner.mapFromGlobal(event.globalPosition().toPoint()))):
            # Qt resets this attribute for each mouse event: set it while
            # handling the dismissing press, before QWidget closes the popup.
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
        super().mousePressEvent(event)


class DemoHelpButton(QToolButton):
    """Compact help icon: brief help and demonstrations for one interface block."""

    def __init__(self, topic_key, settings_manager, parent=None):
        super().__init__(parent)
        self.topic_key = str(topic_key)
        self.settings_manager = settings_manager
        self.setObjectName(f"demoHelp_{self.topic_key}")
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._sync_icon()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._popup = None
        self._player = None
        self._missing = ()
        self.clicked.connect(self._toggle_popup)
        self.retranslate_ui()

    def _sync_icon(self):
        # A "play" triangle beside tab names and source buttons read as "run
        # this"; the button opens brief help with demonstrations. The vector
        # glyph resolves theme colours at paint time, so it stays visible on
        # the dark palette where some styles draw their help icon too faintly.
        self.setIcon(themed_icon("question"))
        size = self.style().pixelMetric(QStyle.PixelMetric.PM_SmallIconSize, None, self)
        self.setIconSize(QSize(size, size))

    def set_topic(self, topic_key):
        """Follow the active block without creating another button or player."""
        if self.topic_key == topic_key:
            return
        _topic(topic_key)
        self.topic_key = str(topic_key)
        self.setObjectName(f"demoHelp_{self.topic_key}")
        self.retranslate_ui()

    def _toggle_popup(self):
        if self._popup is not None and self._popup.isVisible():
            self._popup.hide()
            return
        self._open_popup()

    def _ensure_popup(self):
        if self._popup is not None:
            return
        popup = _DemoHelpPopup(self, Qt.WindowType.Popup)
        popup.setObjectName(f"demoHelpPopup_{self.topic_key}")
        popup.setFrameShape(QFrame.Shape.StyledPanel)
        popup.setAutoFillBackground(True)
        layout = QVBoxLayout(popup)
        title = QLabel(popup)
        title.setObjectName("demoHelpTitle")
        title_font = title.font()
        title_font.setBold(True)
        title.setFont(title_font)
        title.setWordWrap(True)
        layout.addWidget(title)
        description = QLabel(popup)
        description.setObjectName("demoHelpDescription")
        description.setTextFormat(Qt.TextFormat.PlainText)
        description.setWordWrap(True)
        description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(description)
        links = QVBoxLayout()
        layout.addLayout(links)
        status = QLabel(popup)
        status.setObjectName("demoHelpStatus")
        status.setWordWrap(True)
        layout.addWidget(status)
        stop_button = QPushButton(popup)
        stop_button.setObjectName("demoHelpStop")
        stop_button.clicked.connect(self._stop)
        layout.addWidget(stop_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._popup = popup
        self._title = title
        self._description = description
        self._links = links
        self._status = status
        self._stop_button = stop_button

    def _open_popup(self):
        self._ensure_popup()
        if self._player is None:
            self._player = _shared_player()
            self._player.state_changed.connect(self._playback_state_changed)
        self._missing = tuple(_missing_assets())
        self._refresh_content()
        self._fit_and_position()
        self._popup.show()
        self._popup.raise_()

    def _fit_and_position(self):
        below = self.mapToGlobal(QPoint(0, self.height()))
        screen = QGuiApplication.screenAt(below) or self.screen()
        available = screen.availableGeometry()
        topic = _topic(self.topic_key)
        metrics = self.fontMetrics()
        link_widths = [metrics.horizontalAdvance(self._links.itemAt(index).widget().accessibleName())
                       for index in range(self._links.count())]
        natural_content = max((metrics.horizontalAdvance(topic.title), *link_widths), default=0)
        margin = self._popup.layout().contentsMargins()
        horizontal_margin = margin.left() + margin.right()
        compact_content = max(metrics.averageCharWidth() * 38,
                              min(natural_content, metrics.averageCharWidth() * 62))
        width = min(max(1, available.width() - 16), compact_content + horizontal_margin)
        self._popup.setFixedWidth(width)
        # adjustSize() evaluates height at the preferred width, which can differ
        # from this screen-bounded width and clip a wrapping description.
        self._popup.resize(width, self._popup.layout().totalHeightForWidth(width))
        width, height = self._popup.width(), self._popup.height()
        x = max(available.left(), min(below.x(), available.right() - width + 1))
        y = below.y()
        if y + height > available.bottom() + 1:
            y = self.mapToGlobal(QPoint(0, 0)).y() - height
        y = max(available.top(), min(y, available.bottom() - height + 1))
        self._popup.move(x, y)

    def _refresh_content(self):
        topic = _topic(self.topic_key)
        demonstrations = _demonstrations()
        self._title.setText(topic.title)
        self._description.setText(topic.description)
        while self._links.count():
            item = self._links.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        for scenario_id in topic.scenario_ids:
            definition = demonstrations.get(scenario_id)
            if definition is None:
                continue
            demo_title = QCoreApplication.translate("ApplicationTestLabCatalog", definition.title)
            label = self.tr("Посмотреть демонстрацию: %1").replace("%1", demo_title)
            link = _DemoLink(scenario_id, label, self._popup)
            link.linkActivated.connect(lambda _href, sid=scenario_id: self._start(sid))
            self._links.addWidget(link)
        self._stop_button.setText(self.tr("Остановить демонстрацию"))
        self._sync_state()

    def _sync_state(self):
        busy = bool(self._player and self._player.busy)
        for index in range(self._links.count()):
            self._links.itemAt(index).widget().setEnabled(not busy and not self._missing)
        self._stop_button.setVisible(busy)
        if self._missing:
            self._status.setText(self.tr(
                "Учебные демонстрации не установлены или их файлы неполны. "
                "Выберите компонент «Учебные демонстрации» в установщике Screph."
            ))
        else:
            self._status.setText(str(self._player.message or "") if self._player else "")
        self._status.setVisible(bool(self._status.text()))

    def _start(self, scenario_id):
        if self._player is None or self._player.busy:
            self._sync_state()
            return
        self._missing = tuple(_missing_assets())
        if self._missing:
            self._sync_state()
            return
        try:
            # Release the popup grab before deciding whether existing windows
            # are available for a read-only presentation.
            if self._popup is not None:
                self._popup.hide()
            self._player.start((scenario_id,), self.settings_manager)
        except Exception as error:
            if self._popup is not None:
                self._popup.show()
            self._status.setText(str(error))
            self._status.show()
            return
        self._sync_state()

    def _stop(self):
        if self._player is not None and self._player.busy:
            self._player.stop()
        self._sync_state()

    def _playback_state_changed(self, _busy, _message):
        if self._popup is not None:
            self._sync_state()
            if self._popup.isVisible():
                self._fit_and_position()

    def retranslate_ui(self):
        label = self.tr("Справка и демонстрации: %1").replace("%1", _topic(self.topic_key).title)
        self.setAccessibleName(label)
        self.setAccessibleDescription(self.tr("Открыть краткую справку и учебные демонстрации"))
        self.setToolTip(label)
        if self._popup is not None:
            self._refresh_content()
            if self._popup.isVisible():
                self._fit_and_position()

    def changeEvent(self, event: QEvent):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_popup"):
            self.retranslate_ui()
        elif event.type() == QEvent.Type.StyleChange:
            self._sync_icon()
        super().changeEvent(event)

    def hideEvent(self, event):
        if self._popup is not None:
            self._popup.hide()
        super().hideEvent(event)
