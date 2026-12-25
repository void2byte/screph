from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from screen_selector.capture.ui.capture_statistics_panel import CaptureStatisticsPanel


_APP = QApplication.instance() or QApplication([])


def test_capture_statistics_output_path_escapes_html() -> None:
    panel = CaptureStatisticsPanel()
    path = r"C:\captures\run & review <draft>"

    panel.update_output_path(path)

    assert panel.info_label.textFormat() == Qt.TextFormat.RichText
    rendered = panel.info_label.text()
    assert "run &amp; review &lt;draft&gt;" in rendered
    assert "run & review <draft>" not in rendered
    tooltip = panel.info_label.toolTip()
    assert tooltip.startswith("<qt>")
    assert "run &amp; review &lt;draft&gt;" in tooltip

    panel.deleteLater()
    _APP.processEvents()


def test_capture_statistics_info_message_uses_plain_text() -> None:
    panel = CaptureStatisticsPanel()

    panel.update_info_message("<b>raw & status</b>")

    assert panel.info_label.textFormat() == Qt.TextFormat.PlainText
    assert panel.info_label.text() == "<b>raw & status</b>"
    assert panel.info_label.toolTip() == ""

    panel.deleteLater()
    _APP.processEvents()


def test_capture_statistics_output_path_link_emits_open_signal() -> None:
    panel = CaptureStatisticsPanel()
    opened = []
    panel.open_folder_clicked.connect(lambda: opened.append(True))

    panel.update_output_path(r"C:\captures\session")
    panel.info_label.linkActivated.emit("file:///C:/captures/session")

    assert opened == [True]

    panel.deleteLater()
    _APP.processEvents()
