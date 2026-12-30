from types import SimpleNamespace

from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QFont, QHelpEvent, QMouseEvent
from PySide6.QtWidgets import QWidget
from shiboken6 import delete

from screen_selector.selector.ui.shell.tooltip_manager import (
    TOOLTIP_DISPLAY_DURATION_MS,
    TooltipManager,
    _tooltip_font,
    build_learning_tooltip_html,
    prepare_tooltip_html,
    strip_tooltip_details,
)


def test_tooltip_font_replaces_legacy_ms_sans_serif():
    app = SimpleNamespace(font=lambda: QFont("MS Sans Serif", 9))

    font = _tooltip_font(app)

    assert font.family() == "Segoe UI"
    assert font.pointSize() == 11


def test_learning_tooltip_escapes_text_and_adds_optional_details():
    tooltip = build_learning_tooltip_html(
        "Кнопка <draft&1>",
        details="Строка 1\nСтрока <2>",
        width=260,
    )

    assert "width:260px" in tooltip
    assert "Кнопка &lt;draft&amp;1&gt;" in tooltip
    assert "Строка 1<br>Строка &lt;2&gt;" in tooltip
    assert "<draft&1>" not in tooltip
    assert "Подробнее" in tooltip
    assert "Подсказки можно отключить" not in tooltip


def test_prepare_tooltip_html_can_hide_learning_details():
    tooltip = build_learning_tooltip_html("Коротко", details="Полное описание")

    compact = prepare_tooltip_html(tooltip, details_enabled=False)

    assert "Коротко" in compact
    assert "Полное описание" not in compact
    assert "Подробнее" not in compact


def test_strip_tooltip_details_tolerates_plain_tooltips_without_markers():
    assert strip_tooltip_details("<qt>plain</qt>") == "<qt>plain</qt>"


def test_tooltip_manager_shows_tooltip_for_two_minutes(monkeypatch):
    calls = []
    manager = TooltipManager(settings_manager=None)

    monkeypatch.setattr(
        "screen_selector.selector.ui.shell.tooltip_manager.QToolTip.showText",
        lambda pos, text, target, rect, duration_ms: calls.append(
            (pos, text, target, rect, duration_ms)
        ),
    )

    manager._show_tooltip("pos", "body", "target")

    assert calls
    assert calls[0][-1] == 120_000
    assert calls[0][-1] == TOOLTIP_DISPLAY_DURATION_MS


def test_tooltip_reuses_timer_and_never_targets_deleted_widgets(qapp, qtbot, monkeypatch):
    owner = QWidget()
    qtbot.addWidget(owner)
    manager = TooltipManager(None, owner)
    manager.install()
    manager.delay_ms = 1000
    shown = []
    monkeypatch.setattr(manager, "_show_tooltip", lambda *args: shown.append(args))
    widget = QWidget(owner)
    widget.setToolTip("test")
    owner.show()
    qtbot.waitExposed(owner)
    for _ in range(3):
        qapp.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, QPoint(), QPoint()))
    assert len(manager.findChildren(QTimer)) == 1
    assert manager._timer.isActive()
    qapp.sendEvent(widget, QEvent(QEvent.Type.Leave))
    assert not manager._timer.isActive()
    qapp.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, QPoint(), QPoint()))
    qapp.sendEvent(owner.windowHandle(), QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(), QPointF(), Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    ))
    qapp.sendEvent(owner.windowHandle(), QMouseEvent(
        QEvent.Type.MouseButtonRelease, QPointF(), QPointF(), Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
    ))
    assert not manager._timer.isActive()
    qapp.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, QPoint(), QPoint()))
    manager._show_pending()
    assert len(shown) == 1
    shown.clear()
    qapp.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, QPoint(), QPoint()))
    widget.hide()
    manager._show_pending()
    assert not shown
    widget.show()
    qapp.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, QPoint(), QPoint()))
    assert manager._timer.isActive()
    delete(widget)
    manager._show_pending()
    assert not shown
    assert manager._target is None
