from types import SimpleNamespace

from PySide6.QtGui import QFont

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
