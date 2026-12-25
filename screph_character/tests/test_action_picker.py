"""The action chooser animates real scores without starting live actors."""
from PySide6.QtCore import QCoreApplication, QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QVBoxLayout, QWidget

from screph_character.action_catalog import ACTION_CATALOG, TARGET_ACTIONS
from screph_character.action_picker import AnimatedActionPicker


def picker_for(qtbot):
    host = QWidget()
    layout = QVBoxLayout(host)
    picker = AnimatedActionPicker(host)
    picker.add_catalog()
    layout.addWidget(picker)
    qtbot.addWidget(host)
    host.resize(420, 100)
    return host, picker


def frame(picker, name, seconds):
    image = QImage(232, 184, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    picker.paint_thumbnail(painter, QRectF(0, 0, 232, 184), name, seconds)
    painter.end()
    return image


def test_catalog_ids_keyboard_selection_and_translation_preserve_choice(qtbot):
    host, picker = picker_for(qtbot)
    expected = [action.name for action in ACTION_CATALOG if action.name not in TARGET_ACTIONS]
    assert picker.count() == 23
    assert [picker.itemData(row) for row in range(picker.count())] == expected
    host.show()
    picker.setFocus()
    qtbot.keyClick(picker, Qt.Key.Key_Down)
    assert picker.currentData() == expected[1]
    qtbot.keyClick(picker, Qt.Key.Key_F4)
    qtbot.waitUntil(picker.view().isVisible)
    qtbot.keyClick(picker.view(), Qt.Key.Key_Down)
    qtbot.keyClick(picker.view(), Qt.Key.Key_Return)
    assert picker.currentData() == expected[2]
    assert not picker.view().isVisible()
    QCoreApplication.sendEvent(picker, QEvent(QEvent.Type.LanguageChange))
    assert picker.currentData() == expected[2]
    assert picker.accessibleName() and picker.toolTip()


def test_one_clock_stops_with_hidden_parent_and_survives_popup_cycles(qtbot):
    host, picker = picker_for(qtbot)
    assert len(picker.findChildren(QTimer)) == 1
    assert not picker._timer.isActive()
    host.show()
    qtbot.waitUntil(picker._timer.isActive)
    qtbot.waitUntil(lambda: picker.preview_seconds > .05)
    for _ in range(2):
        picker.showPopup()
        assert picker.view().isVisible()
        picker.hidePopup()
        assert picker._timer.isActive()  # Selected thumbnail still animates.
    picker.showPopup()
    host.hide()
    assert not picker._timer.isActive()
    assert not picker.view().isVisible()
    assert picker.preview_seconds == 0
    host.show()
    qtbot.waitUntil(picker._timer.isActive)
    host.close()
    assert not picker._timer.isActive()


def test_thumbnails_sample_real_scores_deterministically_without_state_leak(qtbot):
    _, picker = picker_for(qtbot)
    first = frame(picker, "wave", .5)
    assert first != frame(picker, "wave", 1.2)
    assert first == frame(picker, "wave", .5)
    assert first != frame(picker, "facepalm", 1.2)
    frame(picker, "coffee", 1.5)
    assert picker._robot.action_props
    assert first == frame(picker, "wave", .5)
    assert not picker._robot.action_props
    assert picker._robot.scene() is None
    assert not picker._timer.isActive()


def test_popup_paints_visible_rows_only_and_accepts_plain_rows(qtbot, monkeypatch):
    host, picker = picker_for(qtbot)
    picker.insertItem(0, "—", "none")
    picker.setCurrentIndex(0)
    assert picker.currentData() == "none"
    painted = set()
    original = picker.paint_thumbnail

    def record(painter, rect, name, seconds):
        painted.add(name)
        original(painter, rect, name, seconds)

    monkeypatch.setattr(picker, "paint_thumbnail", record)
    host.show()
    picker.showPopup()
    qtbot.waitUntil(lambda: bool(painted))
    assert len(painted) < 23
    picker.view().scrollToBottom()
    qtbot.waitUntil(lambda: "stretch" in painted)
    picker.hidePopup()
