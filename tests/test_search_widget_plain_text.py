from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from gui.search.widget import SettingsSearchWidget, _plain_tooltip_html


_APP = QApplication.instance() or QApplication([])


def test_search_widget_hint_uses_plain_text():
    widget = SettingsSearchWidget()

    assert widget._hint_label.textFormat() == Qt.TextFormat.PlainText

    widget.deleteLater()
    _APP.processEvents()


def test_search_widget_plain_tooltip_escapes_result_text():
    tooltip = _plain_tooltip_html("Текст: <draft&1>\nEN: <raw>")

    assert tooltip.startswith("<qt>")
    assert "Текст: &lt;draft&amp;1&gt;<br>EN: &lt;raw&gt;" in tooltip
    assert "<draft&1>" not in tooltip
