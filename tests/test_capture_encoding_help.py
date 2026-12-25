"""Help on the format and compression choices of the capture series."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from screen_selector.capture.domain.capture_settings import ImageSeriesSettings
from screen_selector.capture.settings.encoding_help import (
    JPEG_QUALITIES, PNG_LEVELS, CaptureEncodingHelpDialog, number, png_level_facts,
)
from screen_selector.capture.settings.fast_capture_settings import FastCaptureSettingsWidget


def test_the_question_button_opens_one_reference_window_beside_the_settings(qtbot):
    widget = FastCaptureSettingsWidget()
    qtbot.addWidget(widget)
    button = widget.encoding_help_button
    assert button.objectName() == "captureEncodingHelpButton"
    assert not button.icon().isNull()
    assert button.accessibleName()

    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    dialog = widget._encoding_help_dialog
    assert isinstance(dialog, CaptureEncodingHelpDialog)
    assert dialog.isVisible() and not dialog.isModal()
    assert dialog.windowTitle()

    text = dialog.browser.toPlainText()
    locale = dialog.locale()
    for level, megabytes, _encode, _rate in PNG_LEVELS:
        assert number(locale, megabytes, 2) in text, level
    for quality, megabytes, _encode, _change in JPEG_QUALITIES:
        assert number(locale, megabytes, 2) in text, quality
    assert "4:4:4" in text

    # The settings stay usable while the window is open, and a second click reuses it.
    widget.png_compression_spin.setValue(3)
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert widget._encoding_help_dialog is dialog

    dialog.buttons.button(QDialogButtonBox.StandardButton.Close).click()
    assert not dialog.isVisible()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert dialog.isVisible()
    dialog.close()


def test_the_reference_window_rebuilds_its_text_on_a_language_change(qtbot):
    dialog = CaptureEncodingHelpDialog()
    qtbot.addWidget(dialog)
    dialog.browser.setHtml("")
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert "PNG" in dialog.browser.toPlainText()


def test_every_compression_choice_explains_its_cost_on_hover(qtbot):
    widget = FastCaptureSettingsWidget()
    qtbot.addWidget(widget)
    locale = widget.locale()
    png_index = widget.format_combo.findData("png")
    jpeg_index = widget.format_combo.findData("jpeg")
    png_item = widget.format_combo.itemData(png_index, Qt.ItemDataRole.ToolTipRole)
    jpeg_item = widget.format_combo.itemData(jpeg_index, Qt.ItemDataRole.ToolTipRole)
    assert "PNG" in png_item and number(locale, PNG_LEVELS[0][1], 2) in png_item
    assert "JPEG" in jpeg_item and "4:4:4" in jpeg_item
    assert png_item != jpeg_item != widget.format_combo.toolTip()

    level_tip = widget.png_compression_spin.toolTip()
    for level in (0, 1, 3, 9):
        megabytes, milliseconds, _rate = png_level_facts(level)
        assert number(locale, megabytes, 2) in level_tip
        assert number(locale, milliseconds) in level_tip
    quality_tip = widget.jpeg_quality_slider.toolTip()
    for quality in (98, 95, 90, 80):
        megabytes = next(row[1] for row in JPEG_QUALITIES if row[0] == quality)
        assert number(locale, megabytes, 2) in quality_tip
    assert widget.jpeg_quality_label.toolTip() == quality_tip
    assert widget.png_compression_spin.toolTipDuration() >= 30_000


def test_the_quality_slider_starts_at_the_default_of_the_series_settings(qtbot):
    widget = FastCaptureSettingsWidget()
    qtbot.addWidget(widget)
    assert ImageSeriesSettings().jpg_quality == 95
    assert widget.jpeg_quality_slider.value() == 95
    assert widget.get_settings().jpg_quality == 95
