"""Compact presentation keeps action semantics and palette-aware SVG artwork."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPalette
from PySide6.QtWidgets import QPushButton, QToolButton

from ui_common.compact_icon_artwork import COMPACT_GLYPHS
from ui_common.compact_icons import set_compact_icon
from ui_common.icons import themed_icon


def test_compact_button_retains_shortcut_check_state_and_state_description(qtbot):
    button = QPushButton("Start")
    qtbot.addWidget(button)
    button.setCheckable(True)
    button.setChecked(True)
    button.setShortcut("Ctrl+P")
    button.setObjectName("previewPlayback")
    set_compact_icon(button, "Pause preview", glyph="pause", tooltip="Ctrl+P")
    assert button.text() == ""
    assert button.accessibleName() == "Pause preview"
    assert button.toolTip() == "Pause preview\nCtrl+P"
    assert button.accessibleDescription() == button.toolTip()
    assert button.shortcut().toString() == "Ctrl+P"
    assert button.objectName() == "previewPlayback"
    assert button.isChecked()
    with qtbot.waitSignal(button.clicked):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    set_compact_icon(button, "Resume preview", glyph="play")
    assert not button.isChecked()
    assert button.icon().name() == "compact-play"
    assert button.accessibleName() == button.toolTip() == "Resume preview"
    assert button.iconSize() == QSize(16, 16)


def test_action_keeps_menu_name_and_toolbutton_keeps_menu(qtbot):
    from PySide6.QtWidgets import QMenu
    button = QToolButton()
    qtbot.addWidget(button)
    menu = QMenu(button)
    button.setMenu(menu)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    set_compact_icon(button, "Draft actions", glyph="file-edit")
    assert button.menu() is menu
    assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    action = QAction(button)
    action.setShortcut("Ctrl+S")
    set_compact_icon(action, "Save project", glyph="save")
    assert action.text() == action.toolTip() == "Save project"
    assert action.shortcut().toString() == "Ctrl+S"


def test_repeated_state_and_language_updates_retain_icon(qtbot):
    button = QPushButton()
    qtbot.addWidget(button)
    action = QAction(button)
    for control in (button, action):
        set_compact_icon(control, "Play", glyph="play")
        initial_key = control.icon().cacheKey()
        for index in range(50):
            set_compact_icon(control, "Воспроизвести", glyph="play", tooltip=f"Кадр {index}")
            assert control.icon().cacheKey() == initial_key
        assert control.toolTip() == "Воспроизвести\nКадр 49"
        set_compact_icon(control, "Pause", glyph="pause")
        assert control.icon().cacheKey() != initial_key
        assert control.icon().name() == "compact-pause"


def test_reviewed_icons_render_with_retained_theme_and_disabled_colors(qapp):
    original = QPalette(qapp.palette())
    icons = {key: themed_icon(key) for key in COMPACT_GLYPHS}
    try:
        for color in (QColor("#202020"), QColor("#e0e0e0")):
            palette = QPalette(original)
            palette.setColor(QPalette.ColorRole.ButtonText, color)
            palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#707070"))
            qapp.setPalette(palette)
            for key, icon in icons.items():
                for mode, expected in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, QColor("#707070"))):
                    pixmap = icon.pixmap(QSize(16, 16), 2, mode)
                    assert pixmap.size() == QSize(32, 32), key
                    image = pixmap.toImage()
                    pixels = [image.pixelColor(x, y) for y in range(32) for x in range(32)]
                    assert any(pixel.alpha() > 200 and pixel.name() == expected.name() for pixel in pixels), key
    finally:
        qapp.setPalette(original)
