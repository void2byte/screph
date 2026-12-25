"""Account composition, shared update checks and service boundaries, without I/O."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

import gui.app as app_module
from gui.account_page import AccountPage
from gui.account_updates import AccountUpdatesWidget
from gui.update_flow import UpdateFlowResult, UpdateFlowStatus
from utils.update_service import UpdateCheckResult, UpdateManagerState


class Settings:
    def __init__(self):
        self.values = {"updates.auto_check_on_startup": True}

    def get_setting(self, key, default=None, **kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


@pytest.fixture
def state(monkeypatch):
    state = UpdateManagerState("1.0", "stable", "https://example.test/updates/", Path("C:/Screph/MaintenanceTool.exe"))
    monkeypatch.setattr("gui.account_updates.get_update_manager_state", lambda: state)
    return state


def result(*, available=False, error=None):
    return UpdateCheckResult("1.0", "1.1", "https://example.test/updates/", "screph", available, error)


def test_checks_are_shared_and_cleanup_discards_late_result(qtbot, monkeypatch, state):
    entered, release = Event(), Event()
    calls = []

    def check():
        calls.append(True)
        entered.set()
        release.wait(5)
        return result(available=True)

    monkeypatch.setattr("gui.account_updates.check_for_updates", check)
    widget = AccountUpdatesWidget(Settings())
    qtbot.addWidget(widget)
    automatic = Mock()
    widget.controller.automatic_check_finished.connect(automatic)
    try:
        qtbot.mouseClick(widget.check_updates_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        assert not widget.check_updates_button.isEnabled()
        assert not widget.controller.check_updates(automatic=True)
        assert len(calls) == 1
        widget.cleanup()
        before = widget.check_result_label.text()
        release.set()
        qtbot.waitUntil(lambda: not widget.controller.running)
        assert widget.check_result_label.text() == before
        automatic.assert_not_called()
    finally:
        release.set()
        widget.cleanup()
        qtbot.waitUntil(lambda: not widget.controller.running)


@pytest.mark.parametrize("available,error", [(True, None), (False, None), (False, "offline")])
def test_manual_check_renders_result_and_safe_launch(qtbot, monkeypatch, state, available, error):
    monkeypatch.setattr("gui.account_updates.check_for_updates", lambda: result(available=available, error=error))
    widget = AccountUpdatesWidget(Settings())
    qtbot.addWidget(widget)
    controller = SimpleNamespace(start_update_installation_flow=Mock(return_value=UpdateFlowResult(UpdateFlowStatus.CANCELLED, "cancelled")))
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(QApplication.instance(), "_screph_controller", controller, raising=False)
    qtbot.mouseClick(widget.check_updates_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: widget.check_updates_button.isEnabled())
    expected = "offline" if error else "Доступно обновление" if available else "Обновления не найдены"
    assert expected in widget.check_result_label.text()
    qtbot.mouseClick(widget.open_update_manager_button, Qt.MouseButton.LeftButton)
    controller.start_update_installation_flow.assert_called_once_with(confirm=True)
    assert widget.check_result_label.text() == "cancelled"
    widget.cleanup()


def test_automatic_check_emits_once_and_exception_allows_retry(qtbot, monkeypatch, state):
    widget = AccountUpdatesWidget(Settings())
    qtbot.addWidget(widget)
    check = Mock(side_effect=[RuntimeError("offline"), result()])
    monkeypatch.setattr("gui.account_updates.check_for_updates", check)
    automatic = Mock()
    widget.controller.automatic_check_finished.connect(automatic)
    widget.controller.check_updates(automatic=True)
    qtbot.waitUntil(lambda: widget.check_updates_button.isEnabled())
    assert "offline" in widget.check_result_label.text()
    assert widget.controller.check_updates(automatic=True)
    qtbot.waitUntil(lambda: widget.check_updates_button.isEnabled())
    automatic.assert_called_once()
    widget.cleanup()


def test_no_auth_feature_still_has_updates_and_does_not_overwrite_theme(qtbot, state):
    settings = Settings()
    settings.values["ui.theme"] = "dark"
    page = AccountPage(QWidget(), settings, support_available=False)
    qtbot.addWidget(page)
    assert page.open_section("updates")
    assert page.updates_widget.open_update_manager_button.isEnabled()
    assert not page.open_section("support")
    page.updates_widget.auto_check_updates_checkbox.setChecked(False)
    assert settings.values == {"updates.auto_check_on_startup": False, "ui.theme": "dark"}
    page.cleanup()


def test_support_is_lazy_single_instance_and_retains_draft(qtbot, monkeypatch, state):
    from auth.chat.controller import SupportChatController
    monkeypatch.setattr(SupportChatController, "_ensure_process", lambda self: None)
    monkeypatch.setattr(SupportChatController, "_flush_outgoing_queue", lambda self: None)
    profile = QWidget()
    profile.auth_manager = SimpleNamespace(is_logged_in=lambda: False)
    profile.cleanup = Mock()
    page = AccountPage(profile, Settings(), support_available=True)
    qtbot.addWidget(page)
    assert page.support_widget is None
    page.show()
    page.open_section("support")
    chat = page.support_widget
    assert chat.auth_manager is profile.auth_manager
    chat.message_edit.setPlainText("Draft")
    page.open_section("updates")
    page.open_section("support")
    assert page.support_widget is chat
    assert chat.message_edit.toPlainText() == "Draft"
    # The mocked transport leaves fetch pending; deliver its busy completion.
    chat.controller.busy_changed.emit(False)
    assert chat.send_button.isEnabled()  # Existing guest mode is preserved.
    cleanup = Mock(wraps=chat.cleanup)
    monkeypatch.setattr(chat, "cleanup", cleanup)
    page.cleanup()
    page.cleanup()
    cleanup.assert_called_once()
    profile.cleanup.assert_called_once()


def test_update_layout_fits_account_surface(qtbot, state, tmp_path):
    page = AccountPage(QWidget(), Settings(), support_available=True)
    qtbot.addWidget(page)
    page.resize(680, 600)
    page.open_section("updates")
    page.show()
    qtbot.waitUntil(lambda: page.updates_widget.isVisible())
    assert page.width() == 680
    assert page.height() == 600
    button = page.updates_widget.open_update_manager_button
    assert page.updates_widget.rect().contains(button.mapTo(page.updates_widget, button.rect().bottomRight()))
    assert page.grab().save(str(tmp_path / "account-updates.png"))
    page.cleanup()


def test_profile_and_support_layout_with_existing_auth_widget(qtbot, monkeypatch, interface_font, state, tmp_path):
    from PySide6.QtCore import QObject, Signal
    from auth.account_widget import ModernAccountWidget
    from auth.chat.controller import SupportChatController

    class Auth(QObject):
        account_updated = Signal(dict)
        auth_error = Signal(str)
        auth_success = Signal()
        device_flow_started = Signal(dict)

        def __init__(self, parent, **kwargs):
            super().__init__(parent)

        def is_logged_in(self):
            return False

        def cleanup(self):
            pass

    monkeypatch.setattr("auth.account_widget.ModernAuthManager", Auth)
    monkeypatch.setattr(ModernAccountWidget, "_initial_refresh", lambda self: None)
    monkeypatch.setattr(SupportChatController, "_ensure_process", lambda self: None)
    monkeypatch.setattr(SupportChatController, "_flush_outgoing_queue", lambda self: None)
    settings = Settings()
    profile = ModernAccountWidget(settings_manager=settings)
    page = AccountPage(profile, settings, support_available=True)
    qtbot.addWidget(page)
    page.resize(680, 600)
    page.show()
    qtbot.waitUntil(page.isVisible)
    assert page.size().width() == 680
    assert page.grab().save(str(tmp_path / "account-profile.png"))
    page.open_section("support")
    qtbot.waitUntil(page.support_widget.isVisible)
    assert page.size().width() == 680
    assert page.size().height() == 600
    assert page.grab().save(str(tmp_path / "account-support.png"))
    page.cleanup()


def test_startup_uses_the_account_check_controller(qtbot, monkeypatch, state):
    widget = AccountUpdatesWidget(Settings())
    qtbot.addWidget(widget)
    monkeypatch.setattr("gui.account_updates.check_for_updates", lambda: result())
    monkeypatch.setattr(app_module, "should_run_startup_update_check", lambda _: (True, ""))
    receiver = Mock()
    app = SimpleNamespace(
        settings_manager=Settings(),
        main_window=SimpleNamespace(account_page=SimpleNamespace(updates_controller=widget.controller)),
        _on_startup_update_check_finished=receiver,
    )
    app_module.Application._start_startup_update_check(app)
    app_module.Application._start_startup_update_check(app)
    qtbot.waitUntil(lambda: not widget.controller.running)
    receiver.assert_called_once()
    widget.cleanup()


def test_two_update_views_share_running_result_and_startup_preference(qtbot, monkeypatch, state):
    from gui.account_updates import UpdateCheckController

    entered, release = Event(), Event()
    calls = []

    def check():
        calls.append(True)
        entered.set()
        release.wait(5)
        return result(available=True)

    monkeypatch.setattr("gui.account_updates.check_for_updates", check)
    settings = Settings()
    controller = UpdateCheckController(settings)
    first = AccountUpdatesWidget(settings, controller=controller)
    second = AccountUpdatesWidget(settings, controller=controller)
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    try:
        first.auto_check_updates_checkbox.setChecked(False)
        assert not second.auto_check_updates_checkbox.isChecked()
        assert settings.values["updates.auto_check_on_startup"] is False
        qtbot.mouseClick(second.check_updates_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        assert not first.check_updates_button.isEnabled()
        assert not second.check_updates_button.isEnabled()
        assert not controller.check_updates(automatic=True)
        first.cleanup()  # A view does not own or cancel shared work.
        first.hide()
        assert not controller.closed
        assert len(calls) == 1
        release.set()
        qtbot.waitUntil(lambda: not controller.running)
        assert first.check_result_label.text() == second.check_result_label.text()
        assert "1.1" in second.check_result_label.text()
        assert first.check_updates_button.isEnabled()
    finally:
        release.set()
        controller.cleanup()
        qtbot.waitUntil(lambda: not controller.running)
