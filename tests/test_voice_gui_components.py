from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from voice_control.ui.gui_components import StatusBar


_APP = QApplication.instance() or QApplication([])


def test_voice_status_bar_labels_use_plain_text() -> None:
    status_bar = StatusBar()

    assert status_bar.status_label.textFormat() == Qt.TextFormat.PlainText
    assert status_bar.info_label.textFormat() == Qt.TextFormat.PlainText

    status_bar.set_status("<b>raw status</b>")
    status_bar.set_info("<i>raw info</i>")

    assert status_bar.status_label.text() == "<b>raw status</b>"
    assert status_bar.info_label.text() == "<i>raw info</i>"

    status_bar.deleteLater()
    _APP.processEvents()
