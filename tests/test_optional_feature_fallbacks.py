from pathlib import Path

from PySide6.QtWidgets import QApplication

from optional_features.registry import (
    clear_optional_feature_registry_cache,
    get_optional_feature_registry,
)
from optional_features.stubs import (
    AccountWidgetStub,
)
_APP = QApplication.instance() or QApplication([])


def _process_events():
    _APP.processEvents()


def test_optional_feature_registry_uses_account_stub_when_disabled(monkeypatch):
    monkeypatch.setenv("SCREPH_ACCOUNT_ENABLED", "false")
    clear_optional_feature_registry_cache()

    registry = get_optional_feature_registry()

    assert registry.account_widget.cls is AccountWidgetStub
    assert registry.account_widget.available is False
    assert not hasattr(registry, "monetization_service")
    assert not hasattr(registry, "balance_widget")
    assert not hasattr(registry, "voice_monetization_tab")

    clear_optional_feature_registry_cache()


def test_main_window_uses_account_stub_when_account_feature_is_disabled(monkeypatch):
    from gui.main_window import MainWindow

    monkeypatch.setenv("SCREPH_ACCOUNT_ENABLED", "false")
    clear_optional_feature_registry_cache()

    window = MainWindow()
    try:
        assert isinstance(window.account_widget, AccountWidgetStub)
        assert window.auth_manager is window.account_widget.auth_manager
        assert window.optional_features.account_widget.available is False
        assert window.account_widget.usage_group.isHidden()
        assert window.account_widget.label_status_caption.isHidden()
        assert window.account_widget.subscription_label.isHidden()
    finally:
        window.account_widget.cleanup()
        window.deleteLater()
        _process_events()
        clear_optional_feature_registry_cache()
def test_voice_ui_has_no_monetization_runtime_surface():
    source = Path("voice_control/screph_integration/main_window.py").read_text(
        encoding="utf-8"
    )
    annotation_source = Path("voice_control/voice_annotation_widget.py").read_text(
        encoding="utf-8"
    )

    assert "monetization" not in source.casefold()
    assert "monetization" not in annotation_source.casefold()
