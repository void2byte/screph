from pathlib import Path
import os
from types import SimpleNamespace

import pytest

from PySide6.QtWidgets import QMessageBox

from gui.app import Application
from runtime.qt_jobs import QtJobController
import settings_modules.settings_manager as settings_manager_module
from settings_modules.settings_manager import SettingsManager
from utils.diagnostics_upload import DiagnosticsUploadResult

pytestmark = pytest.mark.usefixtures("qt_application")


@pytest.fixture(autouse=True)
def _isolate_settings_manager(monkeypatch, tmp_path):
    """Keep singleton-backed settings writes inside this test's temp directory."""

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        settings_manager_module,
        "DEFAULT_SETTINGS_PATH",
        os.fspath(tmp_path / "settings.json"),
    )
    monkeypatch.setattr(SettingsManager, "_instance", None)


@pytest.mark.parametrize("auth_mode", ["account", "guest", "no_manager"])
@pytest.mark.parametrize("consent", [True, False])
def test_application_startup_prompt_uploads_saved_crash_report(
    monkeypatch, tmp_path, qtbot, auth_mode, consent
):
    class _FakeSignal:
        def connect(self, callback):
            self.callback = callback

    class _FakeProgressDialog:
        def __init__(self, *_args, **_kwargs):
            self.canceled = _FakeSignal()

        def setWindowTitle(self, _title):
            pass

        def setWindowModality(self, _modality):
            pass

        def setMinimumDuration(self, _duration):
            pass

        def setAutoClose(self, _enabled):
            pass

        def setAutoReset(self, _enabled):
            pass

        def show(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr("gui.app.QProgressDialog", _FakeProgressDialog)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    settings_manager = SettingsManager.instance()

    controller = Application.__new__(Application)
    controller.settings_manager = settings_manager
    expected_token = "token-321" if auth_mode == "account" else ""
    controller.main_window = SimpleNamespace(
        auth_manager=None if auth_mode == "no_manager" else SimpleNamespace(get_access_token=lambda: expected_token),
        logging_settings_tab=SimpleNamespace(_refresh_crash_status=lambda: None),
    )
    controller.tr = lambda text: text
    controller._diagnostics_context_revision = ""
    controller._diagnostics_upload_progress = None
    controller._diagnostics_upload_jobs = QtJobController(
        current_context_revision=lambda: controller._diagnostics_context_revision
    )
    controller._diagnostics_upload_jobs.finished.connect(
        controller._on_diagnostics_upload_finished
    )

    saved_report = SimpleNamespace(
        session_id="session-123",
        report_dir=Path(tmp_path) / "crash_reports" / "session-123",
        exception_type="RuntimeError",
        exception_message="boom",
        has_faulthandler_log=False,
        updated_at="2026-04-01T12:34:56Z",
    )
    bundle_path = tmp_path / "bundle.zip"
    bundle_path.write_bytes(b"zip-data")

    captured = {}

    monkeypatch.setattr("gui.app.get_latest_saved_crash_report", lambda: saved_report)
    monkeypatch.setattr(
        "gui.app.startup_crash_report_action",
        lambda settings_manager, report=None: "ask_send",
    )
    monkeypatch.setattr(
        "gui.app.remember_prompted_saved_crash_report",
        lambda settings_manager, report: captured.setdefault(
            "prompted", report.session_id
        ),
    )
    monkeypatch.setattr(
        "gui.app.build_diagnostics_bundle_for_report",
        lambda report_dir: bundle_path,
    )

    def fake_upload(token, **kwargs):
        captured["upload"] = {"token": token, **kwargs}
        return DiagnosticsUploadResult(ok=True, message="uploaded", report_id=45)

    monkeypatch.setattr("gui.app.upload_diagnostics_bundle", fake_upload)
    def show_non_blocking_message_box(_parent, **kwargs):
        captured["startup_dialog"] = kwargs
        kwargs["on_button"](QMessageBox.StandardButton.Yes if consent else QMessageBox.StandardButton.No)
        return object()

    monkeypatch.setattr(
        "gui.app.show_non_blocking_message_box",
        show_non_blocking_message_box,
    )
    monkeypatch.setattr(
        'ui_common.notifications.information',
        lambda *args, **kwargs: captured.setdefault("info_shown", True),
    )
    monkeypatch.setattr(
        "gui.app.QMessageBox.question",
        lambda *args, **kwargs: pytest.fail("Account prompt must not block crash uploads"),
    )

    Application._offer_startup_crash_report_prompt(controller)
    assert captured["startup_dialog"]["default_button"] == QMessageBox.StandardButton.No
    if not consent:
        assert "upload" not in captured
        assert "info_shown" not in captured
        return
    qtbot.waitUntil(lambda: bool(captured.get("info_shown")), timeout=5000)

    assert captured["prompted"] == "session-123"
    assert captured["upload"]["token"] == expected_token
    assert captured["upload"]["bundle_path"] == bundle_path
    assert captured["upload"]["source"] == "desktop_startup_crash_prompt"
    assert captured["info_shown"] is True
    assert captured["startup_dialog"]["default_button"] == (
        QMessageBox.StandardButton.No
    )


def _startup_controller(monkeypatch, tmp_path, *, upload_result):
    """An Application without __init__ and with recording upload doubles."""

    monkeypatch.delenv("SCREPH_CRASH_DIAGNOSTICS", raising=False)
    controller = Application.__new__(Application)
    controller.settings_manager = SettingsManager.instance()
    controller.main_window = SimpleNamespace(
        auth_manager=None,
        logging_settings_tab=SimpleNamespace(_refresh_crash_status=lambda: None),
    )
    controller.tr = lambda text: text
    controller._diagnostics_context_revision = ""
    controller._diagnostics_upload_progress = None
    controller._diagnostics_upload_automatic = False
    controller._diagnostics_upload_jobs = QtJobController(
        current_context_revision=lambda: controller._diagnostics_context_revision
    )
    controller._diagnostics_upload_jobs.finished.connect(
        controller._on_diagnostics_upload_finished
    )
    report = SimpleNamespace(
        session_id="session-77",
        report_dir=Path(tmp_path) / "crash_reports" / "session-77",
        exception_type="RuntimeError",
        exception_message="boom",
        has_exception_details=True,
        has_faulthandler_log=False,
        state="python_exception",
        updated_at="2026-12-19T10:00:00Z",
    )
    bundle_path = tmp_path / "bundle.zip"
    bundle_path.write_bytes(b"zip-data")
    captured = {"uploads": [], "notices": [], "synced": 0}
    monkeypatch.setattr("gui.app.get_latest_saved_crash_report", lambda: report)
    monkeypatch.setattr(
        "gui.app.build_diagnostics_bundle_for_report", lambda report_dir: bundle_path
    )

    def fake_upload(token, **kwargs):
        captured["uploads"].append({"token": token, **kwargs})
        return upload_result

    monkeypatch.setattr("gui.app.upload_diagnostics_bundle", fake_upload)
    monkeypatch.setattr(
        "gui.app.sync_gui_crash_diagnostics",
        lambda *args, **kwargs: captured.__setitem__("synced", captured["synced"] + 1),
    )
    for name in ("information", "warning"):
        monkeypatch.setattr(
            f"ui_common.notifications.{name}",
            lambda _parent, title, text, kind=name: captured["notices"].append((kind, text)),
        )
    return controller, report, captured


@pytest.mark.parametrize(
    ("button", "send_now", "detailed", "auto_send", "sources"),
    [
        ("detailedCrashDiagnosticsAutoSend", False, True, True, ["desktop_startup_crash_auto"]),
        ("detailedCrashDiagnosticsAsk", True, True, False, ["desktop_startup_crash_prompt"]),
        ("detailedCrashDiagnosticsAsk", False, True, False, []),
        ("detailedCrashDiagnosticsDecline", False, False, False, []),
    ],
)
def test_first_crash_offers_detailed_diagnostics_once_with_send_choice(
    monkeypatch, tmp_path, qtbot, button, send_now, detailed, auto_send, sources
):
    from PySide6.QtWidgets import QPushButton

    class _Progress:
        def __init__(self, *_args, **_kwargs):
            self.canceled = SimpleNamespace(connect=lambda _callback: None)

        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: None

    monkeypatch.setattr("gui.app.QProgressDialog", _Progress)
    controller, report, captured = _startup_controller(
        monkeypatch, tmp_path,
        upload_result=DiagnosticsUploadResult(ok=True, message="uploaded", report_id=7),
    )
    settings = controller.settings_manager

    dialog = Application._offer_startup_crash_report_prompt(controller)

    assert dialog.objectName() == "detailedCrashDiagnosticsOffer"
    assert settings.get_setting("logging.crash_reports.last_prompted_session_id") == "session-77"
    assert Application._offer_startup_crash_report_prompt(controller) is None
    dialog.checkBox().setChecked(send_now)
    dialog.findChild(QPushButton, button).click()
    if sources:
        qtbot.waitUntil(lambda: len(captured["uploads"]) == len(sources), timeout=5000)
        qtbot.waitUntil(lambda: not controller._diagnostics_upload_jobs.is_running, timeout=5000)

    assert [upload["source"] for upload in captured["uploads"]] == sources
    assert settings.get_setting("logging.crash_reports.detailed_enabled") is detailed
    assert settings.get_setting("logging.crash_reports.auto_send") is auto_send
    assert captured["synced"] == 1
    # An automatic success is not announced; a confirmed manual one is.
    expected_notices = 1 if sources == ["desktop_startup_crash_prompt"] else 0
    assert len(captured["notices"]) == expected_notices


@pytest.mark.parametrize(
    ("status_code", "fragment"),
    [(401, "вход в аккаунт"), (503, "&lt;b&gt;unavailable")],
)
def test_automatic_send_runs_without_dialog_and_keeps_report_on_failure(
    monkeypatch, tmp_path, qtbot, status_code, fragment
):
    controller, report, captured = _startup_controller(
        monkeypatch, tmp_path,
        upload_result=DiagnosticsUploadResult(
            ok=False, message="Service <b>unavailable</b>", status_code=status_code
        ),
    )
    settings = controller.settings_manager
    settings.set_setting("logging.crash_reports.auto_send", True)
    monkeypatch.setattr(
        "gui.app.QProgressDialog",
        lambda *_args, **_kwargs: pytest.fail("Automatic sending must not show progress"),
    )
    monkeypatch.setattr(
        "gui.app.show_non_blocking_message_box",
        lambda *_args, **_kwargs: pytest.fail("Automatic sending must not ask"),
    )

    assert Application._offer_startup_crash_report_prompt(controller) is None
    qtbot.waitUntil(lambda: bool(captured["notices"]), timeout=5000)

    assert [upload["source"] for upload in captured["uploads"]] == ["desktop_startup_crash_auto"]
    assert captured["uploads"][0]["metadata"]["automatic"] is True
    kind, text = captured["notices"][0]
    assert kind == "information" and fragment in text.lower() and "сохранён" in text
