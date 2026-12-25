"""Connection setup exposes repair and permits another runnable Codex version."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QWidget

from llm.core.chatgpt import ChatGPTState
from llm.ui.chatgpt_connection import ChatGPTConnectionCard
from screph_process import platform_support
from runtime.dependencies import codex, codex_widget
from runtime.dependencies.codex_discovery import CodexDiscovery, CodexInstallation
from settings_core.stores import get_nested, set_nested


class Settings:
    def __init__(self):
        self.data = {}
        self.writes = []

    def get_setting(self, key, default=None, **_kwargs):
        return get_nested(self.data, key, default)

    def set_setting(self, key, value):
        self.writes.append((key, value))
        set_nested(self.data, key, value)
        return True


class Jobs(QObject):
    idle = Signal()
    is_running = False
    active_request = SimpleNamespace(operation="")

    def cancel(self):
        pass


class Controller(QObject):
    changed = Signal()
    selection_changed = Signal()

    def __init__(self, settings, discovery):
        super().__init__()
        self.settings = settings
        self.discovery = discovery
        self.jobs = Jobs(self)
        self.message = ""
        self.percent = 0
        self.operations = []

    def start(self, operation, path="", **_kwargs):
        self.operations.append((operation, path))


class Account:
    def __init__(self, executable):
        self.executable = executable
        self.runtime_error = ""
        self.snapshot = ChatGPTState(status="signed_out")
        self.logins = []

    def start_login(self, *, device, cancelled):
        self.logins.append((device, cancelled()))
        return self.snapshot


@pytest.fixture
def setup_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(platform_support, "current_platform", lambda: "windows")
    destination = tmp_path / "configured-runtime" / "codex"
    monkeypatch.setattr(codex, "runtime_root", lambda: destination)
    monkeypatch.setattr(codex, "install", lambda **_kwargs: pytest.fail("Unexpected runtime download"))
    monkeypatch.setattr(codex, "probe", lambda *_args, **_kwargs: pytest.fail("Unexpected runtime process"))

    def create(discovery):
        settings = Settings()
        controller = Controller(settings, discovery)
        monkeypatch.setattr(codex_widget, "runtime_controller", lambda _settings: controller)
        return settings, controller, destination

    return create


@pytest.mark.parametrize("error_code", ["runtime_unavailable", "runtime_incompatible"])
def test_missing_runtime_offers_download_and_existing_file_without_advanced_panel(
    qtbot, monkeypatch, setup_runtime, error_code
):
    settings, controller, destination = setup_runtime(CodexDiscovery(error_code=error_code))
    card = codex_widget.CodexRuntimeCard(settings)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitExposed(card)

    assert card.advanced.isHidden()
    assert card.install_button.isVisible() and card.install_button.isEnabled()
    assert card.source.isVisible() and card.browse_button.isVisible()
    assert card.install_button.parentWidget() is card
    assert card.source.parentWidget() is card
    assert card.browse_button.parentWidget() is card
    assert codex.VERSION in card.install_button.text()
    assert str(destination) in card.info_button.popup.browser.toPlainText()
    assert "Codex Desktop" in card.info_button.popup.browser.toPlainText()
    assert card.info_button.popup.isHidden()
    assert "рекомендуем" in card.status.text()
    assert not controller.operations

    monkeypatch.setattr(codex_widget.QFileDialog, "getOpenFileName",
                        lambda *_args: ("C:/existing-codex/codex.exe", ""))
    qtbot.mouseClick(card.browse_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(card.install_button, Qt.MouseButton.LeftButton)
    assert controller.operations == [("custom", "C:/existing-codex/codex.exe"), ("install", "")]


@pytest.mark.parametrize("version", ["0.158.0", codex.VERSION, "0.200.0"])
def test_other_runnable_version_warns_but_sign_in_remains_available(qtbot, setup_runtime, version):
    executable = "C:/existing-codex/codex.exe"
    settings, controller, _destination = setup_runtime(
        CodexDiscovery(CodexInstallation(executable, version, "custom")))
    account = Account(executable)
    card = ChatGPTConnectionCard(settings, account_service=account)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitExposed(card)
    runtime = card.runtime_card
    assert card.login_button.isEnabled() and card.device_button.isEnabled()
    assert runtime.path.text() == executable
    assert runtime.install_button.isVisible()
    if version == codex.VERSION:
        assert runtime.version_warning.isHidden()
    else:
        assert runtime.version_warning.isVisible()
        assert version in runtime.version_warning.text() and codex.VERSION in runtime.version_warning.text()
        assert "Можно продолжить" in runtime.version_warning.text()
        controller.message = "Codex проверен"
        controller.changed.emit()
        runtime.changeEvent(QEvent(QEvent.Type.LanguageChange))
        assert runtime.version_warning.isVisible()
        assert version in runtime.version_warning.text()

    qtbot.mouseClick(card.login_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not card._jobs.is_running)
    assert account.logins == [(False, False)]
    assert not controller.operations


def test_managed_install_help_uses_current_package_metadata(qtbot, monkeypatch, setup_runtime):
    settings, _controller, destination = setup_runtime(CodexDiscovery(error_code="runtime_unavailable"))
    monkeypatch.setattr(codex, "VERSION", "1.2.3")
    monkeypatch.setattr(codex, "SIZE", 2 * 1024 ** 2)
    card = codex_widget.CodexRuntimeCard(settings)
    qtbot.addWidget(card)
    information = card.info_button.popup.browser.toPlainText()
    assert "1.2.3" in information and "1.2.3" in card.install_button.text()
    assert card.locale().toString(2.0, "f", 2) in information
    assert str(destination) in information


def test_account_does_not_offer_managed_download_on_an_unsupported_platform(qtbot, monkeypatch, setup_runtime):
    settings, controller, _destination = setup_runtime(CodexDiscovery(error_code="runtime_unavailable"))
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    card = ChatGPTConnectionCard(settings, account_service=Account(""))
    qtbot.addWidget(card)
    card.show()
    qtbot.waitExposed(card)
    assert card.runtime_card.install_button.isHidden()
    assert card.runtime_card.browse_button.isVisible()
    assert "Скачайте" not in card.status_label.text()
    for error_code in ("runtime_unavailable", "runtime_disabled", "runtime_incompatible"):
        assert "Скачайте" not in card._error_message(error_code)
    controller.discovery = CodexDiscovery(CodexInstallation("/opt/codex", "0.200.0", "custom"))
    controller.changed.emit()
    assert card.runtime_card.version_warning.isVisible()
    assert "скачайте" not in card.runtime_card.version_warning.text()
    assert "выберите установленный" in card.runtime_card.version_warning.text()


def test_runtime_setup_precedes_account_sign_in(qtbot, monkeypatch, setup_runtime):
    import llm.ui.codex_connection as connection

    settings, controller, _destination = setup_runtime(CodexDiscovery(error_code="runtime_unavailable"))

    class Panel(QWidget):
        connection_changed = Signal()
        account_state = ChatGPTState(status="signed_out")

        def __init__(self, _settings, parent=None, **_kwargs):
            super().__init__(parent)

        def retranslate_ui(self):
            pass

    monkeypatch.setattr(connection, "ChatGPTConnectionCard", Panel)
    monkeypatch.setattr(connection, "OpenCodexConnectionPanel", Panel)
    card = connection.CodexConnectionCard(settings)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitExposed(card)
    assert card.layout().indexOf(card.runtime_card) < card.layout().indexOf(card.account)
    assert card.layout().indexOf(card.account) < card.layout().indexOf(card.execution_toggle)
    assert card.execution_options.isHidden()
    assert card.permissions.parentWidget() is card.execution_options
    assert card.desktop_ui.parentWidget() is card.execution_options
    assert card.runtime_card.install_button.isVisible()
    assert not controller.operations

    qtbot.mouseClick(card.execution_toggle, Qt.MouseButton.LeftButton)
    assert card.execution_options.isVisible()
    card.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert card.execution_options.isVisible()
    assert card.execution_toggle.objectName() == "codexExecutionOptionsToggle"
    assert card.execution_toggle.accessibleName()
    assert settings.writes == []
    qtbot.mouseClick(card.execution_toggle, Qt.MouseButton.LeftButton)
    assert card.execution_options.isHidden()
    assert settings.writes == []


def test_account_status_precedes_collapsed_profile_and_keeps_its_values(qtbot, tmp_path, setup_runtime):
    executable = "C:/a/long/configured/codex/installation/path/codex.exe"
    settings, controller, _destination = setup_runtime(
        CodexDiscovery(CodexInstallation(executable, codex.VERSION, "custom")))
    account_home = tmp_path / "existing-account-home"
    account_home.mkdir()
    set_nested(settings.data, "codex_agent.account_profile", {"mode": "existing", "home": str(account_home)})
    account = Account(executable)
    account.snapshot = ChatGPTState(status="ready", email="fixture@example.test", plan="Fixture")
    card = ChatGPTConnectionCard(settings, account_service=account)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitExposed(card)
    assert card.profile_card.isHidden()
    assert card.status_label.mapTo(card, card.status_label.rect().topLeft()).y() < card.profile_toggle.y()
    assert "fixture@example.test" in card.status_label.text()
    assert "Войти" not in card.runtime_card.status.text()
    assert card.runtime_card.path.cursorPosition() == 0
    assert card.runtime_card.path.toolTip() == executable
    assert card.profile_card.mode.currentData() == "existing"
    assert card.profile_card.home.text() == str(account_home)

    qtbot.mouseClick(card.profile_toggle, Qt.MouseButton.LeftButton)
    assert card.profile_card.isVisible()
    card.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert card.profile_card.isVisible()
    assert card.profile_toggle.objectName() == "chatgptAccountProfileToggle"
    assert card.profile_toggle.accessibleName()
    assert card.profile_card.mode.currentData() == "existing"
    assert card.profile_card.home.text() == str(account_home)
    assert settings.writes == []
    assert not controller.operations


def test_codex_information_preserves_controls_readiness_and_expansion_state(qtbot, setup_runtime):
    settings, controller, _destination = setup_runtime(
        CodexDiscovery(CodexInstallation("C:/codex/codex.exe", "0.200.0", "custom")))
    card = ChatGPTConnectionCard(settings, account_service=Account("C:/codex/codex.exe"))
    qtbot.addWidget(card)
    card.show()
    qtbot.waitExposed(card)
    assert card.info_button.popup.isHidden()
    assert card.runtime_card.info_button.popup.isHidden()
    assert card.status_label.isVisible() and card.login_button.isVisible()
    assert card.runtime_card.version_warning.isVisible()
    assert card.runtime_card.install_button.isVisible()
    qtbot.mouseClick(card.runtime_card.info_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(card.runtime_card.info_button.popup.isVisible)
    card.runtime_card.retranslate_ui()
    controller.changed.emit()
    assert card.runtime_card.info_button.popup.isVisible()
    assert card.runtime_card.version_warning.isVisible()
    assert not controller.operations and settings.writes == []
    qtbot.keyClick(card.runtime_card.info_button.popup.browser, Qt.Key.Key_Escape)
