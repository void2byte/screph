"""Keep the film's capture owner visible across an owned native close."""
from PySide6.QtCore import QObject, Qt


def close_recorded_window(ex, button):
    """Transfer capture during clicked emission, before any nested event loop."""
    if not ex.selector.isVisible() or ex.selector.isMinimized():
        raise RuntimeError("The film's destination Selector must be visible before closing its window")
    connection = button.clicked.connect(
        lambda: ex.set_host(ex.selector), Qt.ConnectionType.DirectConnection)
    try:
        yield from ex.presentation.click(button, feedback=False)
    finally:
        QObject.disconnect(connection)
