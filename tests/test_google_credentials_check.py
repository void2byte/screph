import os
import threading
from types import SimpleNamespace

import pytest

from utils.secrets_config import SecretBackendError

from voice_control.ui.settings_tabs import google_settings_tab as google_tab_module
from voice_control.ui.settings_tabs import google_credential_check as credential_module


class _FakeCredentials:
    calls = []

    @classmethod
    def from_service_account_file(cls, path):
        cls.calls.append(path)
        return {"credential_path": path}


class _FakeClient:
    def __init__(self, credentials):
        self.credentials = credentials
        self.recognize_calls = []
        self.closed = False

    def recognize(self, **kwargs):
        self.recognize_calls.append(kwargs)
        return object()

    def close(self):
        self.closed = True


class _FakeSpeech:
    clients = []

    class RecognitionConfig:
        class AudioEncoding:
            LINEAR16 = "linear16"

        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class RecognitionAudio:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    @classmethod
    def SpeechClient(cls, *, credentials):
        client = _FakeClient(credentials)
        cls.clients.append(client)
        return client


@pytest.mark.parametrize("set_result,flush_result", [(False, True), (True, False)])
def test_google_token_save_reports_secure_storage_failure(
    monkeypatch, set_result, flush_result
):
    monkeypatch.setattr(
        google_tab_module,
        "secrets",
        SimpleNamespace(set=lambda *_args: set_result),
    )
    monkeypatch.setattr(google_tab_module, "save_secrets", lambda: flush_result)

    with pytest.raises(SecretBackendError):
        google_tab_module.GoogleSettingsTab._save_user_token(object(), "new-token")


def test_google_credential_check_uses_explicit_credentials_timeout_and_closes_client(
    monkeypatch,
):
    _FakeCredentials.calls.clear()
    _FakeSpeech.clients.clear()
    monkeypatch.setattr(
        credential_module,
        "_google_speech_modules",
        lambda: (_FakeSpeech, SimpleNamespace(Credentials=_FakeCredentials)),
    )
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "unchanged-by-check")
    worker = credential_module.GoogleCredentialCheckWorker(
        1, r"C:\private\service-account.json", "ru-RU"
    )

    outcome, message = worker._run_check()

    client = _FakeSpeech.clients[0]
    assert outcome == "success"
    assert message == ""
    assert _FakeCredentials.calls == [r"C:\private\service-account.json"]
    assert client.credentials == {"credential_path": r"C:\private\service-account.json"}
    assert (
        client.recognize_calls[0]["timeout"]
        == credential_module.GOOGLE_CREDENTIAL_CHECK_TIMEOUT_SECONDS
    )
    assert client.closed is True
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "unchanged-by-check"


def test_google_credential_check_reports_network_failure_and_closes_client(monkeypatch):
    class _NetworkClient(_FakeClient):
        def recognize(self, **kwargs):
            raise RuntimeError("StatusCode.UNAVAILABLE: service offline")

    class _NetworkSpeech(_FakeSpeech):
        @classmethod
        def SpeechClient(cls, *, credentials):
            client = _NetworkClient(credentials)
            cls.clients.append(client)
            return client

    _NetworkSpeech.clients = []
    monkeypatch.setattr(
        credential_module,
        "_google_speech_modules",
        lambda: (_NetworkSpeech, SimpleNamespace(Credentials=_FakeCredentials)),
    )
    worker = credential_module.GoogleCredentialCheckWorker(1, "credentials.json", "ru-RU")

    outcome, message = worker._run_check()

    assert outcome == "network"
    assert message == "RuntimeError"
    assert _NetworkSpeech.clients[0].closed is True


def test_google_credential_check_classifies_access_network_and_other_errors():
    assert (
        credential_module.google_credential_error_kind(
            RuntimeError("PERMISSION_DENIED")
        )
        == "access"
    )
    assert (
        credential_module.google_credential_error_kind(
            TimeoutError("request timed out")
        )
        == "network"
    )
    assert credential_module.google_credential_error_kind(ValueError("bad JSON")) == "error"


def test_google_credential_check_ignores_late_result_after_shutdown(monkeypatch):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    notifications = []
    monkeypatch.setattr(
        google_tab_module.notifications,
        "information",
        lambda *args: notifications.append(args),
    )
    tab = google_tab_module.GoogleSettingsTab()
    try:
        tab._credential_check_generation = 4
        tab._shutdown_credential_check()
        tab._handle_credential_check_result(4, "success", "")

        assert notifications == []
    finally:
        tab.deleteLater()
        app.processEvents()


def test_google_credential_check_runs_in_background_and_restores_the_button(monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    worker_threads = []
    notifications = []

    def successful_check(_worker):
        worker_threads.append(threading.get_ident())
        return "success", ""

    monkeypatch.setattr(
        credential_module.GoogleCredentialCheckWorker, "_run_check", successful_check
    )
    monkeypatch.setattr(
        google_tab_module.notifications,
        "information",
        lambda *args: notifications.append(args),
    )
    tab = google_tab_module.GoogleSettingsTab()
    try:
        tab.google_credentials_edit.setText("credentials.json")
        tab._check_credentials()

        assert tab.check_credentials_button.isEnabled() is False
        for _ in range(100):
            app.processEvents()
            if tab._credential_check_thread is None:
                break
            QTest.qWait(5)

        assert len(worker_threads) == 1
        assert worker_threads[0] != threading.get_ident()
        assert tab._credential_check_thread is None
        assert tab.check_credentials_button.isEnabled() is True
        assert notifications
    finally:
        tab.close()
        tab.deleteLater()
        app.processEvents()


def test_google_credential_check_can_finish_after_tab_closes(monkeypatch):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    entered = threading.Event()
    release = threading.Event()
    notices = []

    def blocked_check(_worker):
        entered.set()
        release.wait(2)
        return "success", ""

    monkeypatch.setattr(
        credential_module.GoogleCredentialCheckWorker, "_run_check", blocked_check
    )
    monkeypatch.setattr(
        google_tab_module.notifications, "information", lambda *args: notices.append(args)
    )
    tab = google_tab_module.GoogleSettingsTab()
    tab.google_credentials_edit.setText("credentials.json")
    tab._check_credentials()
    thread = tab._credential_check_thread
    try:
        assert entered.wait(2)
        tab.close()
        release.set()
        assert thread.wait(3000)
        thread = None
        app.processEvents()
        assert notices == []
        tab.show()
        app.processEvents()
        assert tab.check_credentials_button.isEnabled()
    finally:
        release.set()
        if thread is not None:
            thread.wait(3000)
        tab.deleteLater()
        app.processEvents()
