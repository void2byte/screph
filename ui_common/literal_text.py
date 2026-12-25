"""Words from outside in widgets that recognize markup by themselves."""

from PySide6.QtCore import Qt
from PySide6.QtGui import Qt as GuiQt


def literal_text(text: str) -> str:
    """For tooltips and message boxes: Qt would draw the markup and open the files that it names."""
    if not GuiQt.mightBeRichText(text):
        return text
    return GuiQt.convertFromPlainText(text, Qt.WhiteSpaceMode.WhiteSpaceNormal)
