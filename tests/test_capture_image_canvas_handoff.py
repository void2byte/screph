"""A changed image source must reach Canvas even if its frame index stays zero."""
from PySide6.QtGui import QColor, QImage

from screen_selector.capture.widget import ScreenCaptureWidget
from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import TranslationManager


def test_image_import_and_replacement_publish_current_pixels(qtbot, tmp_path):
    settings = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    translations = TranslationManager(settings)
    widget = ScreenCaptureWidget(translations, settings_manager=settings)
    qtbot.addWidget(widget)
    received = []
    widget.frame_selected.connect(
        lambda index: received.append((index, widget.get_frame(index).toImage().pixelColor(0, 0).getRgb()))
    )
    try:
        for name, color in (("first", QColor(40, 80, 120)), ("replacement", QColor(180, 100, 20))):
            source = tmp_path / f"{name}.png"
            image = QImage(32, 24, QImage.Format.Format_RGB32)
            image.fill(color)
            assert image.save(str(source))
            received.clear()
            assert widget.controller.source_controller.replace_media_sources([str(source)])
            qtbot.waitUntil(lambda: bool(received))
            assert received[-1] == (0, color.getRgb())
            assert widget.controller.model.get_current_frame_number() == 0
    finally:
        widget.cleanup()
        translations.cleanup()
