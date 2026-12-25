from PySide6.QtWidgets import QApplication

from auth.account_widget import ModernAccountWidget
from gui.main_window import MainWindow


def _get_app():
    return QApplication.instance() or QApplication([])


def test_main_window_uses_real_account_widget():
    app = _get_app()
    window = MainWindow()
    try:
        assert isinstance(window.account_widget, ModernAccountWidget)
        assert window.auth_manager is window.account_widget.auth_manager
        assert hasattr(window.account_widget, "cleanup")
        assert window.account_widget.usage_group.isHidden()
        assert window.account_widget.label_status_caption.isHidden()
        assert window.account_widget.subscription_label.isHidden()
    finally:
        window.account_widget.cleanup()
        window.deleteLater()
        app.processEvents()
